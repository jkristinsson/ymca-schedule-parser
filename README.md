# Ann Arbor YMCA Lap Pool Lane Schedule Watcher

Solves one specific problem: reading "how many of the 6 lap lanes are open
at a given date/time" from the YMCA's published schedule by eye is genuinely
hard, especially days ahead.

**Two pipelines currently run in parallel**, during the YMCA's migration off
its old PDF export to a GroupExPro (GXP) booking system:

- **Legacy (PDF → JSON/Sheet):** downloads the YMCA's color-coded Excel-export
  PDF daily, reads the exact vector fill color of every grid cell, and writes
  `lane_schedule.json` + a Google Sheet. This is the original pipeline,
  described in the rest of this section. The source PDF is being retired by
  the YMCA (last publish ~2026-08-17) — see FUTURE.md's retirement checklist.
- **GXP (GXP → Google Doc):** fetches directly from GXP's `print_calendar.php`
  endpoint (an interval-based schedule, not a grid) and writes a plain-text
  lane-availability document to Google Drive. This is the pipeline that
  survives the migration. See **`incoming/lane-schedule-implementation-spec.md`**
  for the design and **SETUP.md §9** for setup; scripts are the `gxp_*.py`
  files in `scripts/`.

The rest of this README covers the legacy PDF pipeline.

This downloads that PDF daily, reads the *exact* vector fill color of every
grid cell (deterministic, no OCR/vision needed), and outputs a clean JSON
file: for every 15-minute slot, every day, how many lanes are colored
"Open Swim/Lap Swim" vs. reserved for something else or closed.

## Project layout

```
ymca-schedule-parser/
├── README.md
├── SETUP.md                 step-by-step Pi + Google Drive deployment guide
├── FUTURE.md                planned improvements and known gaps
├── requirements.txt
├── .env.example             template for GDRIVE_* env vars
├── pi-config.example.sh     template for Pi SSH config
├── scripts/
│   ├── parse_schedule.py        legacy: PDF → structured JSON
│   ├── fetch_and_parse.py       legacy daily orchestration: fetch, parse, upload
│   ├── query_lanes.py           CLI helper: look up open lanes for a date/time
│   ├── check_swim_conflicts.py  cross-check calendar against low-lane windows
│   ├── gxp_config.py            GXP: shared IDs, category map, hours, w_param()
│   ├── gxp_lanes.py             GXP: lane-label parsing
│   ├── gxp_client.py            GXP: fetch + etiquette + raw-PDF caching
│   ├── gxp_parse.py             GXP: PDF → ClassEntry list
│   ├── gxp_render.py            GXP: intervals → document body
│   └── gxp_publish.py           GXP orchestration: fetch, render, upload to Doc
├── tests/
│   ├── test_gxp_golden.py       golden-fixture regression test for the GXP parser
│   └── fetch_golden_fixture.py  fetches the frozen fixture PDF (gitignored)
├── incoming/                 research hand-off docs for the GXP migration
├── examples/                gitignored PDFs for local testing (see below)
│   └── .gitkeep
└── output/                  gitignored; cron and local runs write here
    └── .gitkeep
```

## Quick start (local development on Mac)

```bash
# 1. Create and activate a virtualenv
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# 2. Get a test PDF
#    Download the current schedule from https://www.annarborymca.org/aquatics/
#    (click "View Pool Schedule") and save it to examples/

# 3. Parse it locally
python3 scripts/parse_schedule.py examples/Natatorium-Schedule*.pdf

# 4. Query the result
python3 scripts/query_lanes.py output/lane_schedule.json 2026-06-28 18:30
```

For Drive upload and cron deployment on the Raspberry Pi, see **SETUP.md**.

## Example / calibration PDFs

Real YMCA schedule PDFs are copyright the Ann Arbor YMCA and are not
committed to this repository. To get one for local testing:

1. Go to <https://www.annarborymca.org/aquatics/>
2. Click the **"View Pool Schedule"** link
3. Save the PDF to `examples/` — it will be gitignored automatically

The `examples/` directory exists in the repo (via `.gitkeep`) so the path is
always ready; only the PDF contents are excluded.

## How it works

- **No OCR, no vision model.** The PDF is an Excel export, so every colored
  cell is a vector-filled rectangle with an exact RGB value. PyMuPDF's
  `page.get_drawings()` recovers that exactly — comparing hex strings is 100%
  reliable, unlike classifying colors from a rasterized image.
- **Geometry is inferred, not hardcoded.** The parser clusters observed
  rectangle positions into rows (15-minute slots) and columns (lanes × 7
  days), then identifies lap lanes vs. family pool by cell width. This is
  resilient to the PDF's exact pixel dimensions shifting week to week.
- **Fails loudly, not silently.** If the detected lap-lane column count
  doesn't match the expected 42 (7 days × 6 lanes), the script logs an
  `[ERROR]` and skips that page rather than guessing.

## Production deployment

Runs on a Raspberry Pi (`mead.local`) via cron at 4am daily. Parses the
current schedule PDF and uploads `lane_schedule.json` to a shared Google
Drive folder for use in Claude chats.

See **SETUP.md** for full setup instructions and **FUTURE.md** for planned
improvements.
