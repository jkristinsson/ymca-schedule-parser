# Planned Improvements

## GXP retirement checklist (do this once the GXP Doc pipeline is proven)

The legacy PDF pipeline (`parse_schedule.py`, `fetch_and_parse.py`,
`update_sheet.py`) is left running unmaintained in parallel with the new
GXP pipeline (`gxp_*.py`) until the Doc has been correct for a few days.
Per `incoming/lane-schedule-implementation-spec.md` §8:

1. ~~**Archive the last old-format PDF before it disappears.**~~ **Done.**
   `Natatorium-Schedule-8.17.pdf` is saved at `incoming/Natatorium-Schedule-8.17.pdf`
   (local only, not committed — see `incoming/` policy).
2. **Run both pipelines in parallel for ~3 days** once GXP is deployed to
   `mead`, and spot-check the Doc against the PDF/Sheet daily. GXP has
   been live since 2026-08-06 and this window has already paid off once:
   it's how the Aug 30–Sep 6 facility-closure rendering bug (GXP silently
   returning zero bookings for a real closure, not a fetch failure — fixed
   2026-08-17, see the `gxp_facility_closure_aug2026` memory) was caught
   before cutover instead of after.
3. **Before stopping the old PDF cron, let the GXP pipeline run through
   the Aug 30–Sep 6 closure and the Sep 7 reopening.** That's a real
   edge case (a multi-day full closure, then a resumption of normal
   GXP data) worth seeing the new pipeline handle cleanly with the old
   one still available as a fallback, before removing the fallback.
4. **Stop the old PDF cron** (`fetch_and_parse.py`'s 4am job) once the
   Doc has been correct through that closure/reopening cycle.
5. **Before deleting `lane_schedule.json` or the Sheet**, confirm nothing
   else reads them — check the DAKboard Pi in particular (mentioned in
   the migration spec as a possible consumer; not yet confirmed either
   way).
6. Keep `parse_schedule.py`/`pdf_source.py` logic in the repo
   unmaintained afterward, purely as documentation of the color-legend →
   category mapping. Don't repair its known defects (stale trailing page,
   opening-block row misalignment — see git history / prior memory notes
   for details).

## High priority

### Google Sheets output
**Problem:** Claude on iOS can access Google Drive but cannot read `.json`
files — it sees the file but cannot parse its contents.  
**Solution:** Add a second upload step in `fetch_and_parse.py` that writes the
parsed lane data into a Google Sheet. Claude iOS can read Sheets natively via
the Drive connector.

**Sheet layout (matrix/pivot style):**
- The Sheet lives in the same Drive folder as `lane_schedule.json`.
- **Row 1** (header): column A=Date, then one column per 15-minute timeslot
  containing the slot's **start time** (e.g. 6:00, 6:15, …).
- **Row 2** (sub-header): A blank, then the **end time** of each slot
  (e.g. 6:15, 6:30, …). By design, B2=C1, C2=D1, etc. — adjacent cells share
  the same value, making it easy to read "column B = 6:00–6:15" at a glance.
- **Data rows** (row 3 onward): one row per date, ordered chronologically.
  Each timeslot cell contains the number of open swim lanes for that slot.
  `0` means either pool closed or no lanes available — no distinction is made.
- **Date column (A):** written as ISO `2026-06-23` so scripts can treat it as
  a native date; the column format is set to display as "Tuesday, June 23, 2026"
  for human readability.
- **Week separators:** a thicker/bolder bottom border is applied after each
  Sunday row, visually grouping Mon–Sun weeks.
- **Upsert behaviour:** running the script on a date that already has a row
  updates it in place rather than appending a duplicate.

**Implementation notes:**
- Requires enabling the Google Sheets API in the same GCP project and granting
  the service account Editor access to the target Sheet.
- The service account already has Drive access; Sheets API is a separate enable.
- Sheet ID can be stored in `config.json` alongside the Drive folder ID.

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
