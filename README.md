# Ann Arbor YMCA Lap Pool Lane Schedule Watcher

Solves one specific problem: the YMCA's published lap pool schedule is
a color-coded grid (Excel exported to a multi-page PDF), and reading
"how many of the 6 lap lanes are open at a given date/time" from it by
eye is genuinely hard — especially across ~4-5 weeks of dense
15-minute-interval grids.

This downloads that PDF daily, reads the *exact* vector fill color of
every grid cell (deterministic, no OCR/vision needed), and outputs a
clean JSON file: for every 15-minute slot, every day, how many lanes
are colored "Open Swim/Lap Swim" (`#4FADEA`) vs. reserved for something
else (Swim Team, Adult Water Fitness, Group/Private Lessons, YMCA
Programming, Private Lessons) or closed (black).

## Files

```
ymca_skill/
├── README.md               <- you are here
├── SETUP.md                <- step-by-step Pi deployment guide
├── requirements.txt
├── scripts/
│   ├── parse_schedule.py        core parser: PDF -> structured JSON
│   ├── fetch_and_parse.py       daily orchestration: find URL, download,
│   │                            parse, upload to Drive (run via cron)
│   ├── query_lanes.py           CLI/importable helper: look up lanes
│   │                            open for a date/time or time window
│   └── check_swim_conflicts.py  optional: cross-check your calendar
│                                (or default windows) against the
│                                parsed data and flag low-lane-count
│                                conflicts
└── output/                 <- fetch_and_parse.py writes here
    ├── latest_schedule.pdf
    └── lane_schedule.json
```

## Quick start

See `SETUP.md` for full instructions. Short version:

```bash
pip install -r requirements.txt
cd scripts
python3 fetch_and_parse.py          # fetch + parse today's PDF
python3 query_lanes.py ../output/lane_schedule.json 2026-06-24 18:30
```

## Design notes / why it works this way

- **No OCR, no vision model, no Claude API tokens.** The PDF is an
  Excel export, so every colored cell is a vector-filled rectangle
  with an *exact* RGB value in the PDF's content stream. PyMuPDF's
  `page.get_drawings()` recovers that exactly — comparing hex strings
  is 100% reliable here, unlike trying to classify colors from a
  rasterized image.
- **Geometry is inferred, not hardcoded.** Rather than hardcoding pixel
  coordinates for "lane 3 of Wednesday," the parser clusters the
  observed rectangle positions into rows (15-minute time slots) and
  columns (lap lanes × 7 days + family pool columns), then identifies
  which columns are lap lanes vs. family pool by comparing cell widths
  (family pool columns are wider). This is more resilient to the
  export's exact pixel dimensions shifting slightly week to week than
  hardcoded coordinates would be.
- **Fails loudly, not silently.** If the number of detected lap-lane
  columns doesn't match the expected `7 days × 6 lanes = 42`, the
  script logs an `[ERROR]` and skips that page rather than guessing —
  better to get no data for a week than wrong data.
- **Needs real-world calibration.** This was built and tested against
  a synthetic PDF that mimics the real file's structure (confirmed:
  exact hex color round-tripping, row/column clustering, date-header
  extraction, lap-lane-vs-family-pool disambiguation all work
  correctly on the synthetic file). It has NOT yet been run against an
  actual downloaded copy of the live YMCA PDF, because the sandboxed
  environment where this was built has no network path to
  `annarborymca.org`. **Run the first real execution in debug mode and
  spot-check a few values against the real PDF** (see SETUP.md step 3)
  before trusting it for trip planning.
