#!/usr/bin/env python3
"""
gxp_lanes.py
============
Parsing/formatting for GXP "studio" (= lane) labels. Split out from the
rest of the GXP pipeline so it's trivially unit-testable on its own
(brief §5.1 / acceptance test 9: all 14 known labels, raise on garbage).

Known labels (brief §2), vocabulary is human-maintained and inconsistent
(singular/plural and spacing both vary):

    Lane 1 · Lane 4 · Lane 5 · Lane 6 · Lane 1-3 · Lane1-4 · Lane1-5
    Lanes 1-6 · Lane 2-5 · Lane 2-6 · Lane 3-6 · Lane 4-6 · Lane 5-6
    Lanes 1 & 6

Non-lap labels ("Deep End", "Family Pool") must never reach this
function -- callers filter on location == "Lap Pool" first. If one gets
here anyway, that's a bug upstream, not a label to shrug off.
"""

import re

_RANGE_RE = re.compile(r'^Lane\s*(\d)\s*-\s*(\d)$')
_SINGLE_RE = re.compile(r'^Lane\s*(\d)$')


def parse_lane_label(label):
    """'Lane 1-3' / 'Lanes 1 & 6' / 'Lane 5' -> set[int] subset of {1..6}.

    Unrecognised label -> raise ValueError. Never return an empty/partial
    set on a label we don't understand -- a skipped label makes lanes
    look free when they are not (brief §5.1).
    """
    normalized = label.replace("Lanes", "Lane").strip()

    if "&" in normalized:
        lanes = {int(d) for d in re.findall(r'\d', normalized)}
    else:
        m = _RANGE_RE.match(normalized)
        if m:
            lo, hi = int(m.group(1)), int(m.group(2))
            lanes = set(range(lo, hi + 1))
        else:
            m = _SINGLE_RE.match(normalized)
            if m:
                lanes = {int(m.group(1))}
            else:
                lanes = set()

    if not lanes or not lanes.issubset(set(range(1, 7))):
        raise ValueError(f"unrecognised lane label: {label!r}")

    return lanes


def rng(lanes):
    """[1,2,3,5] -> '1-3,5'. Empty list -> '-'."""
    lanes = sorted(lanes)
    if not lanes:
        return "-"
    out = []
    start = prev = lanes[0]
    for x in lanes[1:]:
        if x == prev + 1:
            prev = x
            continue
        out.append(f"{start}-{prev}" if prev > start else f"{start}")
        start = prev = x
    out.append(f"{start}-{prev}" if prev > start else f"{start}")
    return ",".join(out)
