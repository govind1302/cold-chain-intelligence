#!/bin/bash
# Floor console: double-click in Finder (or run ./start_console.command). Starts the local server if it is not running
# yet, then opens http://127.0.0.1:8050 in the browser. The server keeps running after this window closes; stop it with
# stop_console.command. Local only (127.0.0.1): nothing is sent anywhere.
cd "$(dirname "$0")" || exit 1
URL="http://127.0.0.1:8050"
PY="${CCI_PYTHON:-/opt/anaconda3/bin/python}"
[ -x "$PY" ] || PY="$(command -v python3)"
running() { curl -s --max-time 2 "$URL/status" | grep -q '"server": *true'; }

if running; then
  echo "The floor console is already running."
else
  if [ ! -d outputs/live/data ]; then
    echo "No working data yet. Set it up once with:  $PY run_night.py --date 2026-09-28 --init"
    exit 1
  fi
  echo "Starting the floor console..."
  nohup "$PY" server.py > outputs/live/server.log 2>&1 &
  disown
  for _ in $(seq 1 75); do running && break; sleep 0.2; done
  if ! running; then
    echo "The server did not start (is something else using port 8050?). Last lines of outputs/live/server.log:"
    tail -20 outputs/live/server.log
    exit 1
  fi
fi
open "$URL"
echo "Floor console: $URL   (analyst view: $URL/analyst.html)"
