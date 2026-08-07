# Setup Guide: YMCA Lap Pool Schedule Watcher

This deploys on your always-on Raspberry Pi. It downloads the Ann Arbor
YMCA's lap pool schedule PDF daily, parses the color-coded lane grid
into structured JSON, and (optionally) uploads that JSON to Google
Drive so it's reachable from claude.ai chats.

## IMPORTANT: This needs calibration against a real PDF first

The parser (`scripts/parse_schedule.py`) was built and validated against
a **synthetic** PDF that mimics the real file's structure (same column
layout, same legend colors, vector-filled rectangles) — not against an
actual downloaded copy of the live schedule. This is because the
environment where this skill was built could not reach
`annarborymca.org` over the network.

**Before relying on this for trip planning, run step 4 below
(`--debug` test run) and manually compare a few output values against
what you see when you open the actual PDF in a viewer.** If the
geometry assumptions are slightly off, the script is designed to fail
loudly (raise an error / print a `[WARN]` or `[ERROR]`) rather than
silently produce wrong lane counts — but a manual sanity check the
first time is still worth doing.

## 1. Get the files onto the Pi

```bash
# from your Mac, copy the ymca_skill folder to the Pi, e.g.:
scp -r ymca_skill pi@<pi-hostname>.local:~/ymca_schedule
ssh pi@<pi-hostname>.local
cd ~/ymca_schedule
```

## 2. Install dependencies

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## 3. First test run (debug mode, no Drive upload yet)

```bash
cd scripts
python3 fetch_and_parse.py
```

This will:
- Find the current PDF link on https://www.annarborymca.org/aquatics/
- Download it to `../output/latest_schedule.pdf`
- Parse it and write `../output/lane_schedule.json`
- Print diagnostic info to stderr (column/row counts found, etc.)

**Check the diagnostics carefully.** You're looking for:
- "Lap-lane columns identified: 42 (expected 42)" — if the found
  number doesn't match expected (7 days × 6 lanes = 42), the script
  already aborts that page's parsing and logs an `[ERROR]` — this
  means the real PDF's layout differs from what was assumed (e.g. the
  Family Pool column isn't reliably wider than lap-lane columns in the
  real file, or there are extra decorative cells). If you hit this,
  send me (Claude) the debug output and I'll adjust the column-width
  heuristic in `extract_colored_cells`/`parse_page`.
- The number of days parsed should match the number of weeks × 7 in
  the live PDF (e.g. if it currently spans 5 weeks, expect 35 days).

Then sanity check a couple of real values:

```bash
python3 query_lanes.py ../output/lane_schedule.json 2026-06-24 18:30
```

Open the actual PDF (e.g. on your phone or laptop) to the same date/time
and visually confirm the lane count and categories match what you
configured. If they match — you're calibrated and done. If not, let's
debug together with the `--debug` output.

## 4. Set up Google Drive upload (optional but recommended)

**Note on credentials:** this is intentionally a *different* credential
from the Google Drive connector you authorize inside claude.ai chats.
That connector is tied to your personal login and is how *I* (Claude,
in a chat) read files from your Drive. The Pi, running unattended via
cron, needs its own separate, non-interactive credential — a service
account — to *write* files. They're two different identities accessing
the same Drive folder: your personal account (read/write, used by
Claude in chat) and the service account (write, used by the Pi). Both
need to be given access to the folder; sharing the folder with the
service account in step 7 below is what grants it.

This uses a Google Cloud **service account** — no interactive login
needed, which is what makes it work from a cron job with nobody at the
keyboard.

1. Go to https://console.cloud.google.com/ and create (or pick) a
   project.
2. Enable the **Google Drive API** for that project (APIs & Services →
   Library → search "Google Drive API" → Enable).
3. Create a service account: APIs & Services → Credentials → Create
   Credentials → Service account. Give it any name (e.g.
   `ymca-schedule-bot`).
4. Create a JSON key for that service account (on the service account's
   page → Keys → Add Key → Create new key → JSON). Download it.
5. Copy that key file to the Pi, e.g. `~/ymca_schedule/service_account.json`.
   **Keep this file private — it's a credential.** `chmod 600` it.
6. The target folder already exists: **Claude / YMCA Lane Schedule**
   in your Drive, created during setup with Claude in a claude.ai chat.
   Its folder ID is:

   ```
   10SiahnbDP0kvF2moDFmuA8QhUB-_c55F
   ```

   (View it directly: https://drive.google.com/drive/folders/10SiahnbDP0kvF2moDFmuA8QhUB-_c55F)

7. Share that folder with the service account's email address (it
   looks like `ymca-schedule-bot@your-project.iam.gserviceaccount.com`
   — find it in the JSON key file's `client_email` field, or on the
   service account's Cloud Console page). In Drive: right-click the
   folder → Share → paste that email → give it **Editor** access so
   it can create/update files. This step matters — a service account
   has no access to your Drive at all until you explicitly share
   something with it.
8. You already have the folder ID from step 6 above — use it as
   `GDRIVE_FOLDER_ID` below. (In general, a folder's ID is the part of
   its Drive URL after `/folders/`.)

Then set environment variables (e.g. in a `.env` file you source before
running, or directly in the cron entry):

```bash
export GDRIVE_SERVICE_ACCOUNT=/home/pi/ymca_schedule/service_account.json
export GDRIVE_FOLDER_ID=10SiahnbDP0kvF2moDFmuA8QhUB-_c55F
```

Run `fetch_and_parse.py` again — it should now log "Created new Drive
file" or "Updated existing Drive file".

## 5. Set up Google Sheets (optional but recommended for Claude iOS)

Claude's iOS app can read Google Sheets natively via the Drive connector,
but cannot open raw `.json` files. Adding a Sheet gives you a human- and
Claude-readable view of lane availability without any manual conversion.

This uses the same service account you set up in §4 — no new credentials
needed. You just need to enable one more API and create the Sheet.

1. Enable the **Google Sheets API** in GCP Console (same project as Drive):
   APIs & Services → Library → search "Google Sheets API" → Enable.

2. In Google Drive, create a new Google Sheet (right-click → New → Google
   Sheets). Name it something like "YMCA Lane Schedule".

3. Share it with the service account's email address (the `client_email`
   field in `service_account.json`) as **Editor**.

4. Copy the document ID from the Sheet's URL:
   `https://docs.google.com/spreadsheets/d/<ID>/edit` — the `<ID>` part.

5. Add to your environment (alongside the Drive vars):

   ```bash
   export GSHEET_ID=<your-sheet-id>
   ```

Run `fetch_and_parse.py` again — it should log "Updated Google Sheet".
The Sheet will have dates as rows and 15-minute timeslots (05:00–21:00)
as columns, with the number of open lap-swim lanes in each cell (0 when
the pool is closed or that time isn't in the schedule).

## 6. Set up the daily cron job

```bash
crontab -e
```

Add (adjust paths/times to taste — running early morning, e.g. 4am,
ensures fresh data is ready before you'd plan the day):

```cron
0 4 * * * cd /home/pi/ymca_schedule/scripts && /home/pi/ymca_schedule/venv/bin/python3 fetch_and_parse.py >> /home/pi/ymca_schedule/cron.log 2>&1
```

If you set the Drive env vars, source them in the cron job too (cron
doesn't load your shell profile by default):

```cron
0 4 * * * cd /home/pi/ymca_schedule/scripts && GDRIVE_SERVICE_ACCOUNT=/home/pi/ymca_schedule/service_account.json GDRIVE_FOLDER_ID=10SiahnbDP0kvF2moDFmuA8QhUB-_c55F GSHEET_ID=<your-sheet-id> /home/pi/ymca_schedule/venv/bin/python3 fetch_and_parse.py >> /home/pi/ymca_schedule/cron.log 2>&1
```

Check `cron.log` after the first scheduled run to confirm it worked
unattended.

## 7. (Optional) Daily conflict check against your calendar

`check_swim_conflicts.py` can warn you if a planned swim session falls
during a low-lane-availability window. It needs an `.ics` feed URL for
your calendar (a feed, not a one-time export) — whether your
"Jóhannes" Apple Calendar can publish one depends on its sharing
settings (Calendar app → right-click calendar → Share Calendar →
Public Calendar gives you a `webcal://` URL; convert `webcal://` to
`https://` for this script).

```bash
python3 check_swim_conflicts.py ../output/lane_schedule.json \
    --ics-url "https://your-calendar-feed-url/basic.ics" \
    --keyword Swim --lane-threshold 4
```

Add this as a second cron line after `fetch_and_parse.py`, piping its
output wherever you want to see warnings (a log file you check, or a
simple push-notification command if you want it proactive — your
ESP32 garage project already uses Prowl for push notifications, which
could work here too: pipe the warning text into the same Prowl API
call pattern).

If you don't want to deal with calendar feed sharing, skip `--ics-url`
entirely — without it, the script just flags the two windows hardcoded
in `DEFAULT_WATCH_WINDOWS` (Monday evening, Saturday morning) which
match your existing weekly fitness schedule, and you can adjust those
constants directly in the script if your routine changes.

## 8. How Claude reads this in future chats

Once `lane_schedule.json` is in a Google Drive folder, future claude.ai
chats can find it via Google Drive search (e.g. "check the YMCA lane
schedule for Monday" → I search Drive for `lane_schedule.json` and
read it). No need to re-upload it manually each time, and no PDF
re-parsing in chat at all.

## 9. GXP lane-availability Doc (new pipeline, runs alongside the above)

The YMCA is retiring the PDF schedule in favor of a GroupExPro (GXP)
system. `scripts/gxp_publish.py` fetches from GXP directly, parses the
interval-based schedule it returns, and writes a plain-text lane
availability document to Google Drive — this replaces the *input* side
only; it does not touch `lane_schedule.json` or the Sheet, which keep
running from the legacy pipeline until it's retired (see FUTURE.md's
retirement checklist).

**Why a Doc and not another Sheet:** GXP returns *intervals* ("Lap Swim,
Lanes 1-6, 5:30am-9:30am"), not a painted grid — there's no 64-slot grid
to fill in. A short interval-based document is both fewer tokens for
Claude to read and easier for a human to skim on a phone.

### 9.1 Create and share the Google Doc

This uses the **same service account** already set up in §4 — no new
credentials needed, and reuses the same Drive folder as
`lane_schedule.json` (no new sharing step for the folder itself).

1. In the existing **Claude / YMCA Lane Schedule** Drive folder
   (`10SiahnbDP0kvF2moDFmuA8QhUB-_c55F`), create a new blank Google Doc
   (right-click → New → Google Docs). Name it something like "YMCA Lane
   Availability".
2. Share it with the service account's email address (the `client_email`
   field in `service_account.json`) as **Editor** — same as the Sheet in
   §5. A file needs its own share even though it lives in an
   already-shared folder.
3. Copy the document ID from its URL:
   `https://docs.google.com/document/d/<ID>/edit` — the `<ID>` part.
4. Add to your environment (alongside the Drive/Sheets vars):

   ```bash
   export GDOC_ID=<your-doc-id>
   ```

### 9.2 First test run

```bash
cd scripts
python3 gxp_publish.py --dry-run
```

`--dry-run` fetches and parses for real but prints the document body to
stdout instead of uploading — use this first to sanity-check the output
before writing to the real Doc. Compare it against
`incoming/lane-schedule-doc-SAMPLE.txt` for the expected shape.

Once that looks right, drop `--dry-run`:

```bash
python3 gxp_publish.py
```

This should log `Updated Google Doc (id=...)`. Open the Doc and confirm
the STATUS block shows `Fetch result: OK` and today's date is the first
day in the SCHEDULE section.

Cache/state live in `../cache/` (gitignored): `gxp_raw/` (raw PDFs,
etiquette-cached), `gxp_state.json` (last-updated / last-successful-fetch
timestamps), `gxp_last_good_days.json` (per-day fallback data used when
a fetch fails — see the failure-handling notes at the top of
`gxp_publish.py`).

### 9.3 Cron job

Runs independently of the 4am PDF job, on its own 8-hour cadence
(spec: avoid exactly-on-the-hour):

```cron
45 5,13,21 * * * cd /home/pi/ymca_schedule/scripts && GDRIVE_SERVICE_ACCOUNT=/home/pi/ymca_schedule/service_account.json GDOC_ID=<your-doc-id> /home/pi/ymca_schedule/venv/bin/python3 gxp_publish.py >> /home/pi/ymca_schedule/gxp_cron.log 2>&1
```

The `/pi-deploy` skill's `/pi-run-gxp` and `/pi-cron` commands automate
this — see `.claude/skills/pi-deploy.md`.

### 9.4 Golden-fixture regression test

`tests/test_gxp_golden.py` checks the parser against a frozen real GXP
response and known-good hand-verified output. The fixture PDF isn't
committed (same copyright-cautious policy as `examples/*.pdf`); fetch it
once:

```bash
python3 tests/fetch_golden_fixture.py
python3 tests/test_gxp_golden.py
```
