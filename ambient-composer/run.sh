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
if [ ! -d frontend/dist ]; then
  (cd frontend && npm install --no-audit --no-fund && npm run build)
fi
[ -f .env ] && set -a && . ./.env && set +a
exec .venv/bin/uvicorn composer.api:app --app-dir backend --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
