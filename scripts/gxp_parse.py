#!/usr/bin/env python3
"""
gxp_parse.py
============
Parses one GXP print_calendar.php PDF (a 7-day window) into a list of
ClassEntry objects. Adapted from incoming/gxp_render_prototype.py, which
was validated at 90/90 entries against a real week (brief §4.3).

Preserves the three load-bearing fixes the migration brief calls out
(each one silently corrupts data if skipped):

  1. Column assignment by LEFT-EDGE BAND, not nearest centroid (§3.1) --
     `col_of()`. Columns are left-aligned ~78.6pt apart but text runs
     wide; nearest-centroid misassigns wide words to the neighbouring
     day.
  2. The top band (`top < 30`) is a header ONLY on page 1 (§3.2). On
     pages 2-3 it's ordinary entry text -- filtering it there truncates
     class names.
  3. Line clustering uses ~5pt tolerance on `top`, not exact/rounded
     values (§3.3) -- rounding splits single visual lines and bleeds
     wrapped class names into neighbouring entries.

Dates are cross-checked, not just parsed: GXP's header hardcodes weekday
LABELS wrong (brief §1.3, "Mon 7/29" for a Wednesday) but the M/D digits
themselves are correct. We derive each column's date from the requested
window's start_date (which we control) and assert it matches the parsed
M/D -- a mismatch means the server returned an unexpected window, which
should fail loudly rather than silently mislabel a week.
"""

import collections
import dataclasses
import datetime
import re

import pdfplumber

from gxp_config import CLASS_TO_CATEGORY
from gxp_lanes import parse_lane_label

COLX = [35.4, 114.1, 192.6, 271.2, 349.7, 428.3, 506.8]
LINE_CLUSTER_TOLERANCE = 5.0  # pt, brief §4.2 / spec §3.3
HEADER_TOP_MAX = 30  # pt, page-1 only, spec §3.2

TIME_RE = re.compile(r'^(\d{1,2}:\d{2}[ap]m)-(\d{1,2}:\d{2}[ap]m)$')
DATEHDR_RE = re.compile(r'(\d{1,2})/(\d{1,2})')


class GXPParseError(RuntimeError):
    pass


@dataclasses.dataclass
class ClassEntry:
    date: datetime.date
    start_min: int          # minutes since midnight, half-open start
    end_min: int             # minutes since midnight, half-open end
    class_name: str
    location: str            # "Lap Pool" (only value expected; l=7635 filters server-side)
    studio_label: str        # raw label, e.g. "Lanes 1 & 6"
    lanes: frozenset
    instructor: str
    category: str             # resolved via CLASS_TO_CATEGORY; "UNKNOWN" if unmapped


def _col_of(x0):
    c = 0
    for i, left in enumerate(COLX):
        if x0 >= left - 2.0:
            c = i
    return c


def _t2m(s):
    """'9:00am' / '12:15pm' -> minutes since midnight."""
    h, r = s.split(':')
    h = int(h) % 12
    if r[2:] == 'pm':
        h += 12
    return h * 60 + int(r[:2])


def _cluster_lines(words):
    """Sort words by (top, x0) and join into lines using a 5pt tolerance
    on `top` -- NOT exact/rounded, see module docstring point 3."""
    words = sorted(words, key=lambda w: (w['top'], w['x0']))
    lines, cur, last_top = [], [], None
    for w in words:
        if last_top is not None and abs(w['top'] - last_top) > LINE_CLUSTER_TOLERANCE:
            lines.append(' '.join(x['text'] for x in cur))
            cur = []
        cur.append(w)
        last_top = w['top']
    if cur:
        lines.append(' '.join(x['text'] for x in cur))
    return lines


def _infer_date(month, day, start_date):
    """month/day (no year) -> date, resolving the Dec<->Jan rollover
    relative to the window's known start_date."""
    candidate = datetime.date(start_date.year, month, day)
    delta = (candidate - start_date).days
    if delta < -30:
        candidate = datetime.date(start_date.year + 1, month, day)
    elif delta > 300:
        candidate = datetime.date(start_date.year - 1, month, day)
    return candidate


def parse_pdf(path, start_date):
    """Parse one GXP print_calendar PDF -> list[ClassEntry], Lap Pool only.

    `start_date` is the date the caller requested via `w_param()` -- used
    both to resolve the header's year-less M/D dates and as a sanity
    check against the (known-buggy) weekday labels.
    """
    per_col_lines = collections.defaultdict(list)
    header_words = collections.defaultdict(list)

    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) == 0:
            raise GXPParseError(f"{path}: PDF has zero pages")
        for page_idx, page in enumerate(pdf.pages):
            # Cluster PER PAGE, not across the whole document: `top` is
            # page-relative, so flattening words from multiple pages
            # before clustering can merge an unrelated line near the
            # bottom of one page with one near the top of the next
            # (both may have similar `top` values by coincidence).
            page_words = collections.defaultdict(list)
            for w in page.extract_words():
                col = _col_of(w['x0'])
                if page_idx == 0 and w['top'] < HEADER_TOP_MAX:
                    header_words[col].append(w)
                else:
                    page_words[col].append(w)
            for col, words in page_words.items():
                per_col_lines[col].extend(_cluster_lines(words))

    if not header_words:
        raise GXPParseError(f"{path}: no header row found on page 1")

    # Resolve each column's date, cross-checked against start_date + rank.
    present_cols = sorted(header_words)
    dates = {}
    for rank, col in enumerate(present_cols):
        text = ' '.join(w['text'] for w in sorted(header_words[col], key=lambda w: w['x0']))
        m = DATEHDR_RE.search(text)
        if not m:
            raise GXPParseError(f"{path}: no M/D date found in header column {col} ({text!r})")
        month, day = int(m.group(1)), int(m.group(2))
        parsed_date = _infer_date(month, day, start_date)
        expected_date = start_date + datetime.timedelta(days=rank)
        if parsed_date != expected_date:
            raise GXPParseError(
                f"{path}: header column {col} parsed as {parsed_date} but window "
                f"w={start_date} expects {expected_date} at rank {rank} -- "
                f"server may have returned an unexpected window"
            )
        dates[col] = parsed_date

    entries = []
    for col in sorted(per_col_lines):
        if col not in dates:
            continue  # stray column with no header match; ignore rather than guess
        date = dates[col]
        lines = per_col_lines[col]

        i, name_buf = 0, []
        while i < len(lines):
            m = TIME_RE.match(lines[i])
            if m and i + 4 < len(lines):
                location = lines[i + 4]
                if location == "Lap Pool":
                    class_name = ' '.join(name_buf).strip()
                    studio_label = lines[i + 2]
                    start_min, end_min = _t2m(m.group(1)), _t2m(m.group(2))
                    try:
                        lanes = frozenset(parse_lane_label(studio_label))
                    except ValueError:
                        raise GXPParseError(
                            f"{path}: {date} {class_name!r} {m.group(0)}: "
                            f"unrecognised lane label {studio_label!r}"
                        )
                    entries.append(ClassEntry(
                        date=date,
                        start_min=start_min,
                        end_min=end_min,
                        class_name=class_name,
                        location=location,
                        studio_label=studio_label,
                        lanes=lanes,
                        instructor=lines[i + 1],
                        category=CLASS_TO_CATEGORY.get(class_name, "UNKNOWN"),
                    ))
                name_buf = []
                i += 5
            else:
                name_buf.append(lines[i])
                i += 1

    return entries
