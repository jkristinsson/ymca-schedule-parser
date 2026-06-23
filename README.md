# Ann Arbor YMCA Lap Pool Lane Schedule Watcher

Solves one specific problem: the YMCA's published lap pool schedule is a
color-coded grid (Excel exported to a multi-page PDF), and reading "how many
of the 6 lap lanes are open at a given date/time" from it by eye is genuinely
hard — especially across ~4–5 weeks of dense 15-minute-interval grids.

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
│   ├── parse_schedule.py        core parser: PDF → structured JSON
│   ├── fetch_and_parse.py       daily orchestration: fetch, parse, upload
│   ├── query_lanes.py           CLI helper: look up open lanes for a date/time
│   └── check_swim_conflicts.py  cross-check calendar against low-lane windows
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
