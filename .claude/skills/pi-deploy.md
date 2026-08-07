# Skill: pi-deploy

Deploy code to, and debug on, the Raspberry Pi over SSH/SCP.

## Trigger phrases
- `/pi-deploy` — deploy latest code to Pi
- `/pi-run` — run fetch_and_parse.py (legacy PDF pipeline) on Pi right now
- `/pi-run-gxp` — run gxp_publish.py (GXP pipeline) on Pi right now
- `/pi-logs` — tail the cron log on Pi
- `/pi-cron` — show or install the cron jobs on Pi (both pipelines)
- `/pi-status` — check if the Pi is reachable and show last log lines

## How to use this skill

When the user invokes any of the triggers above, follow the steps for that command. All commands start by sourcing `pi-config.local.sh` from the project root.

---

## Step 0: Load config (always do this first)

```bash
CONFIG_FILE="$(git rev-parse --show-toplevel)/pi-config.local.sh"
if [[ ! -f "$CONFIG_FILE" ]]; then
  echo "ERROR: pi-config.local.sh not found."
  echo "Run: cp pi-config.example.sh pi-config.local.sh"
  echo "Then edit pi-config.local.sh with your Pi's hostname and paths."
  exit 1
fi
source "$CONFIG_FILE"
# $PI_HOST, $PI_REMOTE_PATH, $PI_VENV_PYTHON are now set
```

---

## /pi-deploy — sync project files to Pi

Uses `rsync` to copy only source files (excludes secrets, venv, output, .git).
The service_account.json is intentionally excluded — copy it to the Pi manually once (see SETUP.md §4–5).

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
rsync -avz --progress \
  --exclude='.git' \
  --exclude='venv/' \
  --exclude='.venv/' \
  --exclude='output/' \
  --exclude='cache/' \
  --exclude='__pycache__/' \
  --exclude='*.pyc' \
  --exclude='*service_account*.json' \
  --exclude='service_account.json' \
  --exclude='pi-config.local.sh' \
  --exclude='.env' \
  --exclude='cron.log' \
  --exclude='gxp_cron.log' \
  --exclude='Temp/' \
  "$(git rev-parse --show-toplevel)/" \
  "$PI_HOST:$PI_REMOTE_PATH/"
```

After deploying, remind the user:
- If this is the first deploy, run `/pi-setup` (or follow SETUP.md §2) to install dependencies on the Pi.
- service_account.json must be copied to the Pi manually once:  
  `scp /path/to/service_account.json $PI_HOST:$PI_REMOTE_PATH/service_account.json && ssh $PI_HOST chmod 600 $PI_REMOTE_PATH/service_account.json`

---

## /pi-run — run the parser on the Pi right now

Runs `fetch_and_parse.py` interactively (stderr streamed live) so you can watch it work.

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
ssh "$PI_HOST" "cd $PI_REMOTE_PATH/scripts && \
  GDRIVE_SERVICE_ACCOUNT=$PI_REMOTE_PATH/service_account.json \
  GDRIVE_FOLDER_ID=10SiahnbDP0kvF2moDFmuA8QhUB-_c55F \
  $PI_VENV_PYTHON fetch_and_parse.py"
```

If the user wants to skip the Drive upload (first calibration run), strip the env vars:

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
ssh "$PI_HOST" "cd $PI_REMOTE_PATH/scripts && $PI_VENV_PYTHON fetch_and_parse.py"
```

---

## /pi-run-gxp — run the GXP pipeline on the Pi right now

Runs `gxp_publish.py` interactively (stderr streamed live). Ask the user for
`GDOC_ID` if it's not already known (see SETUP.md §9.1) — don't guess it.

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
ssh "$PI_HOST" "cd $PI_REMOTE_PATH/scripts && \
  GDRIVE_SERVICE_ACCOUNT=$PI_REMOTE_PATH/service_account.json \
  GDOC_ID=<doc-id> \
  $PI_VENV_PYTHON gxp_publish.py"
```

For a dry run (prints the body instead of uploading — good for a first check
after deploying):

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
ssh "$PI_HOST" "cd $PI_REMOTE_PATH/scripts && $PI_VENV_PYTHON gxp_publish.py --dry-run"
```

---

## /pi-logs — tail cron.log on the Pi

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
echo "=== Legacy PDF pipeline ==="
ssh "$PI_HOST" "tail -50 $PI_REMOTE_PATH/cron.log"
echo "=== GXP pipeline ==="
ssh "$PI_HOST" "tail -50 $PI_REMOTE_PATH/gxp_cron.log 2>/dev/null || echo 'No gxp_cron.log yet'"
```

For live follow: `ssh "$PI_HOST" "tail -f $PI_REMOTE_PATH/cron.log"` (or `gxp_cron.log`)

---

## /pi-cron — manage the cron jobs

**Show current crontab:**
```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
ssh "$PI_HOST" "crontab -l"
```

**Install/replace the daily 4am legacy PDF cron job** (ask user to confirm before running):
```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
CRON_LINE="0 4 * * * cd $PI_REMOTE_PATH/scripts && GDRIVE_SERVICE_ACCOUNT=$PI_REMOTE_PATH/service_account.json GDRIVE_FOLDER_ID=10SiahnbDP0kvF2moDFmuA8QhUB-_c55F $PI_VENV_PYTHON fetch_and_parse.py >> $PI_REMOTE_PATH/cron.log 2>&1"
ssh "$PI_HOST" "(crontab -l 2>/dev/null | grep -v fetch_and_parse; echo '$CRON_LINE') | crontab -"
echo "Cron job installed. Verify with: ssh $PI_HOST crontab -l"
```

**Install/replace the GXP cron job** (3x/day, avoids exactly-on-the-hour; runs
alongside the legacy job above, does not replace it — ask user to confirm and
for `GDOC_ID` before running):
```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
CRON_LINE="45 5,13,21 * * * cd $PI_REMOTE_PATH/scripts && GDRIVE_SERVICE_ACCOUNT=$PI_REMOTE_PATH/service_account.json GDOC_ID=<doc-id> $PI_VENV_PYTHON gxp_publish.py >> $PI_REMOTE_PATH/gxp_cron.log 2>&1"
ssh "$PI_HOST" "(crontab -l 2>/dev/null | grep -v gxp_publish; echo '$CRON_LINE') | crontab -"
echo "GXP cron job installed. Verify with: ssh $PI_HOST crontab -l"
```

---

## /pi-status — quick health check

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
echo "=== Ping ==="
ssh "$PI_HOST" "echo 'Pi reachable: OK' && uname -a"
echo "=== Last 10 log lines (legacy) ==="
ssh "$PI_HOST" "tail -10 $PI_REMOTE_PATH/cron.log 2>/dev/null || echo 'No cron.log yet'"
echo "=== Last 10 log lines (GXP) ==="
ssh "$PI_HOST" "tail -10 $PI_REMOTE_PATH/gxp_cron.log 2>/dev/null || echo 'No gxp_cron.log yet'"
echo "=== Output files ==="
ssh "$PI_HOST" "ls -lh $PI_REMOTE_PATH/output/ 2>/dev/null || echo 'No output dir yet'"
echo "=== GXP cache/state ==="
ssh "$PI_HOST" "cat $PI_REMOTE_PATH/cache/gxp_state.json 2>/dev/null || echo 'No gxp_state.json yet'"
```

---

## /pi-setup — first-time dependency install on Pi

Run this once after the first `/pi-deploy`:

```bash
source "$(git rev-parse --show-toplevel)/pi-config.local.sh"
ssh "$PI_HOST" "cd $PI_REMOTE_PATH && python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt"
```
