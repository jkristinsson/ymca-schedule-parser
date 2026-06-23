#!/usr/bin/env bash
# Pi connection configuration — EXAMPLE FILE, safe to commit.
#
# To use: copy this to pi-config.local.sh (gitignored) and edit the values.
#   cp pi-config.example.sh pi-config.local.sh
#
# pi-config.local.sh is sourced by the /pi-deploy skill automatically.

# SSH target: user@hostname or user@IP
PI_HOST="honey@mead.local"

# Absolute path on the Pi where the project lives
PI_REMOTE_PATH="/home/honey/ymca_schedule"

# Python interpreter inside the Pi's venv
PI_VENV_PYTHON="/home/honey/ymca_schedule/venv/bin/python3"

# SSH alias shorthand (if configured in ~/.ssh/config)
# PI_HOST="mead"  ← this also works if you have a Host mead entry
