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
PDF_LINK_TEXT = "View Pool Schedule"


def log(msg):
    ts = datetime.datetime.now().isoformat(timespec="seconds")
    print(f"[{ts}] {msg}", file=sys.stderr)


def _resolve_url(url):
    if url.startswith("/"):
        return "https://www.annarborymca.org" + url
    return url


def find_current_pdf_url():
    """
    Fetch the aquatics page and find the href of the link whose visible
    text is "View Pool Schedule" (or close to it). We search for the
    pattern rather than hardcoding a URL, since the Y renames the PDF
    file most weeks.

    Primary method: real HTML parsing via BeautifulSoup (robust to
    nested tags like <a><span>View Pool Schedule</span></a>).
    Fallback: regex search for any .pdf link containing "Natatorium" or
    "Schedule" in the filename, in case the link text itself changes.
    """
    resp = requests.get(AQUATICS_PAGE_URL, timeout=20, headers={
        "User-Agent": "Mozilla/5.0 (compatible; YMCAScheduleBot/1.0; personal use)"
    })
    resp.raise_for_status()
    html = resp.text

    # Keywords that flag a PDF as definitely not the pool schedule.
    # If the site accidentally points "View Pool Schedule" at one of these,
    # skip it and let the regex fallbacks find the real schedule by URL pattern.
    _NON_SCHEDULE_KEYWORDS = ("attire", "guideline", "policy", "waiver", "rules", "faq")

    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if PDF_LINK_TEXT.lower() in a.get_text(strip=True).lower() and \
               href.lower().endswith(".pdf"):
                if any(kw in href.lower() for kw in _NON_SCHEDULE_KEYWORDS):
                    log(f"[WARN] Primary 'View Pool Schedule' link points to a "
                        f"non-schedule PDF ({href}); skipping and trying fallbacks.")
                    continue
                return _resolve_url(href)
    except ImportError:
        log("beautifulsoup4 not installed -- falling back to regex link search.")

    def _is_likely_schedule(url):
        return not any(kw in url.lower() for kw in _NON_SCHEDULE_KEYWORDS)

    # Fallback 1: link text directly precedes/follows href in raw markup.
    # Apply the same non-schedule filter so we don't pick up the same bad URL
    # that the BS4 pass already rejected.
    match = re.search(
        r'href="([^"]+\.pdf)"[^>]*>\s*' + re.escape(PDF_LINK_TEXT),
        html, re.IGNORECASE,
    )
    if match and not _is_likely_schedule(match.group(1)):
        log(f"[WARN] Fallback-1a matched a non-schedule PDF ({match.group(1)}); skipping.")
        match = None
    if not match:
        match = re.search(
            re.escape(PDF_LINK_TEXT) + r'.*?href="([^"]+\.pdf)"',
            html, re.IGNORECASE | re.DOTALL,
        )
        if match and not _is_likely_schedule(match.group(1)):
            log(f"[WARN] Fallback-1b matched a non-schedule PDF ({match.group(1)}); skipping.")
            match = None
    # Fallback 2: any uploads PDF with "Natatorium" or "Schedule" in the name.
    # This regex is already URL-pattern-based so non-schedule PDFs won't match.
    if not match:
        match = re.search(r'href="([^"]*(?:Natatorium|Schedule)[^"]*\.pdf)"', html, re.IGNORECASE)

    if not match:
        raise RuntimeError(
            "Could not find the 'View Pool Schedule' PDF link on the aquatics "
            "page. The site's markup may have changed -- inspect "
            f"{AQUATICS_PAGE_URL} manually."
        )

    return _resolve_url(match.group(1))


def download_pdf(url, dest_path):
    resp = requests.get(url, timeout=30, headers={
        "User-Agent": "Mozilla/5.0 (compatible; YMCAScheduleBot/1.0; personal use)"
    })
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
        service_account_path, scopes=["https://www.googleapis.com/auth/drive.file"]
    )
    drive = build("drive", "v3", credentials=creds)

    filename = local_json_path.name

    # Check whether a file with this name already exists in the target
    # folder; if so, update it in place rather than creating a duplicate.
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
