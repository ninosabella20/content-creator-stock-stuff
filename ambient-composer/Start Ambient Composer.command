#!/bin/bash
# Double-click to start Ambient Composer. Your browser opens by itself when it is ready.
# To stop: close this Terminal window (or press Ctrl+C in it).
cd "$(dirname "$0")"
echo "Starting Ambient Composer… (first start can take a few minutes)"
( for i in $(seq 1 900); do
    if curl -s -o /dev/null http://127.0.0.1:8000/api/health; then open http://127.0.0.1:8000; break; fi
    sleep 1
  done ) &
./run.sh
