#!/usr/bin/env python3
"""
query_lanes.py
================
Small helper for looking up lane availability from the parsed
lane_schedule.json. Useful both as a CLI tool and as an importable
function (e.g. from a conflict-checking script).

USAGE
-----
    python3 query_lanes.py lane_schedule.json 2026-06-24 18:30

If the exact time isn't a 15-minute boundary, it rounds DOWN to the
nearest 15-minute slot (matching how the pool's schedule grid works --
a slot covers the 15 minutes starting at its label).
"""

import sys
import json
import argparse
import datetime


def round_down_to_slot(time_str, interval_minutes=15):
    h, m = map(int, time_str.split(":"))
    m = (m // interval_minutes) * interval_minutes
    return f"{h:02d}:{m:02d}"


def get_lanes_open(schedule_data, date_str, time_str):
    """
    Returns a dict: {"lanes_open": int, "lane_categories": [...], "time_slot": "HH:MM"}
    or None if the date/time isn't covered by the loaded schedule.
    """
    day = schedule_data["days"].get(date_str)
    if day is None:
        return None
    slot_time = round_down_to_slot(time_str)
    for slot in day["slots"]:
        if slot["time"] == slot_time:
            return {
                "date": date_str,
                "day_name": day["day_name"],
                "time_slot": slot_time,
                "lanes_open": slot["lanes_open"],
                "lane_categories": slot["lane_categories"],
            }
    return None


def get_lanes_for_range(schedule_data, date_str, start_time, end_time):
    """
    Returns the MINIMUM lanes_open across all 15-minute slots between
    start_time and end_time (inclusive of start, exclusive of end) --
    i.e. the worst case during that window, which is the number that
    actually matters for "can I swim laps from 6:30 to 7:30pm".
    """
    day = schedule_data["days"].get(date_str)
    if day is None:
        return None

    start_slot = round_down_to_slot(start_time)
    end_slot = round_down_to_slot(end_time)

    relevant = [s for s in day["slots"] if start_slot <= s["time"] < end_slot]
    if not relevant:
        return None

    min_lanes = min(s["lanes_open"] for s in relevant)
    worst_slot = next(s for s in relevant if s["lanes_open"] == min_lanes)
    return {
        "date": date_str,
        "day_name": day["day_name"],
        "window": f"{start_time}-{end_time}",
        "min_lanes_open": min_lanes,
        "worst_slot_time": worst_slot["time"],
        "worst_slot_categories": worst_slot["lane_categories"],
        "all_slots": relevant,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("schedule_json")
    ap.add_argument("date", help="YYYY-MM-DD")
    ap.add_argument("time", help="HH:MM (24h) -- start time")
    ap.add_argument("end_time", nargs="?", default=None,
                     help="Optional HH:MM end time, to check a whole window")
    args = ap.parse_args()

    with open(args.schedule_json) as f:
        data = json.load(f)

    if args.end_time:
        result = get_lanes_for_range(data, args.date, args.time, args.end_time)
    else:
        result = get_lanes_open(data, args.date, args.time)

    if result is None:
        print(f"No data for {args.date} {args.time} -- date may be outside "
              f"the range currently published by the YMCA "
              f"(available dates: {min(data['days'].keys())} to "
              f"{max(data['days'].keys())}).")
        sys.exit(1)

    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
