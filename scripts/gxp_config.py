#!/usr/bin/env python3
"""
gxp_config.py
=============
Shared constants and small helpers for the GXP (GroupExPro) lane-schedule
pipeline. See incoming/ymca-schedule-migration-brief.md and
incoming/lane-schedule-implementation-spec.md for the research this is
based on.

Nothing in here does I/O -- safe to import from any gxp_* module or a
test without side effects.
"""

import datetime
from datetime import timezone

# --- GXP endpoint identifiers (brief §1, §2) --------------------------------
GXP_ACCOUNT = "1031"          # Ann Arbor YMCA
GXP_LOCATION_LAP_POOL = "7635"
GXP_LOCATION_FAMILY_POOL = "7634"   # not used -- Lap Pool only, per brief §1.5
GXP_CATEGORY_PARAM = "category"     # literal string; untested alternatives, leave as-is

PRINT_CALENDAR_URL = "https://groupexpro.com/schedule/print_calendar.php"
REFERER = "https://www.annarborymca.org/"
# Contact address included per groupexpro.com's robots.txt disallowing agents
# (brief §1.6) -- this is a personal, once-daily-ish fetch, kept identifiable.
USER_AGENT = "YMCAScheduleBot/1.0 (personal use; contact: johannes@kristinsson.se)"

# --- Env var names -----------------------------------------------------------
ENV_GDOC_ID = "GDOC_ID"
ENV_SERVICE_ACCOUNT = "GDRIVE_SERVICE_ACCOUNT"  # reuse existing var from the Sheet pipeline

# --- Facility hours (spec §4, prototype HOURS) -------------------------------
# weekday(): 0=Monday ... 6=Sunday
FACILITY_HOURS = {
    0: ("05:30", "21:00"), 1: ("05:30", "21:00"), 2: ("05:30", "21:00"),
    3: ("05:30", "21:00"), 4: ("05:30", "21:00"),
    5: ("07:00", "18:00"), 6: ("07:00", "18:00"),
}

# --- Class name -> availability category (brief §5.4) ------------------------
# Two special markers:
#   "OPEN_LAP"             counts toward "lanes free"
#   "__FAMILY_POOL_ONLY__" should never reach the Lap Pool parser; kept here
#                           only so an unexpected sighting is a known name,
#                           not an UNKNOWN.
CLASS_TO_CATEGORY = {
    "Lap Swim": "OPEN_LAP",
    "Masters Swim": "SWIM_TEAM",
    "Barracudas Swim Team": "SWIM_TEAM",
    "Swim Lessons": "GROUP_PRIVATE",
    "Swim Lessons - Deep End": "GROUP_PRIVATE",
    "AquaAerobics": "ADULT_FITNESS",
    "Water Walking": "ADULT_FITNESS",
    "AOA - Deep End": "ADULT_FITNESS",
    "Arthritis -  Deep End": "ADULT_FITNESS",  # double space is literal, brief §5.4
    "Arthritis Plus - Deep End": "ADULT_FITNESS",
    "Programming- No Open Swim": "YMCA_PROGRAMMING",
    "Lifeguard Certification Course": "YMCA_PROGRAMMING",
    "Open Swim - All Areas": "__FAMILY_POOL_ONLY__",
    "Open Swim - Zero Depth": "__FAMILY_POOL_ONLY__",
}
AVAILABLE_CATEGORY = "OPEN_LAP"

# --- Fetch windows (spec §2) --------------------------------------------------
WINDOW_OFFSETS_DAYS = [0, 7, 14]   # today, +7d, +13d(end), +14d..+20d
PROVISIONAL_AFTER_DAYS = 14         # spec §4: days beyond +14 -> [PROVISIONAL]


def w_param(start_date):
    """Epoch for a 7-day GXP window beginning on start_date (brief §1.2).

    Anchored to noon UTC -- stays on the intended calendar date for any
    server timezone from UTC-11 to UTC+11.
    """
    return int(datetime.datetime(
        start_date.year, start_date.month, start_date.day,
        12, 0, tzinfo=timezone.utc,
    ).timestamp())


def facility_hours_minutes(date_obj):
    """(open_minutes, close_minutes) since midnight for a given date."""
    open_s, close_s = FACILITY_HOURS[date_obj.weekday()]
    oh, om = map(int, open_s.split(":"))
    ch, cm = map(int, close_s.split(":"))
    return oh * 60 + om, ch * 60 + cm


# --- Known facility closures (manual override; GXP has no way to represent
# this -- it just stops returning bookings, indistinguishable from
# not-yet-published) --------------------------------------------------------
# Each entry: (start_date, end_date, reason). Both dates inclusive.
FACILITY_CLOSURES = [
    (datetime.date(2026, 8, 30), datetime.date(2026, 9, 6), "Closed for renovations"),
]


def closure_reason(date_obj):
    """Reason string if date_obj falls within a known closure, else None."""
    for start, end, reason in FACILITY_CLOSURES:
        if start <= date_obj <= end:
            return reason
    return None
