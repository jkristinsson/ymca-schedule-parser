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
4. ~~**Stop the old PDF cron**~~ **Done 2026-11-29.** The 4am
   `fetch_and_parse.py` job was removed from `mead`'s crontab. It had been
   failing nightly since 2026-08-01 ("No PDF link found on schedule
   page"). The previous crontab is backed up at
   `~/crontab.backup.20261129` on `mead`. Only `gxp_publish.py` runs now.
5. **DAKboard consumer: resolved.** The old DAKboard Pi has been retired
   and replaced by `sake.local`, which runs no YMCA jobs (checked
   2026-11-29). `mead` is the only device in the pipeline.
   `lane_schedule.json` and the Sheet are no longer updated; they can be
   deleted whenever convenient.
6. Keep `parse_schedule.py`/`pdf_source.py` logic in the repo
   unmaintained afterward, purely as documentation of the color-legend →
   category mapping. Don't repair its known defects (stale trailing page,
   opening-block row misalignment — see git history / prior memory notes
   for details).

## Cutover leftovers (optional)

- **Delete the legacy Drive outputs.** Nothing writes or reads the old
  Sheet (`GSHEET_ID` `1HgSRLKE…`) or `lane_schedule.json` any more; they
  can be removed whenever convenient.
- **Prune dead legacy scripts.** `fetch_and_parse.py` and
  `update_sheet.py` no longer run anywhere. Keep `parse_schedule.py` as
  documentation (see checklist step 6).

## Medium priority

### Conflict checker + Prowl notifications (port to GXP data)
`check_swim_conflicts.py` and `query_lanes.py` still read the legacy
`lane_schedule.json`, which is no longer updated, so both need porting
before this is useful.
- **Data source:** use the GXP pipeline's own per-date data rather than
  scraping the rendered Doc text: `cache/gxp_last_good_days.json` on
  `mead`, with `gxp_render.day_intervals()` turning a day's entries into
  free-lane intervals. Run it as a final step of `gxp_publish.py` (or a
  separate cron right after it), so it sees fresh data.
- **Respect the pipeline's data-quality states.** Don't alert on (or
  silently trust) days that are `[CLOSED]`, `[STALE]` or provisional;
  closed days should suppress alerts, and stale ones should be flagged
  as such.
- **Notify:** push a Prowl notification for days where planned swim
  windows have fewer than N open lanes. Prowl is already in use for the
  ESP32/garage project, so it's the same API pattern.

### Calendar feed integration
Builds on the conflict checker. Feed an Apple Calendar `.ics` URL into it
so it checks actual scheduled swim sessions rather than hardcoded time
windows. In Apple Calendar, right-click the calendar → Share Calendar →
Public Calendar to get a `webcal://` URL, then replace `webcal://` with
`https://` for the script.

## Low priority / ideas

These were originally written against `lane_schedule.json`; any of them
would now be built on the GXP cache instead.

- **Web UI / widget:** a color-coded week view of open lanes (the Doc
  covers day-to-day reading, so only worth it if a glanceable view is
  wanted).
- **Trend tracking:** keep historical snapshots of per-day free-lane
  intervals so patterns can be analyzed over time (e.g. "Tuesday evenings
  are consistently crowded during the school year").
- **Family pool:** expose family-pool availability as an option, if GXP
  publishes those bookings.

## Done / obsolete (removed from the backlog 2026-11-29)

- *Google Sheets output*: built, then retired with the PDF pipeline.
- *Local Mac development workflow*: the local venv is set up.
- *Parser calibration verification script*: superseded for GXP by
  `tests/test_gxp_golden.py` (local only).
