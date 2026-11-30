#!/bin/bash
# Double-click to start Ambient Composer. Your browser opens by itself when it is ready.
# To stop: close this Terminal window (or press Ctrl+C in it).
cd "$(dirname "$0")"
( for i in $(seq 1 1800); do
    if curl -s -o /dev/null http://127.0.0.1:8000/api/health; then open http://127.0.0.1:8000; break; fi
    sleep 1
  done ) &
WAITER=$!
./run.sh
status=$?
kill $WAITER 2>/dev/null
if [ $status -ne 0 ]; then
  echo
  read -r -p "Something went wrong (details above and in startup.log). Press Enter to close this window."
fi
