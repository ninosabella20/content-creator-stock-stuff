#!/usr/bin/env bash
# One-command local start: installs dependencies on first run, builds the UI,
# then serves app + API on http://127.0.0.1:8000
set -euo pipefail
cd "$(dirname "$0")"
command -v ffmpeg >/dev/null || { echo "FFmpeg is required (apt install ffmpeg / brew install ffmpeg)"; exit 1; }
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r backend/requirements.txt
fi
# (re)build the interface on first run and whenever its code changed (e.g. after git pull)
if [ ! -f frontend/dist/index.html ] || [ -n "$(find frontend/src frontend/package.json -newer frontend/dist/index.html 2>/dev/null | head -1)" ]; then
  (cd frontend && npm install --no-audit --no-fund && npm run build)
fi
# keep Python dependencies in sync after updates
.venv/bin/pip install -q -r backend/requirements.txt
[ -f .env ] && set -a && . ./.env && set +a
exec .venv/bin/uvicorn composer.api:app --app-dir backend --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
