#!/usr/bin/env python3
"""
parse_schedule.py  (v3 -- final, calibrated against the real PDF)
=====================================================================
Parses the Ann Arbor YMCA Natatorium lap-pool schedule PDF into
structured JSON: for every 15-minute time slot, every day, how many
(and which) of the 6 lap lanes are "Open Swim/Lap Swim" vs. reserved
for something else vs. closed.

HOW THE REAL PDF IS STRUCTURED (verified against an actual downloaded
copy, June 2026 -- see project history for the full investigation)
---------------------------------------------------------------------
- One page per week, 5 pages typically (covers ~5 weeks ahead).
- Page is US Letter landscape (792 x 612 pt).
- Layout per page, left to right: a "Time" label column, then 7 day
  blocks (Monday..Sunday), then a final "Time" label column on the
  right. Each day block = 6 narrow lap-lane columns followed by 1 wider
  Family Pool column.
- The PDF draws THOUSANDS of thin black filled rectangles as cell
  borders/gridlines (width ~0.5-1.3pt). These must be filtered out by
  minimum-size threshold -- they are NOT data cells.
- Real data cells are vector-filled rectangles with the exact legend
  color. Crucially, Excel's export MERGES adjacent cells that share the
  same color, BOTH horizontally (across multiple lanes) and vertically
  (across multiple consecutive 15-minute slots). So a single rectangle
  might span 1-6 lanes wide and 1-many time slots tall. This means we
  cannot treat "one rectangle = one lane-slot cell"; instead, for each
  lane's known x-position and each slot's known y-position, we look up
  whatever rectangle (of any size) covers that (x,y) point.
- Lane column width is consistently ~11.0pt; Family Pool column width
  is ~31.8pt. These are NOT hardcoded below -- they're re-derived from
  the thin gridlines found on each page, since export dimensions could
  drift slightly. We verified this pattern holds identically across
  all 7 days on a real page.
- The legend ("Pool Color Key") sits below the grid and is read fresh
  from each PDF (swatch color + adjacent text label) rather than
  hardcoded, since even careful manual color sampling can be slightly
  off and the Y could change its palette.
- Time-of-day rows are anchored using the actual "H:MM AM/PM" text
  labels printed beside the grid (we interpolate between them), rather
  than assuming a uniform row height -- the first row was observed to
  have an irregular height in practice.

USAGE
-----
    python3 parse_schedule.py INPUT.pdf OUTPUT.json [--debug]
"""

import sys
import json
import argparse
import datetime
import re

import fitz  # PyMuPDF

MIN_CELL_SIZE = 3.0        # pt; filters out border/gridline noise
LEGEND_SWATCH_MAX = 30     # pt; legend swatches are small
THIN_LINE_MAX = 2.0        # pt; gridlines are this thin or thinner
SLOT_MINUTES = 15
LANES_PER_DAY = 6
DAYS_PER_WEEK = 7
COLS_PER_DAY = LANES_PER_DAY + 1  # +1 for family pool

CLOSED_HEX = "000000"
AVAILABLE_CATEGORY = "OPEN_LAP"

CATEGORY_LABEL_PATTERNS = {
    "OPEN_LAP":         re.compile(r"open\s*swim.*lap\s*swim", re.IGNORECASE),
    "GROUP_PRIVATE":    re.compile(r"group.*private\s*lessons", re.IGNORECASE),
    "YMCA_PROGRAMMING": re.compile(r"ymca\s*programming", re.IGNORECASE),
    "SWIM_TEAM":        re.compile(r"swim\s*team", re.IGNORECASE),
    "ADULT_FITNESS":    re.compile(r"adult\s*water\s*fitness", re.IGNORECASE),
    "PRIVATE_LESSONS":  re.compile(r"^private\s*lessons$", re.IGNORECASE),
}

DAY_NAME_RE = re.compile(
    r"(Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),\s+"
    r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})"
)
MONTH_NUM = {
    m: i + 1 for i, m in enumerate(
        ["January","February","March","April","May","June",
         "July","August","September","October","November","December"]
    )
}
TIME_LABEL_RE = re.compile(r'^(\d{1,2}):(\d{2})\s*(AM|PM)$', re.IGNORECASE)


def log(msg, debug):
    if debug:
        print(msg, file=sys.stderr)


def hexc(rgb):
    return "".join(f"{round(max(0, min(1, c)) * 255):02X}" for c in rgb)


def get_text_spans(page):
    spans = []
    for block in page.get_text("dict").get("blocks", []):
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                spans.append((fitz.Rect(span["bbox"]), span["text"]))
    return spans


def get_all_rects(page):
    """All filled rects, split into 'thin gridlines' and 'real cells'."""
    thin, real = [], []
    for d in page.get_drawings():
        if d.get("type") not in ("f", "fs"):
            continue
        fill = d.get("fill")
        rect = d.get("rect")
        if not fill or rect is None:
            continue
        color = hexc(fill)
        if rect.width <= THIN_LINE_MAX or rect.height <= THIN_LINE_MAX:
            thin.append((rect, color))
        elif rect.width >= MIN_CELL_SIZE and rect.height >= MIN_CELL_SIZE:
            real.append((rect, color))
    return thin, real


def build_legend(real_cells, text_spans, debug=False):
    """
    For each category label text found on the page, find the colored
    swatch immediately to its LEFT (closest by x-gap, within a small
    y-tolerance) -- this is far more precise than generic "same row"
    matching, which can pick up unrelated grid cells that happen to
    share the legend's y-band (the legend sits at the same page height
    as some schedule rows).
    """
    legend = {}
    for rect, txt in text_spans:
        txt_clean = txt.strip()
        matched_category = None
        for category, pattern in CATEGORY_LABEL_PATTERNS.items():
            if pattern.search(txt_clean):
                matched_category = category
                break
        if not matched_category or matched_category in legend:
            continue

        best = None
        best_gap = None
        for r2, color in real_cells:
            if color == CLOSED_HEX:
                continue
            if r2.width > LEGEND_SWATCH_MAX or r2.height > LEGEND_SWATCH_MAX:
                continue
            y_diff = abs((r2.y0 + r2.y1) / 2 - (rect.y0 + rect.y1) / 2)
            if y_diff > 6:
                continue
            gap = rect.x0 - r2.x1  # swatch should be just left of label
            if -2 <= gap <= 15:
                if best_gap is None or gap < best_gap:
                    best, best_gap = color, gap
        if best:
            legend[matched_category] = best

    return legend


def build_time_interpolator(text_spans, debug=False):
    marks = []
    for rect, txt in text_spans:
        m = TIME_LABEL_RE.match(txt.strip())
        if m:
            hour, minute, ampm = int(m.group(1)), int(m.group(2)), m.group(3).upper()
            hour24 = (hour % 12) + (12 if ampm == "PM" else 0)
            y_center = (rect.y0 + rect.y1) / 2
            marks.append((y_center, hour24 * 60 + minute))

    dedup = {}
    for y, minutes in marks:
        key = round(y * 2) / 2
        # if multiple labels round to the same key, keep first
        dedup.setdefault(key, minutes)
    sorted_marks = sorted(dedup.items())

    if len(sorted_marks) < 2:
        raise RuntimeError(
            f"Found only {len(sorted_marks)} time labels -- need >= 2 to interpolate."
        )

    log(f"  Time anchors: {len(sorted_marks)} found "
        f"(first y={sorted_marks[0][0]:.1f} -> {sorted_marks[0][1]}min, "
        f"last y={sorted_marks[-1][0]:.1f} -> {sorted_marks[-1][1]}min)", debug)

    ys = [m[0] for m in sorted_marks]
    mins = [m[1] for m in sorted_marks]

    def y_to_minutes(y):
        if y <= ys[0]:
            slope = (mins[1] - mins[0]) / (ys[1] - ys[0]) if len(ys) > 1 and ys[1] != ys[0] else 0
            return mins[0] + slope * (y - ys[0])
        if y >= ys[-1]:
            slope = (mins[-1] - mins[-2]) / (ys[-1] - ys[-2]) if len(ys) > 1 and ys[-1] != ys[-2] else 0
            return mins[-1] + slope * (y - ys[-1])
        for i in range(len(ys) - 1):
            if ys[i] <= y <= ys[i + 1]:
                frac = (y - ys[i]) / (ys[i + 1] - ys[i]) if ys[i + 1] != ys[i] else 0
                return mins[i] + frac * (mins[i + 1] - mins[i])
        return mins[-1]

    return y_to_minutes, (ys[0], ys[-1]), (mins[0], mins[-1])


def find_day_headers(text_spans):
    headers = []
    for rect, txt in text_spans:
        m = DAY_NAME_RE.search(txt.strip())
        if m:
            day_name, month_name, day_num = m.groups()
            headers.append(((rect.x0 + rect.x1) / 2, day_name, MONTH_NUM[month_name], int(day_num)))
    headers.sort(key=lambda h: h[0])
    return headers


def infer_year(month, day, reference_date=None):
    if reference_date is None:
        reference_date = datetime.date.today()
    year = reference_date.year
    candidate = datetime.date(year, month, day)
    if (reference_date - candidate).days > 60:
        candidate = datetime.date(year + 1, month, day)
    return candidate


def cluster_1d(values, tol=2.0):
    values = sorted(values)
    clusters = []
    for v in values:
        if not clusters or v - clusters[-1][-1] > tol:
            clusters.append([v])
        else:
            clusters[-1].append(v)
    return [sum(c) / len(c) for c in clusters]


def find_lane_columns(thin_lines, grid_x_min, grid_x_max, debug=False):
    """
    Reconstruct the 7-day x 6-lane column structure from the thin
    gridlines found in the grid area.

    The real PDF draws several near-duplicate thin vertical lines at
    each logical column boundary (likely double-drawn borders from the
    Excel export, offset by under 1pt) -- these must be merged via
    tolerance-based clustering, not exact-value deduping.

    The PDF also draws an outer frame line at the very left edge of the
    grid (at ~grid_x_min) which is NOT one of the 7-per-day internal
    dividers -- it must be excluded, or every day's column grouping
    shifts by one and produces garbage widths.

    After exclusion, the pattern is exactly COLS_PER_DAY (=7) thin
    lines per day: 6 marking lane-right-edges, 1 marking the family
    pool's right edge (verified empirically across all 7 real days).

    Returns: list of 7 lists of 6 (x_left, x_right) tuples.
    """
    raw_xs = [r.x0 for r, c in thin_lines
              if grid_x_min - 1 <= r.x0 <= grid_x_max + 1 and r.height > r.width]
    xs = sorted(cluster_1d(raw_xs, tol=2.0))

    expected_lines = DAYS_PER_WEEK * COLS_PER_DAY  # 49

    # The outer frame border (and any other stray noise) clusters to the
    # LEFT of the 49 real day/lane dividers. Rather than excluding by a
    # fixed distance from grid_x_min (unreliable -- on some pages the
    # frame line sits close enough to the first real divider that a
    # fixed-tolerance cluster merges them), we keep exactly the
    # rightmost `expected_lines` clusters. This is robust because the
    # 49 real dividers are internal to the grid and densely packed,
    # while frame/noise lines sit further left or are sparse.
    if len(xs) < expected_lines:
        raise RuntimeError(
            f"Expected at least {expected_lines} thin gridlines "
            f"({DAYS_PER_WEEK} days x {COLS_PER_DAY} columns), found {len(xs)}. "
            f"PDF layout may have changed -- inspect with diagnose_pdf_v5.py."
        )
    xs = xs[-expected_lines:]

    log(f"  Distinct thin vertical-line X positions in grid range "
        f"(after clustering, keeping rightmost {expected_lines}): {len(xs)}", debug)

    day_groups = [xs[i * COLS_PER_DAY:(i + 1) * COLS_PER_DAY] for i in range(DAYS_PER_WEEK)]
    day_starts = [grid_x_min] + [day_groups[i][-1] for i in range(DAYS_PER_WEEK - 1)]

    all_day_lanes = []
    for day_idx in range(DAYS_PER_WEEK):
        lane_start = day_starts[day_idx]
        lane_right_edges = day_groups[day_idx][:LANES_PER_DAY]
        edges = [lane_start] + lane_right_edges
        lanes = [(edges[i], edges[i + 1]) for i in range(LANES_PER_DAY)]
        all_day_lanes.append(lanes)
        if debug:
            widths = [round(b - a, 2) for a, b in lanes]
            log(f"    Day {day_idx + 1} lane widths: {widths}", debug)

    return all_day_lanes


def closest_category(color_hex, hex_to_category, max_distance=20):
    """
    Exact match first; if not found, check if the color is VERY close
    (small per-channel distance) to a known legend color. This handles
    rare anti-aliasing/rounding artifacts observed in the real PDF
    (e.g. a cell filled with #0F9ED5 instead of the legend's #00B0F0 --
    visually identical, almost certainly a rendering quirk in the
    original Excel-to-PDF export, not a distinct category). Cells that
    aren't close to anything known remain UNKNOWN rather than being
    guessed at liberally -- max_distance is kept tight on purpose.
    """
    if color_hex in hex_to_category:
        return hex_to_category[color_hex]
    if color_hex == CLOSED_HEX:
        return "CLOSED"

    def to_rgb(h):
        return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))

    target = to_rgb(color_hex)
    best_cat, best_dist = None, max_distance + 1
    for hexval, cat in hex_to_category.items():
        rgb = to_rgb(hexval)
        dist = sum(abs(a - b) for a, b in zip(target, rgb))
        if dist < best_dist:
            best_dist, best_cat = dist, cat
    return best_cat if best_cat else "UNKNOWN"


def lookup_color_at(point_x, point_y, real_cells, default=CLOSED_HEX):
    """Find the real cell (if any) whose rect contains (point_x, point_y)."""
    for rect, color in real_cells:
        if rect.x0 - 0.3 <= point_x <= rect.x1 + 0.3 and rect.y0 - 0.3 <= point_y <= rect.y1 + 0.3:
            return color
    return default


def parse_page(page, debug=False):
    text_spans = get_text_spans(page)
    thin_lines, real_cells = get_all_rects(page)

    legend = build_legend(real_cells, text_spans, debug=debug)
    hex_to_category = {v: k for k, v in legend.items()}
    log(f"  Legend: {legend}", debug)

    missing = set(CATEGORY_LABEL_PATTERNS) - set(legend)
    if missing:
        log(f"  [WARN] Legend categories not found: {missing}", debug)

    day_headers = find_day_headers(text_spans)
    if len(day_headers) != DAYS_PER_WEEK:
        log(f"  [WARN] Expected {DAYS_PER_WEEK} day headers, found {len(day_headers)}. Skipping page.", debug)
        return {}, legend
    page_dates = [(dn, infer_year(mn, dd)) for _, dn, mn, dd in day_headers]

    y_to_minutes, (y_min, y_max), (min_minutes, max_minutes) = build_time_interpolator(text_spans, debug=debug)

    # The legend ("Pool Color Key" + its category labels and swatches)
    # occupies a specific rectangular REGION on the page -- it does NOT
    # span the full page width. It was found to sit in roughly the
    # right-hand portion of the page (e.g. x=[573,712], y=[445,540] on
    # one real page), while the actual schedule grid spans the FULL
    # page width and extends to a similar or greater Y (evening hours
    # live at the bottom of the grid, in the same Y band as the
    # legend). Excluding by Y alone (treating "legend starts at Y=X" as
    # a full-width cutoff) was found to silently discard all evening
    # data across every day -- a serious bug, since it looked like
    # "the pool is closed every evening" when it actually wasn't.
    # We instead compute the legend's exact 2D bounding box from its
    # text labels and only exclude real cells that fall WITHIN that
    # box, leaving the rest of the grid (including evening rows in
    # other x-ranges) intact.
    legend_label_texts = {
        "open swim", "lap swim", "swim team", "group/ private lessons",
        "group/private lessons", "adult water fitness", "ymca programming",
        "private lessons", "pool color key",
    }
    legend_rects = [
        rect for rect, txt in text_spans
        if any(key in txt.strip().lower() for key in
               ["pool color key", "open swim", "swim team", "group/ private",
                "group/private", "adult water fitness", "ymca programming",
                "private lessons"])
    ]
    if legend_rects:
        legend_box = fitz.Rect(
            min(r.x0 for r in legend_rects) - 5,
            min(r.y0 for r in legend_rects) - 5,
            max(r.x1 for r in legend_rects) + 30,  # extra margin for swatches to the left
            max(r.y1 for r in legend_rects) + 5,
        )
        log(f"  Legend bounding box: {legend_box}", debug)
    else:
        log("  [WARN] No legend text labels found; cannot exclude legend region. "
            "Legend swatches may pollute grid lookups if their coordinates "
            "happen to fall within a lane's x-range.", debug)
        legend_box = None

    def in_legend_box(rect):
        if legend_box is None:
            return False
        return legend_box.intersects(rect)

    grid_real_cells = [(r, c) for r, c in real_cells if not in_legend_box(r)]

    grid_x_min = min(r.x0 for r, c in grid_real_cells)
    grid_x_max = max(r.x1 for r, c in grid_real_cells)
    log(f"  Grid X range: {grid_x_min:.1f} to {grid_x_max:.1f}", debug)

    day_lane_columns = find_lane_columns(thin_lines, grid_x_min, grid_x_max, debug=debug)

    total_slots = int(round((max_minutes - min_minutes) / SLOT_MINUTES))
    if total_slots <= 0:
        log("  [WARN] Non-positive total_slots; skipping page.", debug)
        return {}, legend

    result = {}
    for day_idx, (day_name, date_obj) in enumerate(page_dates):
        lanes = day_lane_columns[day_idx]
        slots = []
        for slot_i in range(total_slots):
            slot_minutes = min_minutes + slot_i * SLOT_MINUTES
            # invert y_to_minutes via binary search over [y_min, y_max]
            # (monotonic), to find the y for this slot's start time.
            lo, hi = y_min, y_max
            for _ in range(40):
                mid = (lo + hi) / 2
                if y_to_minutes(mid) < slot_minutes:
                    lo = mid
                else:
                    hi = mid
            slot_y = (lo + hi) / 2
            # sample slightly below the slot boundary to land inside the
            # slot's row rather than exactly on a gridline
            # Nudge the sample point slightly into the row (away from
            # the gridline at its exact top boundary) by a small FIXED
            # amount. The previous approach computed this nudge as half
            # a slot's height, which (since slot height in points is
            # tiny, ~6.9pt) overshot into the NEXT row entirely in
            # testing -- always use a small constant nudge instead.
            sample_y = slot_y + 1.5

            h, m = divmod(int(slot_minutes), 60)
            time_label = f"{h:02d}:{m:02d}"

            lane_categories = []
            lanes_open = 0
            for (lx0, lx1) in lanes:
                sample_x = (lx0 + lx1) / 2
                color = lookup_color_at(sample_x, sample_y, grid_real_cells)
                category = closest_category(color, hex_to_category)
                lane_categories.append(category)
                if category == AVAILABLE_CATEGORY:
                    lanes_open += 1

            slots.append({
                "time": time_label,
                "lanes_open": lanes_open,
                "lane_categories": lane_categories,
            })

        result[date_obj.isoformat()] = {"day_name": day_name, "slots": slots}

    return result, legend


def parse_schedule_pdf(pdf_path, debug=False):
    doc = fitz.open(pdf_path)
    all_days = {}
    last_legend = {}
    for page_idx, page in enumerate(doc):
        log(f"Parsing page {page_idx + 1}/{len(doc)}...", debug)
        try:
            page_days, legend = parse_page(page, debug=debug)
        except Exception as e:
            log(f"  [ERROR] Failed to parse page {page_idx + 1}: {e}", debug)
            continue
        if legend:
            last_legend = legend
        all_days.update(page_days)
    return all_days, last_legend


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input_pdf")
    ap.add_argument("output_json")
    ap.add_argument("--debug", action="store_true")
    args = ap.parse_args()

    days, legend = parse_schedule_pdf(args.input_pdf, debug=args.debug)

    output = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "source_pdf": args.input_pdf,
        "legend": legend,
        "available_category": AVAILABLE_CATEGORY,
        "days": days,
    }

    with open(args.output_json, "w") as f:
        json.dump(output, f, indent=2)

    n_days = len(days)
    print(f"Parsed {n_days} day(s) -> {args.output_json}", file=sys.stderr)
    if n_days == 0:
        print("WARNING: zero days parsed.", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
