#!/usr/bin/env bash
# Browser acceptance checks for the web UI. Starts a throwaway server with the simulated runtime,
# runs each check, prints results and saves screenshots. Needs: pip install playwright && playwright install chromium
# (or NETLAB_CHROME=/path/to/chrome).
set -euo pipefail
cd "$(dirname "$0")/../.."
HOME_DIR=$(mktemp -d)
PORT=${PORT:-8099}
export NETLAB_URL="http://127.0.0.1:$PORT"
for check in ui_terminals ui_canvas ui_themes ui_bare ui_inspector ui_branch ui_campus ui_intent_help ui_labs ui_mlag ui_sonic; do
  rm -rf "$HOME_DIR"/*
  python3 -m netlab serve --port "$PORT" --home "$HOME_DIR" --fake-runtime >/dev/null 2>&1 &
  PID=$!; sleep 2
  echo "===== $check"
  python3 "tests/ui/$check.py" || { kill $PID; exit 1; }
  kill $PID; wait $PID 2>/dev/null || true
done
echo "Screenshots in ${NETLAB_SHOTS:-/tmp/netlab-shots}"
