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
"""

from datetime import datetime
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build

_SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# Fixed column range: 05:00, 05:15, …, 21:00 (65 slots)
TIMESLOTS = [
    f"{m // 60:02d}:{m % 60:02d}"
    for m in range(5 * 60, 21 * 60 + 1, 15)
]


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


def _ensure_headers(service, sheet_id: str) -> None:
    existing = service.spreadsheets().values().get(
        spreadsheetId=sheet_id,
        range="Sheet1!A1"
    ).execute()
    current_a1 = (existing.get("values") or [[""]])[0][0]
    if current_a1 != "Date":
        row1 = ["Date"] + TIMESLOTS
        row2 = [""] + [_end_time(t) for t in TIMESLOTS]
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range="Sheet1!A1",
            valueInputOption="RAW",
            body={"values": [row1, row2]}
        ).execute()


def _read_date_index(service, sheet_id: str) -> dict:
    result = service.spreadsheets().values().get(
        spreadsheetId=sheet_id,
        range="Sheet1!A:A"
    ).execute()
    index = {}
    for i, row in enumerate(result.get("values", [])):
        if i < 2:  # skip header rows
            continue
        if row:
            index[row[0]] = i + 1  # convert to 1-based row number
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
            range="Sheet1!A1",
            valueInputOption="RAW",
            insertDataOption="INSERT_ROWS",
            body={"values": new_rows}
        ).execute()


def _ensure_update_info_sheet(service, sheet_id: str) -> None:
    meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
    existing_names = {s["properties"]["title"] for s in meta["sheets"]}
    if "UpdateInfo" not in existing_names:
        service.spreadsheets().batchUpdate(
            spreadsheetId=sheet_id,
            body={"requests": [{"addSheet": {"properties": {"title": "UpdateInfo"}}}]}
        ).execute()


def _write_update_info(service, sheet_id: str, generated_at: str, source_pdf_url: str) -> None:
    pdf_name = source_pdf_url.split("/")[-1] if source_pdf_url else ""
    rows = [
        ["Last Updated", generated_at],
        ["PDF Name", pdf_name],
        ["PDF Link", source_pdf_url],
    ]
    service.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range="UpdateInfo!A1",
        valueInputOption="RAW",
        body={"values": rows}
    ).execute()


def _apply_formatting(service, sheet_id: str, sunday_row_numbers: list) -> None:
    if not sunday_row_numbers:
        return
    meta = service.spreadsheets().get(spreadsheetId=sheet_id).execute()
    grid_id = meta["sheets"][0]["properties"]["sheetId"]

    requests = [
        {
            "updateBorders": {
                "range": {
                    "sheetId": grid_id,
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


def update_sheet(service_account_path: str, sheet_id: str, schedule: dict) -> None:
    service = _build_service(service_account_path)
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
            updates.append({"range": f"Sheet1!A{date_index[date_str]}", "values": [row]})
        else:
            new_rows.append(row)

    _write_rows(service, sheet_id, updates, new_rows)

    # Re-read to include newly appended rows, then apply Sunday borders
    date_index = _read_date_index(service, sheet_id)
    sunday_rows = [
        row_num for date_str, row_num in date_index.items()
        if datetime.strptime(date_str, "%Y-%m-%d").weekday() == 6
    ]
    _apply_formatting(service, sheet_id, sunday_rows)

    _ensure_update_info_sheet(service, sheet_id)
    _write_update_info(
        service, sheet_id,
        schedule.get("generated_at", ""),
        schedule.get("source_pdf_url", ""),
    )
