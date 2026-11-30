#!/bin/bash
# Double-click to start Ambient Composer (the browser opens by itself when ready).
# To stop: close this Terminal window (or press Ctrl+C in it).
cd "$(dirname "$0")"
./run.sh || read -r -p "Something went wrong (details above and in startup.log). Press Enter to close."
