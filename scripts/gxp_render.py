#!/usr/bin/env python3
"""
gxp_render.py
=============
Turns parsed ClassEntry lists into the lane-availability document body.
Interval-merging logic adapted from incoming/gxp_render_prototype.py;
document framing (STATUS / HOW TO READ THIS / SCHEDULE / ERRORS) matches
incoming/lane-schedule-doc-SAMPLE.txt (spec §5).

Key rules (spec §4):
  - Half-open intervals [start, end) -- a class ending 12:15 does not
    occupy the 12:15 slot.
  - Pessimistic conflict resolution -- any non-OPEN_LAP category wins
    over Lap Swim on a contested lane; both names are reported on a `!`
    line.
  - Unscheduled lanes inside opening hours -> "NOT SCHEDULED", never
    "free".
  - Days beyond +14 -> "[PROVISIONAL]".
"""

import collections
import datetime

from gxp_config import AVAILABLE_CATEGORY, facility_hours_minutes
from gxp_lanes import rng

VENUE_HEADER = (
    "YMCA LAP SWIM — LANE AVAILABILITY SCHEDULE\n"
    "Tom & Debby McMullen Aquatics Center · Ann Arbor YMCA · 400 West Washington St\n"
    "Lap Pool, 6 lanes"
)

HOW_TO_READ = (
    "HOW TO READ THIS  (notes for Claude)\n"
    "  - This file is regenerated in full every 8 hours. It always begins with today.\n"
    "  - \"N lanes free\" = lanes available for open LAP SWIM in that time range.\n"
    "    Ranges are half-open: 09:00-12:15 means swimming ends as 12:15 begins.\n"
    "  - Text after \"|\" is what occupies the remaining lanes, with lane numbers.\n"
    "  - \"NOT SCHEDULED\" means the pool is open but no activity is booked on those\n"
    "    lanes. Treat as UNAVAILABLE, not as free. It usually appears in the last\n"
    "    15 minutes before closing.\n"
    "  - Lines beginning \"!\" flag a conflict in the YMCA's own source data, where two\n"
    "    activities claim the same lane. The lane is counted as UNAVAILABLE\n"
    "    (pessimistic). Real availability may be one lane higher.\n"
    "  - Days marked [PROVISIONAL] are beyond roughly two weeks out. GroupEx Pro\n"
    "    projects a recurring weekly template that far ahead, so treat those as a\n"
    "    likely pattern rather than a confirmed schedule.\n"
    "  - Days marked [STALE -- from <date>] use the last successfully fetched data\n"
    "    for that day, not this run's -- something failed. Say so before answering.\n"
    "  - Days marked [CLOSED] are a known facility closure (e.g. renovations),\n"
    "    not a data problem -- the pool is not available at all that day.\n"
    "  - If \"Last successful fetch\" is more than 24 hours before \"Last updated\",\n"
    "    the whole schedule below may be stale. Say so before answering.\n"
    "  - This is a live schedule. YMCA Aquatics staff may claim a lane at any time.\n"
    "    Answers should be advisory. Questions: aquatics@annarborymca.org"
)


def _hhmm(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _state_key(lane_owner):
    return tuple(
        (lane_owner[l].class_name, lane_owner[l].category) if l in lane_owner else None
        for l in range(1, 7)
    )


def day_intervals(date_obj, entries):
    """Collapse a day's ClassEntry list into merged availability segments.

    Returns (open_min, close_min, segments, conflicts) where each segment
    is [start_min, end_min, {lane: ClassEntry}] and each conflict is
    (start_min, lane, name_that_lost, name_that_won).
    """
    open_m, close_m = facility_hours_minutes(date_obj)
    bounds = {open_m, close_m}
    for e in entries:
        bounds.add(max(e.start_min, open_m))
        bounds.add(min(e.end_min, close_m))
    bounds = sorted(b for b in bounds if open_m <= b <= close_m)

    conflicts, segs = [], []
    for a, b in zip(bounds, bounds[1:]):
        lane_owner = {}
        for e in entries:
            if e.start_min <= a and e.end_min >= b:
                for lane in e.lanes:
                    prev = lane_owner.get(lane)
                    if prev is None:
                        lane_owner[lane] = e
                    elif prev.category != e.category:
                        conflicts.append((a, lane, prev.class_name, e.class_name))
                        if prev.category == AVAILABLE_CATEGORY:
                            lane_owner[lane] = e  # pessimistic: non-lap wins
        segs.append([a, b, lane_owner])

    merged = []
    for seg in segs:
        if merged and _state_key(merged[-1][2]) == _state_key(seg[2]):
            merged[-1][1] = seg[1]
        else:
            merged.append(seg)
    return open_m, close_m, merged, conflicts


def describe(seg):
    """One merged segment -> (n_free, free_range_str, other_occupants_str)."""
    _, _, lane_owner = seg
    free = sorted(
        l for l in range(1, 7)
        if l in lane_owner and lane_owner[l].category == AVAILABLE_CATEGORY
    )
    others = collections.defaultdict(list)
    for l in range(1, 7):
        e = lane_owner.get(l)
        if e is None:
            others["NOT SCHEDULED"].append(l)
        elif e.category != AVAILABLE_CATEGORY:
            others[e.class_name].append(l)
    bits = [f"{name} on {rng(lanes)}" for name, lanes in sorted(others.items())]
    return len(free), rng(free), "; ".join(bits)


def render_day(date_obj, entries, today, provisional_after, stale_from=None, closed_reason=None):
    """One day -> (lines, conflict_count). `stale_from` marks a
    cache-substituted day (spec §6: `[STALE -- from <date>]`). `closed_reason`
    marks a known facility closure -- takes priority over stale/provisional,
    since it's a known fact, not a guess about missing data."""
    tag = " (TODAY)" if date_obj == today else ""
    if closed_reason is not None:
        lines = [
            f"--- {date_obj.strftime('%A, %B %-d')}{tag} [CLOSED] ---",
            f"    POOL CLOSED -- {closed_reason}",
            "",
        ]
        return lines, 0

    open_m, close_m, segs, conflicts = day_intervals(date_obj, entries)
    if date_obj > provisional_after:
        tag += " [PROVISIONAL]"
    if stale_from is not None:
        tag += f" [STALE -- from {stale_from.isoformat()}]"

    lines = [f"--- {date_obj.strftime('%A, %B %-d')}{tag} ---",
             f"    Pool open {_hhmm(open_m)}-{_hhmm(close_m)}"]
    for a, b, lane_owner in segs:
        n, free_range, other = describe((a, b, lane_owner))
        line = f"    {_hhmm(a)}-{_hhmm(b)}   {n} lane{'' if n == 1 else 's'} free"
        if free_range != "-":
            line += f" ({free_range})"
        if other:
            line += f"   |  {other}"
        lines.append(line)
    for a, lane, loser_name, winner_name in conflicts:
        lines.append(
            f"    ! {_hhmm(a)} lane {lane}: '{loser_name}' and '{winner_name}' "
            f"both claim it -> counted as unavailable"
        )
    lines.append("")
    return lines, len(conflicts)


def render_schedule_section(dates, entries_by_date, today, provisional_after,
                             stale_days=None, closed_days=None):
    """`dates`: sorted dates to render (today or later only -- past days
    are dropped per spec §4 "Drop past days entirely").
    `stale_days`: optional {date: original_date} for cache-substituted days.
    `closed_days`: optional {date: reason} for known facility closures.

    Returns (lines, total_conflicts, empty_days) where empty_days lists
    dates with zero entries during opening hours (spec §6 guard rail) --
    closed days are not "empty" in that sense, so they're excluded.
    """
    stale_days = stale_days or {}
    closed_days = closed_days or {}
    lines = ["SCHEDULE", ""]
    total_conflicts = 0
    empty_days = []
    for d in dates:
        if d < today:
            continue
        day_entries = entries_by_date.get(d, [])
        if not day_entries and d not in closed_days:
            empty_days.append(d)
        day_lines, n_conflicts = render_day(
            d, day_entries, today, provisional_after,
            stale_from=stale_days.get(d), closed_reason=closed_days.get(d),
        )
        lines.extend(day_lines)
        total_conflicts += n_conflicts
    return lines, total_conflicts, empty_days


def format_status(last_updated, last_successful_fetch, fetch_result,
                   covers_first, covers_last, today, source_summary):
    first_tag = " (today)" if covers_first == today else ""
    return [
        f"  Last updated:          {last_updated}",
        f"  Last successful fetch: {last_successful_fetch}",
        f"  Fetch result:          {fetch_result}",
        f"  Covers:                {covers_first.strftime('%A %Y-%m-%d')}{first_tag} "
        f"through {covers_last.strftime('%A %Y-%m-%d')}",
        f"  Source:                {source_summary}",
    ]


def render_document(status_lines, schedule_lines, error_lines):
    parts = [VENUE_HEADER, "", "STATUS"]
    parts.extend(status_lines)
    parts.append("")
    parts.append(HOW_TO_READ)
    parts.append("")
    parts.extend(schedule_lines)
    parts.append("ERRORS")
    if error_lines:
        parts.extend(f"  {e}" for e in error_lines)
    else:
        parts.append("  (none)")
    return "\n".join(parts) + "\n"
