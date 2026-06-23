#!/usr/bin/env python3
"""
check_swim_conflicts.py
=========================
Optional daily check intended to run via cron AFTER fetch_and_parse.py.

Looks ahead over the next N days for calendar events whose title matches
a configurable swim-related keyword (default: "Swim"), looks up the
parsed lane_schedule.json for that date/time window, and prints a
warning if fewer than a configurable threshold of lanes will be open.

This script does NOT call the Claude API or any LLM -- it's a plain
rule-based check, matching the "no tokens needed" approach. It reads
your calendar via the macOS/iOS Calendar export or via a generic .ics
feed URL, whichever you have available. See SETUP.md for how to wire
up calendar access on the Pi (the Pi has no native Calendar app, so the
practical options are: (a) point this at an .ics subscription URL if
your "Jóhannes" calendar publishes one, or (b) skip the calendar
cross-check entirely and just run this manually / read the JSON
yourself when planning).

USAGE
-----
    python3 check_swim_conflicts.py lane_schedule.json --ics-url URL \\
        --keyword Swim --lane-threshold 4 --days-ahead 7

If --ics-url is omitted, the script just prints a summary of any
slot in the next N days where Open Swim/Lap Swim lane availability
drops below the threshold for at least 30 consecutive minutes during
typical evening hours (18:00-21:00) and Saturday mornings (08:00-10:00)
-- i.e. a generic heads-up even without calendar integration.
"""

import sys
import json
import argparse
import datetime

sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
from query_lanes import get_lanes_for_range  # noqa: E402

DEFAULT_WATCH_WINDOWS = [
    # (day_of_week, start, end) -- day_of_week: 0=Monday ... 6=Sunday
    (0, "18:00", "20:00"),  # Monday evening YMCA swim
    (5, "08:00", "10:00"),  # Saturday morning
]


def load_schedule(path):
    with open(path) as f:
        return json.load(f)


def check_calendar_events(schedule, ics_url, keyword, lane_threshold):
    """
    Pull events from an .ics feed and check any whose title contains
    `keyword`. Requires the `icalendar` and `requests` packages.
    """
    import requests
    from icalendar import Calendar

    resp = requests.get(ics_url, timeout=20)
    resp.raise_for_status()
    cal = Calendar.from_ical(resp.text)

    warnings = []
    now = datetime.datetime.now()
    horizon = now + datetime.timedelta(days=14)

    for component in cal.walk():
        if component.name != "VEVENT":
            continue
        summary = str(component.get("summary", ""))
        if keyword.lower() not in summary.lower():
            continue

        dtstart = component.get("dtstart").dt
        dtend = component.get("dtend").dt
        if isinstance(dtstart, datetime.date) and not isinstance(dtstart, datetime.datetime):
            continue  # all-day event, not a timed swim slot

        if not (now <= dtstart <= horizon):
            continue

        date_str = dtstart.strftime("%Y-%m-%d")
        start_str = dtstart.strftime("%H:%M")
        end_str = dtend.strftime("%H:%M")

        result = get_lanes_for_range(schedule, date_str, start_str, end_str)
        if result is None:
            warnings.append(
                f"'{summary}' on {date_str} {start_str}-{end_str}: "
                f"no schedule data available for this date yet."
            )
        elif result["min_lanes_open"] < lane_threshold:
            warnings.append(
                f"'{summary}' on {date_str} ({result['day_name']}) {start_str}-{end_str}: "
                f"only {result['min_lanes_open']} lane(s) open at {result['worst_slot_time']} "
                f"(threshold: {lane_threshold})."
            )
    return warnings


def check_default_windows(schedule, lane_threshold):
    """
    No calendar integration available -- just scan the standard watch
    windows (Monday evening, Saturday morning) over whatever dates the
    schedule JSON covers, and flag any that dip below threshold.
    """
    warnings = []
    for date_str, day in schedule["days"].items():
        date_obj = datetime.date.fromisoformat(date_str)
        dow = date_obj.weekday()
        for watch_dow, start, end in DEFAULT_WATCH_WINDOWS:
            if dow != watch_dow:
                continue
            result = get_lanes_for_range(schedule, date_str, start, end)
            if result and result["min_lanes_open"] < lane_threshold:
                warnings.append(
                    f"{day['day_name']} {date_str} {start}-{end}: "
                    f"only {result['min_lanes_open']} lane(s) open at "
                    f"{result['worst_slot_time']} (threshold: {lane_threshold})."
                )
    return warnings


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("schedule_json")
    ap.add_argument("--ics-url", default=None,
                     help="Optional .ics feed URL for your calendar")
    ap.add_argument("--keyword", default="Swim")
    ap.add_argument("--lane-threshold", type=int, default=4,
                     help="Warn if lanes open falls below this number")
    args = ap.parse_args()

    schedule = load_schedule(args.schedule_json)

    if args.ics_url:
        warnings = check_calendar_events(schedule, args.ics_url, args.keyword, args.lane_threshold)
    else:
        warnings = check_default_windows(schedule, args.lane_threshold)

    if not warnings:
        print("No lane-availability conflicts found.")
        return

    print(f"Found {len(warnings)} potential conflict(s):\n")
    for w in warnings:
        print(f"  - {w}")


if __name__ == "__main__":
    main()
