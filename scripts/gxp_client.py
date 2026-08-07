#!/usr/bin/env python3
"""
gxp_client.py
=============
Fetches one 7-day GXP window (print_calendar.php) as a raw PDF, with the
etiquette brief §1.6 asked for: identifying User-Agent + contact email,
Referer, retries capped at 3 attempts with backoff, no parallelism, and
on-disk caching so re-runs (accidental or scheduled) don't hit the server
more than necessary.

Two cache modes, matching spec §2's per-window refresh policy:
  - daily=False (windows 1-2, "every run"): reuse a cached copy only if
    it's fresher than DEFAULT_TTL_SECONDS -- covers an accidental quick
    re-run while debugging without blocking the normal 8h cron cadence.
  - daily=True  (window 3, "once daily"): reuse a cached copy fetched
    any time today, skipping the network call entirely.
"""

import datetime
import json
import time

import requests

from gxp_config import (
    PRINT_CALENDAR_URL, GXP_ACCOUNT, GXP_LOCATION_LAP_POOL,
    GXP_CATEGORY_PARAM, REFERER, USER_AGENT,
)

DEFAULT_TTL_SECONDS = 2 * 60 * 60   # 2h
MIN_REQUEST_INTERVAL = 2.0          # seconds, brief §1.6
MAX_ATTEMPTS = 3
BACKOFF_BASE_SECONDS = 3

_HEADERS = {"User-Agent": USER_AGENT, "Referer": REFERER}


class FetchError(RuntimeError):
    pass


def _manifest_path(cache_dir):
    return cache_dir / "manifest.json"


def _load_manifest(cache_dir):
    p = _manifest_path(cache_dir)
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text())
    except (json.JSONDecodeError, OSError):
        return {}


def _save_manifest(cache_dir, manifest):
    tmp = _manifest_path(cache_dir).with_suffix(".json.tmp")
    tmp.write_text(json.dumps(manifest, indent=2))
    tmp.replace(_manifest_path(cache_dir))


def _cache_hit(entry, daily, now):
    if entry is None:
        return False
    fetched_at = datetime.datetime.fromisoformat(entry["fetched_at"])
    if daily:
        return fetched_at.date() == now.date()
    return (now - fetched_at).total_seconds() < DEFAULT_TTL_SECONDS


def fetch_window(w, cache_dir, *, daily=False, log=lambda msg: None, _sleep=time.sleep):
    """Fetch (or reuse a cached copy of) the raw PDF for GXP window `w`.

    Returns (path: Path, from_cache: bool). Raises FetchError after
    MAX_ATTEMPTS failed attempts.
    """
    cache_dir.mkdir(parents=True, exist_ok=True)
    manifest = _load_manifest(cache_dir)
    key = str(w)
    now = datetime.datetime.now()

    entry = manifest.get(key)
    if entry and _cache_hit(entry, daily, now):
        path = cache_dir / entry["file"]
        if path.exists():
            log(f"  [cache hit] w={w} -> {path.name} (fetched {entry['fetched_at']})")
            return path, True

    params = {
        "a": GXP_ACCOUNT, "l": GXP_LOCATION_LAP_POOL, "c": GXP_CATEGORY_PARAM,
        "w": str(w), "hideLastNames": "true", "st": "", "cls": "", "ins": "",
    }

    last_exc = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            resp = requests.get(PRINT_CALENDAR_URL, params=params, headers=_HEADERS, timeout=30)
            resp.raise_for_status()
            content_type = resp.headers.get("Content-Type", "")
            if "pdf" not in content_type.lower() and resp.content[:4] != b"%PDF":
                raise FetchError(
                    f"w={w}: response is not a PDF (Content-Type={content_type!r})"
                )
            filename = f"gxp_w{w}.pdf"
            path = cache_dir / filename
            path.write_bytes(resp.content)
            manifest[key] = {
                "fetched_at": now.isoformat(timespec="seconds"),
                "file": filename,
            }
            _save_manifest(cache_dir, manifest)
            log(f"  [fetched] w={w} -> {path.name} ({len(resp.content)} bytes)")
            return path, False
        except (requests.RequestException, FetchError) as e:
            last_exc = e
            log(f"  [attempt {attempt}/{MAX_ATTEMPTS}] fetch failed for w={w}: {e}")
            if attempt < MAX_ATTEMPTS:
                _sleep(BACKOFF_BASE_SECONDS * attempt)

    raise FetchError(f"w={w}: failed after {MAX_ATTEMPTS} attempts: {last_exc}") from last_exc
