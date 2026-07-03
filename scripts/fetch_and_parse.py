#!/usr/bin/env python3
"""
fetch_and_parse.py
===================
Daily orchestration script intended to run via cron on the Raspberry Pi.

Steps:
  1. Fetch https://www.annarborymca.org/aquatics/ and extract the current
     "View Pool Schedule" PDF link (the actual filename/URL changes most
     weeks, e.g. Natatorium-Schedule6-7.pdf -> Natatorium-Schedule6-14.pdf).
  2. Download that PDF.
  3. Run parse_schedule.py logic on it to produce structured JSON.
  4. Write the JSON to a local output path AND (if configured) upload/
     overwrite it in Google Drive so it's reachable from claude.ai chats
     via the Google Drive connector.
  5. Log success/failure clearly so a cron failure is easy to notice
     (e.g. via a log file you can check, or by piping stderr to a
     notification mechanism of your choice).

USAGE
-----
    python3 fetch_and_parse.py

ENVIRONMENT VARIABLES
----------------------
    YMCA_OUTPUT_DIR          Local directory to write lane_schedule.json
                              and the raw downloaded PDF. Default: ./output
    GDRIVE_SERVICE_ACCOUNT   Path to a Google service-account JSON key
                              file. If unset, Drive upload is skipped
                              (local JSON is still written).
    GDRIVE_FOLDER_ID         The Drive folder ID to upload into. Required
                              if GDRIVE_SERVICE_ACCOUNT is set.

See SETUP.md for how to create the service account and share a Drive
folder with it.
"""

import os
import sys
import re
import json
import datetime
import traceback
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
from parse_schedule import parse_schedule_pdf, AVAILABLE_CATEGORY  # noqa: E402

AQUATICS_PAGE_URL = "https://www.annarborymca.org/aquatics/"
OUTPUT_DIR = Path(os.environ.get("YMCA_OUTPUT_DIR", str(Path(__file__).parent.parent / "output")))

# Substrings that flag a URL as definitely not the pool schedule.
_NON_SCHEDULE_KEYWORDS = ("attire", "guideline", "policy", "waiver", "rules", "faq")

_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; YMCAScheduleBot/1.0; personal use)"}


def log(msg):
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    print(f"[{ts}] {msg}", file=sys.stderr)


def _resolve_url(url):
    if url.startswith("/"):
        return "https://www.annarborymca.org" + url
    return url


def _is_likely_schedule_url(url):
    return not any(kw in url.lower() for kw in _NON_SCHEDULE_KEYWORDS)


def _text_looks_like_schedule(text):
    """True if link text suggests it leads to the pool/natatorium schedule."""
    t = text.lower()
    return (
        bool(re.search(r'view\b.{0,30}\bschedule', t)) or
        "pool schedule" in t or
        "natatorium schedule" in t
    )


def _href_looks_like_schedule(href):
    """True if the URL slug itself suggests a natatorium schedule page or PDF."""
    h = href.lower()
    return "natatorium" in h and "schedule" in h and _is_likely_schedule_url(href)


def _find_pdf_on_page(page_url):
    """
    Fetch a URL that is expected to either BE a PDF or link to one.

    The YMCA sometimes serves the PDF directly at a non-.pdf URL (e.g.
    /natatorium-schedule-6-29-7-5/). We detect this via the response's
    Content-Type header or the %PDF magic bytes, and return the URL as-is
    in that case. Otherwise we parse the HTML and return the first PDF
    link, preferring ones with 'natatorium' or 'schedule' in the URL.
    """
    resp = requests.get(page_url, timeout=20, headers=_HEADERS)
    resp.raise_for_status()

    # Check whether the response itself is a PDF.
    content_type = resp.headers.get("Content-Type", "")
    if "pdf" in content_type.lower() or resp.content[:4] == b"%PDF":
        log(f"URL serves the PDF directly (non-.pdf URL): {page_url}")
        return page_url

    html = resp.text
    pdf_links = []
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        pdf_links = [
            _resolve_url(a["href"])
            for a in soup.find_all("a", href=True)
            if a["href"].lower().endswith(".pdf")
        ]
    except ImportError:
        pdf_links = [
            _resolve_url(m)
            for m in re.findall(r'href="([^"]+\.pdf)"', html, re.IGNORECASE)
        ]

    if not pdf_links:
        raise RuntimeError(f"No PDF link found on schedule page: {page_url}")

    preferred = [u for u in pdf_links if "natatorium" in u.lower() or "schedule" in u.lower()]
    return preferred[0] if preferred else pdf_links[0]


def find_current_pdf_url():
    """
    Fetch the aquatics page and resolve the current pool schedule PDF URL.

    Detection strategy (tried in order):

    1. BeautifulSoup — match any <a> whose visible text looks like a
       schedule link ("view * schedule", "pool schedule", "natatorium
       schedule") OR whose href slug contains both "natatorium" and
       "schedule". This handles both direct PDF links and the intermediate
       WordPress page links (/natatorium-schedule-M-D-M-D/) the YMCA now
       uses. The "Schedules" nav-bar link is naturally excluded because
       its text is just "Schedules" and its href lacks "natatorium".

    2. Regex text-based — same text patterns applied to raw HTML.

    3. Regex href pattern — any href containing both "natatorium" and
       "schedule".

    4. Last resort — any PDF href whose filename contains "Natatorium"
       or "Schedule".

    If the matched link points to a page rather than a .pdf, we follow
    it one level with _find_pdf_on_page() to find the embedded PDF.
    Links whose URLs contain non-schedule keywords (attire, guideline,
    policy …) are skipped at every stage.
    """
    resp = requests.get(AQUATICS_PAGE_URL, timeout=20, headers=_HEADERS)
    resp.raise_for_status()
    html = resp.text

    candidate_url = None

    # --- Strategy 1: BeautifulSoup (text or href pattern) ---
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            text = a.get_text(strip=True)
            if _text_looks_like_schedule(text) or _href_looks_like_schedule(href):
                resolved = _resolve_url(href)
                if not _is_likely_schedule_url(resolved):
                    log(f"[WARN] Skipping non-schedule link: {resolved}")
                    continue
                candidate_url = resolved
                log(f"Found schedule link (BS4): {candidate_url}")
                break
    except ImportError:
        log("beautifulsoup4 not installed -- falling back to regex search.")

    # --- Strategy 2: regex text-based ---
    if not candidate_url:
        text_pat = r'(?:view\b.{0,30}\bschedule|pool\s+schedule|natatorium\s+schedule)'
        for pattern in [
            r'href="([^"]+)"[^>]*>\s*' + text_pat,   # href before text in markup
            text_pat + r'.*?href="([^"]+)"',           # text before href in markup
        ]:
            m = re.search(pattern, html, re.IGNORECASE | re.DOTALL)
            if m and _is_likely_schedule_url(m.group(1)):
                candidate_url = _resolve_url(m.group(1))
                log(f"Found schedule link (text regex): {candidate_url}")
                break

    # --- Strategy 3: any href containing "natatorium" + "schedule" ---
    if not candidate_url:
        m = re.search(
            r'href="([^"]*natatorium[^"]*schedule[^"]*|[^"]*schedule[^"]*natatorium[^"]*)"',
            html, re.IGNORECASE,
        )
        if m and _is_likely_schedule_url(m.group(1)):
            candidate_url = _resolve_url(m.group(1))
            log(f"Found schedule link (href pattern): {candidate_url}")

    # --- Strategy 4: last resort — PDF filename contains Natatorium or Schedule ---
    if not candidate_url:
        m = re.search(r'href="([^"]*(?:Natatorium|Schedule)[^"]*\.pdf)"', html, re.IGNORECASE)
        if m:
            candidate_url = _resolve_url(m.group(1))
            log(f"Found schedule PDF (filename fallback): {candidate_url}")

    if not candidate_url:
        raise RuntimeError(
            "Could not find the pool schedule link on the aquatics page. "
            "The site's markup may have changed -- inspect "
            f"{AQUATICS_PAGE_URL} manually."
        )

    # Direct PDF link — done.
    if candidate_url.lower().endswith(".pdf"):
        return candidate_url

    # Intermediate page — follow it to find the embedded PDF.
    log(f"Schedule link is a page (not a PDF); fetching to find the embedded PDF...")
    return _find_pdf_on_page(candidate_url)


def download_pdf(url, dest_path):
    resp = requests.get(url, timeout=30, headers=_HEADERS)
    resp.raise_for_status()
    dest_path.write_bytes(resp.content)
    return dest_path


def _sheet_env():
    """Return (service_account_path, sheet_id) or (None, None) if unconfigured."""
    return os.environ.get("GDRIVE_SERVICE_ACCOUNT"), os.environ.get("GSHEET_ID")


def update_google_sheet(schedule_data):
    """
    Write lap-lane availability into the configured Google Sheet and
    append an OK row to the UpdateInfo log.
    No-op if GDRIVE_SERVICE_ACCOUNT or GSHEET_ID is unset.
    """
    service_account_path, sheet_id = _sheet_env()

    if not service_account_path:
        log("GDRIVE_SERVICE_ACCOUNT not set -- skipping Sheets update.")
        return
    if not sheet_id:
        log("GSHEET_ID not set -- skipping Sheets update.")
        return

    from update_sheet import update_sheet, write_run_log
    update_sheet(service_account_path, sheet_id, schedule_data)
    days_count = len(schedule_data.get("days", {}))
    write_run_log(
        service_account_path, sheet_id,
        status="OK",
        pdf_url=schedule_data.get("source_pdf_url", ""),
        days_parsed=days_count,
        details=f"Parsed {days_count} day(s) successfully.",
    )
    log(f"Updated Google Sheet (id={sheet_id}).")


def _log_run_error(pdf_url, tb_str):
    """
    Append an ERROR row to the UpdateInfo tab. Silently no-ops if
    GDRIVE_SERVICE_ACCOUNT or GSHEET_ID is not configured, and swallows
    any exception so the original error is what propagates.
    """
    service_account_path, sheet_id = _sheet_env()
    if not service_account_path or not sheet_id:
        return
    try:
        from update_sheet import write_run_log
        write_run_log(
            service_account_path, sheet_id,
            status="ERROR",
            pdf_url=pdf_url or "",
            details=tb_str,
        )
        log("Error details written to UpdateInfo sheet.")
    except Exception as inner:
        log(f"[WARN] Could not write error to UpdateInfo sheet: {inner}")


def upload_to_drive(local_json_path):
    """
    Upload/overwrite the JSON file in Google Drive using a service
    account. No-op (with a log message) if not configured.
    """
    service_account_path = os.environ.get("GDRIVE_SERVICE_ACCOUNT")
    folder_id = os.environ.get("GDRIVE_FOLDER_ID")

    if not service_account_path:
        log("GDRIVE_SERVICE_ACCOUNT not set -- skipping Drive upload "
            "(local JSON file is still up to date).")
        return

    if not folder_id:
        raise RuntimeError("GDRIVE_SERVICE_ACCOUNT is set but GDRIVE_FOLDER_ID is not.")

    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    creds = service_account.Credentials.from_service_account_file(
        service_account_path, scopes=["https://www.googleapis.com/auth/drive"]
    )
    drive = build("drive", "v3", credentials=creds)

    filename = local_json_path.name

    # Check whether a file with this name already exists in the target
    # folder; if so, update it in place rather than creating a duplicate.
    # drive.file scope only sees files the app itself created; the broader
    # drive scope lets us reliably search the shared folder.
    query = f"name = '{filename}' and '{folder_id}' in parents and trashed = false"
    existing = drive.files().list(q=query, fields="files(id, name)").execute()
    media = MediaFileUpload(str(local_json_path), mimetype="application/json")

    if existing.get("files"):
        file_id = existing["files"][0]["id"]
        drive.files().update(fileId=file_id, media_body=media).execute()
        log(f"Updated existing Drive file '{filename}' (id={file_id}).")
    else:
        metadata = {"name": filename, "parents": [folder_id]}
        created = drive.files().create(body=metadata, media_body=media, fields="id").execute()
        log(f"Created new Drive file '{filename}' (id={created['id']}).")


def main():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    pdf_path = OUTPUT_DIR / "latest_schedule.pdf"
    json_path = OUTPUT_DIR / "lane_schedule.json"

    pdf_url = None  # kept in scope so the except block can include it in the error log
    try:
        log("Resolving current PDF link from aquatics page...")
        pdf_url = find_current_pdf_url()
        log(f"Found PDF URL: {pdf_url}")

        log("Downloading PDF...")
        download_pdf(pdf_url, pdf_path)
        log(f"Downloaded to {pdf_path} ({pdf_path.stat().st_size} bytes).")

        log("Parsing PDF...")
        days, legend = parse_schedule_pdf(str(pdf_path), debug=True)

        if not days:
            raise RuntimeError(
                "Parser returned zero days. The PDF's layout likely changed "
                "in a way that breaks the geometry assumptions in "
                "parse_schedule.py. NOT overwriting the previous good JSON "
                "output -- investigate before re-running."
            )

        output = {
            "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "source_pdf_url": pdf_url,
            "legend": legend,
            "available_category": AVAILABLE_CATEGORY,
            "days": days,
        }

        # Write atomically: write to a temp file then rename, so a crash
        # mid-write never leaves a corrupted JSON in place of a good one.
        tmp_path = json_path.with_suffix(".json.tmp")
        with open(tmp_path, "w") as f:
            json.dump(output, f, indent=2)
        tmp_path.replace(json_path)

        log(f"Wrote {len(days)} day(s) to {json_path}.")

        upload_to_drive(json_path)
        update_google_sheet(output)
        log("Done.")

    except Exception:
        tb = traceback.format_exc()
        log("FAILED:\n" + tb)
        _log_run_error(pdf_url, tb)
        sys.exit(1)


if __name__ == "__main__":
    main()
