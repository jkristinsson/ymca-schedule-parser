#!/usr/bin/env python3
"""
update_sheet.py
================
Writes lap-lane availability from the parsed schedule JSON into a
Google Sheet with a pivot-table layout (dates as rows, 15-min
timeslots as columns).

Fixed time range: 05:00–21:00 in 15-minute increments (65 columns).
Only counts lap-swim lanes (lane_categories[0:6]); the family pool
(index 6) is excluded.
Closed or missing timeslots are written as 0, never left blank.

Public API:
  update_sheet(service_account_path, sheet_id, schedule)
      Write/update the Schedule tab with the latest parsed data.

  write_run_log(service_account_path, sheet_id, status, pdf_url,
                days_parsed=0, details="")
      Append one row to the UpdateInfo tab for this run.
      Called on both success and error paths from fetch_and_parse.py.
"""

from datetime import datetime
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

SCHEDULE_TAB = "Schedule"
UPDATE_INFO_TAB = "UpdateInfo"

# Fixed column range: 05:00, 05:15, …, 21:00 (65 slots)
TIMESLOTS = [
    f"{m // 60:02d}:{m % 60:02d}"
    for m in range(5 * 60, 21 * 60 + 1, 15)
]

_UPDATE_INFO_HEADERS = ["Run At", "Status", "Days Parsed", "PDF File", "PDF URL", "Details"]


def _end_time(t: str) -> str:
    h, m = map(int, t.split(":"))
    total = h * 60 + m + 15
    return f"{total // 60:02d}:{total % 60:02d}"


def _count_open_lap_lanes(slot: dict) -> int:
    cats = slot.get("lane_categories", [])
    return sum(1 for c in cats[:6] if c == "OPEN_LAP")


def _build_service(service_account_path: str):
    creds = Credentials.from_service_account_file(service_account_path, scopes=_SCOPES)
    return build("sheets", "v4", credentials=creds)


def _ensure_schedule_tab(service, sheet_id: str) -> int:
    """
    Ensure the main data tab is named SCHEDULE_TAB ("Schedule").
    If "Sheet1" exists and "Schedule" doesn't, rename it in place.
    If neither exists, create a new "Schedule" tab.
    Returns the numeric sheetId of the Schedule tab.
    """
    meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
    tabs = {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta["sheets"]}

    if SCHEDULE_TAB in tabs:
        return tabs[SCHEDULE_TAB]

    if "Sheet1" in tabs:
        service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": [{"updateSheetProperties": {
                "properties": {"sheetId": tabs["Sheet1"], "title": SCHEDULE_TAB},
                "fields": "title",
            }}]}
        ).execute()
        return tabs["Sheet1"]

    resp = service.spreadsheets().batchUpdate(
        spreadsheetId=sheet_id,
        body={"requests": [{"addSheet": {"properties": {"title": SCHEDULE_TAB}}}]}
    ).execute()
    return resp["replies"][0]["addSheet"]["properties"]["sheetId"]


def _ensure_update_info_tab(service, sheet_id: str) -> None:
    meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
    existing_names = {s["properties"]["title"] for s in meta["sheets"]}
    if UPDATE_INFO_TAB not in existing_names:
        service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": [{"addSheet": {"properties": {"title": UPDATE_INFO_TAB}}}]}
        ).execute()


def _ensure_update_info_headers(service, sheet_id: str) -> None:
    """Write the log-table header row if the tab is empty or has old-format content."""
    existing = service.spreadsheets().values().get(
        spreadsheetId=sheet_id,
        range=f"{UPDATE_INFO_TAB}!A1"
    ).execute()
    has_header = (existing.get("values") or [[""]])[0][0] == _UPDATE_INFO_HEADERS[0]
    if not has_header:
        # Clear any legacy key-value rows and start a clean log table
        service.spreadsheets().values().clear(
            spreadsheetId=sheet_id,
            range=f"{UPDATE_INFO_TAB}!A:F"
        ).execute()
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f"{UPDATE_INFO_TAB}!A1",
            valueInputOption="RAW",
            body={"values": [_UPDATE_INFO_HEADERS]}
        ).execute()


def _ensure_headers(service, sheet_id: str) -> None:
    existing = service.spreadsheets().values().get(
        spreadsheetId=sheet_id,
        range=f"{SCHEDULE_TAB}!A1"
    ).execute()
    current_a1 = (existing.get("values") or [[""]])[0][0]
    if current_a1 != "Date":
        row1 = ["Date"] + TIMESLOTS
        row2 = [""] + [_end_time(t) for t in TIMESLOTS]
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f"{SCHEDULE_TAB}!A1",
            valueInputOption="RAW",
            body={"values": [row1, row2]}
        ).execute()


def _read_date_index(service, sheet_id: str) -> dict:
    result = service.spreadsheets().values().get(
        spreadsheetId=sheet_id,
        range=f"{SCHEDULE_TAB}!A:A"
    ).execute()
    index = {}
    for i, row in enumerate(result.get("values", [])):
        if i < 2:  # skip header rows
            continue
        if row:
            index[row[0]] = i + 1  # 1-based row number
    return index


def _build_data_row(date_str: str, slots_by_time: dict) -> list:
    return [date_str] + [slots_by_time.get(t, 0) for t in TIMESLOTS]


def _write_rows(service, sheet_id: str, updates: list, new_rows: list) -> None:
    if updates:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=sheet_id,
            body={"valueInputOption": "RAW", "data": updates}
        ).execute()
    if new_rows:
        service.spreadsheets().values().append(
            spreadsheetId=sheet_id,
            range=f"{SCHEDULE_TAB}!A1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": new_rows}
        ).execute()


def _apply_formatting(service, sheet_id: str, schedule_tab_id: int,
                      sunday_row_numbers: list) -> None:
    if not sunday_row_numbers:
        return
    requests = [
        {
            "updateBorders": {
                "range": {
                    "sheetId": schedule_tab_id,
                    "startRowIndex": row_num - 1,  # 0-indexed
                    "endRowIndex": row_num,
                    "startColumnIndex": 0,
                    "endColumnIndex": len(TIMESLOTS) + 1,
                },
                "bottom": {
                    "style": "SOLID_MEDIUM",
                    "color": {"red": 0, "green": 0, "blue": 0},
                }
            }
        }
        for row_num in sunday_row_numbers
    ]
    service.spreadsheets().batchUpdate(
        spreadsheetId=sheet_id,
        body={"requests": requests}
    ).execute()


def write_run_log(
    service_account_path: str,
    sheet_id: str,
    status: str,
    pdf_url: str,
    days_parsed: int = 0,
    details: str = "",
) -> None:
    """
    Append one row to the UpdateInfo tab recording this run's outcome.
    Creates the tab and writes the header row if they don't exist yet.
    Migrates from the old 3-row key-value format if necessary.

    Columns: Run At | Status | Days Parsed | PDF File | PDF URL | Details
    """
    service = _build_service(service_account_path)
    _ensure_update_info_tab(service, sheet_id)
    _ensure_update_info_headers(service, sheet_id)

    pdf_file = pdf_url.rstrip("/").split("/")[-1] if pdf_url else ""
    row = [
        datetime.now().isoformat(timespec="seconds"),
        status,
        days_parsed if days_parsed else "",
        pdf_file,
        pdf_url,
        details,
    ]
    service.spreadsheets().values().append(
        spreadsheetId=sheet_id,
        range=f"{UPDATE_INFO_TAB}!A1",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": [row]}
    ).execute()


def update_sheet(service_account_path: str, sheet_id: str, schedule: dict) -> None:
    service = _build_service(service_account_path)
    schedule_tab_id = _ensure_schedule_tab(service, sheet_id)
    _ensure_headers(service, sheet_id)

    date_index = _read_date_index(service, sheet_id)

    updates = []
    new_rows = []
    for date_str in sorted(schedule.get("days", {}).keys()):
        slots_by_time = {
            slot["time"]: _count_open_lap_lanes(slot)
            for slot in schedule["days"][date_str].get("slots", [])
        }
        row = _build_data_row(date_str, slots_by_time)
        if date_str in date_index:
            updates.append({
                "range": f"{SCHEDULE_TAB}!A{date_index[date_str]}",
                "values": [row],
            })
        else:
            new_rows.append(row)

    _write_rows(service, sheet_id, updates, new_rows)

    # Re-read to include newly appended rows, then apply Sunday borders
    date_index = _read_date_index(service, sheet_id)
    sunday_rows = [
        row_num for date_str, row_num in date_index.items()
        if datetime.strptime(date_str, "%Y-%m-%d").weekday() == 6
    ]
    _apply_formatting(service, sheet_id, schedule_tab_id, sunday_rows)
