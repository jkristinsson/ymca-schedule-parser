# Planned Improvements

## High priority

### Google Sheets output
**Problem:** Claude on iOS can access Google Drive but cannot read `.json`
files — it sees the file but cannot parse its contents.  
**Solution:** Add a second upload step in `fetch_and_parse.py` that writes the
parsed lane data into a Google Sheet (one row per 15-minute slot). Claude iOS
can read Sheets natively via the Drive connector.  
**Notes:**
- Requires enabling the Google Sheets API in the same GCP project and granting
  the service account Editor access to the target Sheet.
- The Sheet can live in the same Drive folder as `lane_schedule.json`.
- A good schema: columns = Date, Time, Open Lanes, [Category breakdown…]

### Local Mac development workflow
**Problem:** Iterating on parser changes currently requires deploying to the Pi
to test, which is slow.  
**Solution:** Install the Python venv locally on the Mac and run
`parse_schedule.py` directly against a PDF in `examples/`. Once changes are
validated locally, deploy with `/pi-deploy`.  
**Setup steps (one-time):**
```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```
Then test against a real PDF:
```bash
python3 scripts/parse_schedule.py examples/Natatorium-Schedule*.pdf
```

## Medium priority

### Conflict checker + Prowl notifications
Wire up `check_swim_conflicts.py` to run after the daily cron parse and push a
Prowl notification on days where planned swim windows have fewer than N open
lanes. Prowl is already in use for the ESP32/garage project — same API pattern.

### Calendar feed integration
Feed an Apple Calendar `.ics` URL into `check_swim_conflicts.py` so it checks
actual scheduled swim sessions rather than hardcoded time windows.  
Apple Calendar → right-click calendar → Share Calendar → Public Calendar
gives a `webcal://` URL; replace `webcal://` with `https://` for the script.

### Parser calibration verification script
A small script that, given a PDF and a handful of manually-verified
(date, time, expected-lane-count) tuples, confirms the parser output matches.
Useful for quickly catching regressions when the YMCA changes their PDF format.

## Low priority / ideas

- **Web UI:** A simple local HTML page (or Shortcuts widget) that reads
  `lane_schedule.json` and shows a color-coded week view — easier than querying
  via CLI for day-to-day use.
- **Trend tracking:** Append historical JSON snapshots so lane availability
  patterns can be analyzed over time (e.g. "Tuesday evenings are consistently
  crowded during school year").
- **Multi-pool support:** The YMCA has a family pool alongside the lap pool;
  the parser already captures family pool cells but `query_lanes.py` filters
  them out — could expose them as an option.
