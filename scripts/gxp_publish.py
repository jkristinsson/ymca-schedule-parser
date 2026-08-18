#!/usr/bin/env python3
"""
gxp_publish.py
==============
Orchestration / cron entry point for the GXP lane-availability pipeline.
Parallel to fetch_and_parse.py (the legacy PDF->Sheet pipeline) -- does
not touch it, reads none of its state, and can run on an independent
schedule (spec §2: every 8 hours, e.g. 05:45/13:45/21:45 local).

Steps (spec §2, §6):
  1. Fetch 3 rolling 7-day windows (today, +7d, +14d) via gxp_client,
     etiquette-limited (>=2s between live requests, no parallelism).
     Window 3 is cached once/day.
  2. Parse each window's PDF into ClassEntry lists (gxp_parse).
  3. For any date with no fresh data (window failed, or the window
     succeeded but yielded zero Lap Pool entries for that date -- itself
     a loud warning, not treated as "pool closed"), substitute the last
     known-good data for that date from cache/gxp_last_good_days.json,
     tagged [STALE -- from <date>].
  4. Guard rails: fewer than 5 renderable days, or the first day isn't
     today -> the whole run is treated as FAILED regardless of window
     results (the per-date stale substitution above already makes this
     equivalent to "re-upload the cached body unchanged" for the
     total-failure case -- every date just comes from cache).
  5. Render the document body (gxp_render) and upload it to the fixed
     Google Doc ID via Drive API media update (preserves the Doc's ID /
     revision history / sharing).
  6. Persist state (cache/gxp_state.json) and this run's fresh per-date
     entries (cache/gxp_last_good_days.json) for future runs to fall
     back on.

USAGE
-----
    python3 gxp_publish.py [--dry-run]

ENVIRONMENT VARIABLES
----------------------
    GDRIVE_SERVICE_ACCOUNT   Path to the service-account JSON key.
                              Reused from the legacy pipeline. If unset,
                              the Doc upload is skipped (everything else
                              still runs and cache still updates).
    GDOC_ID                   Google Doc file ID to upload into. Required
                              if GDRIVE_SERVICE_ACCOUNT is set.
    YMCA_GXP_CACHE_DIR        Override the cache directory. Default:
                              <repo>/cache
"""

import argparse
import datetime
import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from gxp_client import fetch_window, FetchError, MIN_REQUEST_INTERVAL  # noqa: E402
from gxp_config import (  # noqa: E402
    w_param, PROVISIONAL_AFTER_DAYS, GXP_ACCOUNT, GXP_LOCATION_LAP_POOL, closure_reason,
)
from gxp_parse import parse_pdf, ClassEntry, GXPParseError  # noqa: E402
from gxp_render import render_schedule_section, render_document, format_status  # noqa: E402

import json
import time

CACHE_DIR = Path(os.environ.get("YMCA_GXP_CACHE_DIR", str(Path(__file__).parent.parent / "cache")))
RAW_CACHE_DIR = CACHE_DIR / "gxp_raw"
STATE_PATH = CACHE_DIR / "gxp_state.json"
LAST_GOOD_DAYS_PATH = CACHE_DIR / "gxp_last_good_days.json"
LAST_GOOD_BODY_PATH = CACHE_DIR / "last_good_body.txt"

WINDOW_SPECS = [
    (0, False),   # today -> +6d, refetch every run
    (7, False),   # +7d -> +13d, refetch every run
    (14, True),   # +14d -> +20d, refetch once/day
]
N_WINDOWS = len(WINDOW_SPECS)
HORIZON_DAYS = 21  # 3 windows x 7 days
MIN_RENDERABLE_DAYS = 5  # spec §6 guard rail

SOURCE_SUMMARY = f"GroupEx Pro print_calendar, account {GXP_ACCOUNT}, Lap Pool (location {GXP_LOCATION_LAP_POOL})"


def log(msg):
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    print(f"[{ts}] {msg}", file=sys.stderr)


# --- cache (de)serialization --------------------------------------------------

def _serialize_entries(entries):
    return [
        {
            "start_min": e.start_min, "end_min": e.end_min,
            "class_name": e.class_name, "location": e.location,
            "studio_label": e.studio_label, "lanes": sorted(e.lanes),
            "instructor": e.instructor, "category": e.category,
        }
        for e in entries
    ]


def _deserialize_entries(date_obj, raw):
    return [
        ClassEntry(
            date=date_obj, start_min=r["start_min"], end_min=r["end_min"],
            class_name=r["class_name"], location=r["location"],
            studio_label=r["studio_label"], lanes=frozenset(r["lanes"]),
            instructor=r["instructor"], category=r["category"],
        )
        for r in raw
    ]


def _load_json(path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return default


def _save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str))
    tmp.replace(path)


def _display_ts(iso_str):
    """ISO timestamp -> the same 'YYYY-MM-DD HH:MM TZ' style used for
    fresh timestamps, so STATUS reads consistently across runs."""
    if not iso_str:
        return None
    try:
        dt = datetime.datetime.fromisoformat(iso_str)
    except ValueError:
        return iso_str
    return dt.strftime("%Y-%m-%d %H:%M")


# --- fetch + parse -------------------------------------------------------------

def fetch_and_parse_windows(today, log=log):
    """Returns (fresh_by_date: {date: [ClassEntry]}, window_errors: [str])."""
    fresh_by_date = {}
    window_errors = []
    live_fetch_happened = False

    for offset, daily in WINDOW_SPECS:
        start_date = today + datetime.timedelta(days=offset)
        w = w_param(start_date)
        if live_fetch_happened:
            time.sleep(MIN_REQUEST_INTERVAL)
        try:
            path, from_cache = fetch_window(w, RAW_CACHE_DIR, daily=daily, log=log)
            if not from_cache:
                live_fetch_happened = True
            entries = parse_pdf(path, start_date)
            for i in range(7):
                d = start_date + datetime.timedelta(days=i)
                fresh_by_date.setdefault(d, [])
            for e in entries:
                fresh_by_date.setdefault(e.date, []).append(e)
            log(f"  window w={w} (start {start_date}): {len(entries)} entries parsed")
        except (FetchError, GXPParseError) as e:
            msg = f"window start {start_date} (w={w}): {e}"
            window_errors.append(msg)
            log(f"  [WARN] {msg}")

    return fresh_by_date, window_errors


# --- merge with cache ------------------------------------------------------------

def merge_with_cache(today, fresh_by_date, last_good_days):
    """Returns (render_by_date, dates_final, stale_days, day_errors, closed_days)."""
    render_by_date = {}
    stale_days = {}
    closed_days = {}
    day_errors = []
    dates = [today + datetime.timedelta(days=i) for i in range(HORIZON_DAYS)]

    for d in dates:
        reason = closure_reason(d)
        if reason is not None:
            # Known closure -- a fact, not a fetch problem. Takes priority
            # over fresh/cached data: GXP may still return old bookings for
            # a closed date (nothing revokes those on its end).
            closed_days[d] = reason
            render_by_date[d] = []
            continue
        fresh = fresh_by_date.get(d)
        if fresh:
            render_by_date[d] = fresh
            continue
        cached = last_good_days.get(d.isoformat())
        if cached:
            render_by_date[d] = _deserialize_entries(d, cached["entries"])
            stale_days[d] = datetime.date.fromisoformat(cached["fetched_on"])
            reason = "no fresh data this run" if d not in fresh_by_date else "zero Lap Pool entries this run"
            day_errors.append(f"{d.isoformat()}: {reason} -- using cached data from {cached['fetched_on']}")
        else:
            reason = "window fetch/parse failed" if d not in fresh_by_date else "zero Lap Pool entries"
            day_errors.append(f"{d.isoformat()}: {reason} and no cached fallback -- day omitted")

    dates_final = sorted(render_by_date)
    return render_by_date, dates_final, stale_days, day_errors, closed_days


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="Skip the Drive upload; print the body instead.")
    args = ap.parse_args()

    today = datetime.date.today()
    state = _load_json(STATE_PATH, {"last_successful_fetch": None})
    last_good_days = _load_json(LAST_GOOD_DAYS_PATH, {})

    now = datetime.datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M")

    log(f"Starting GXP publish run for {today.isoformat()}...")
    fresh_by_date, window_errors = fetch_and_parse_windows(today, log=log)

    n_windows_ok = sum(
        1 for offset, _ in WINDOW_SPECS
        if not any(f"start {today + datetime.timedelta(days=offset)}" in e for e in window_errors)
    )

    render_by_date, dates_final, stale_days, day_errors, closed_days = merge_with_cache(today, fresh_by_date, last_good_days)
    all_errors = window_errors + day_errors

    guard_rail_failed = len(dates_final) < MIN_RENDERABLE_DAYS or (dates_final and dates_final[0] != today)
    if guard_rail_failed:
        all_errors.append(
            f"guard rail: only {len(dates_final)} renderable day(s), "
            f"first={dates_final[0] if dates_final else None} (need >=5, starting today)"
        )

    if not dates_final:
        # Nothing fresh, nothing cached either -- there is no safe body to
        # show at all. Never upload a blank/near-blank document.
        log("FAILED: no renderable days and no cached fallback available. "
            "Not uploading -- there is nothing safe to show.")
        state["last_updated"] = now.isoformat(timespec="seconds")
        _save_json(STATE_PATH, state)
        sys.exit(1)
    elif guard_rail_failed:
        # Some days are renderable (mostly/entirely from cache), but not
        # enough to trust as a fresh run. Render from what we have --
        # since every day here is either fresh or [STALE], this is
        # equivalent to spec §6's "re-upload the cached body unchanged"
        # for a total-window-failure run, with fewer per-day exceptions.
        fetch_result = f"FAILED ({len(all_errors)} error(s))"
        last_successful_fetch = _display_ts(state.get("last_successful_fetch")) or "never"
    elif window_errors or stale_days:
        fetch_result = f"PARTIAL ({n_windows_ok}/{N_WINDOWS} windows, {len(all_errors)} error(s))"
        last_successful_fetch = now_str
    else:
        fetch_result = f"OK ({N_WINDOWS} windows, 0 errors)"
        last_successful_fetch = now_str

    provisional_after = today + datetime.timedelta(days=PROVISIONAL_AFTER_DAYS)
    schedule_lines, n_conflicts, empty_days = render_schedule_section(
        dates_final, render_by_date, today, provisional_after,
        stale_days=stale_days, closed_days=closed_days,
    )
    status_lines = format_status(
        last_updated=now_str,
        last_successful_fetch=last_successful_fetch,
        fetch_result=fetch_result,
        covers_first=dates_final[0], covers_last=dates_final[-1],
        today=today, source_summary=SOURCE_SUMMARY,
    )
    body = render_document(status_lines, schedule_lines, all_errors)

    log(f"Rendered {len(dates_final)} day(s), {n_conflicts} conflict(s), "
        f"{len(stale_days)} stale day(s), fetch_result={fetch_result!r}")

    upload_ok = True
    if args.dry_run:
        print(body)
    else:
        try:
            upload_doc(body, log=log)
        except Exception as e:
            upload_ok = False
            log(f"[ERROR] Doc upload failed: {e}")
            # Deliberately NOT re-raising: fetching/parsing/rendering all
            # succeeded, and that data is still worth caching below even
            # though this run couldn't get it into the Doc. The live Doc
            # is untouched (old content stands) -- exactly the "never
            # blank the document" behaviour, just via a failed write
            # instead of a deliberate re-upload of cached content.

    if not guard_rail_failed:
        # Only cache dates we actually have FRESH data for this run --
        # stale/substituted dates should keep their original fetched_on,
        # not be re-stamped as if freshly re-verified.
        for d, entries in fresh_by_date.items():
            if entries and d not in closed_days:
                last_good_days[d.isoformat()] = {
                    "fetched_on": today.isoformat(),
                    "entries": _serialize_entries(entries),
                }
        # Prune cache entries more than 7 days in the past.
        cutoff = (today - datetime.timedelta(days=7)).isoformat()
        last_good_days = {k: v for k, v in last_good_days.items() if k >= cutoff}
        _save_json(LAST_GOOD_DAYS_PATH, last_good_days)
        LAST_GOOD_BODY_PATH.parent.mkdir(parents=True, exist_ok=True)
        LAST_GOOD_BODY_PATH.write_text(body)

    state["last_updated"] = now.isoformat(timespec="seconds")
    if not guard_rail_failed and upload_ok:
        state["last_successful_fetch"] = now.isoformat(timespec="seconds")
    _save_json(STATE_PATH, state)

    log("Done.")
    if fetch_result.startswith("FAILED") or not upload_ok:
        sys.exit(1)


def upload_doc(body, log=log):
    service_account_path = os.environ.get("GDRIVE_SERVICE_ACCOUNT")
    doc_id = os.environ.get("GDOC_ID")

    if not service_account_path:
        log("GDRIVE_SERVICE_ACCOUNT not set -- skipping Doc upload (body computed and cached locally).")
        return
    if not doc_id:
        raise RuntimeError("GDRIVE_SERVICE_ACCOUNT is set but GDOC_ID is not.")

    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaInMemoryUpload

    creds = service_account.Credentials.from_service_account_file(
        service_account_path, scopes=["https://www.googleapis.com/auth/drive"]
    )
    drive = build("drive", "v3", credentials=creds)
    media = MediaInMemoryUpload(body.encode("utf-8"), mimetype="text/plain")
    drive.files().update(fileId=doc_id, media_body=media).execute()
    log(f"Updated Google Doc (id={doc_id}).")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        log("FAILED:\n" + traceback.format_exc())
        sys.exit(1)
