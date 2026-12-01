#!/bin/bash
# Stops the floor console server that start_console.command started (only a server.py listening on port 8050).
stopped=0
for pid in $(lsof -t -iTCP:8050 -sTCP:LISTEN); do
  if ps -o command= -p "$pid" | grep -q "server.py"; then kill "$pid" && stopped=1; fi
done
[ "$stopped" = 1 ] && echo "Floor console stopped." || echo "The floor console is not running."
