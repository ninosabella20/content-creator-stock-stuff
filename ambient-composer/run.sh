#!/usr/bin/env bash
# Starts Music Studio on http://127.0.0.1:8000
# First start installs dependencies (a few minutes); later starts take seconds.
# Everything is also written to startup.log in this folder.
set -uo pipefail
cd "$(dirname "$0")"
LOG="$PWD/startup.log"
: > "$LOG"
exec > >(tee -a "$LOG") 2>&1

step() { echo; echo "==> [$1/5] $2"; }
fail() {
  echo
  echo "!!! $1"
  echo "!!! Nothing was changed on your computer apart from this folder."
  echo "!!! Please send the file startup.log (in this folder), or the lines above, for help."
  exit 1
}

step 1 "Checking required programs"
command -v ffmpeg >/dev/null || fail "FFmpeg is missing. Install it with:  brew install ffmpeg"
PY=""
for c in python3.13 python3.12 python3.11 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$c"; break
  fi
done
[ -n "$PY" ] || fail "Python 3.11 or newer is missing. Install it with:  brew install python@3.12"
command -v npm >/dev/null || fail "Node.js is missing. Install it with:  brew install node"
echo "    ffmpeg: $(command -v ffmpeg)"
echo "    python: $($PY --version) ($(uname -m))"
echo "    node:   $(node --version)"

step 2 "Python environment"
if [ ! -x .venv/bin/python ]; then
  echo "    creating .venv (first start only)"
  "$PY" -m venv .venv || fail "Could not create the Python environment."
fi
.venv/bin/python -m pip install --upgrade --disable-pip-version-check -q pip || true

step 3 "Installing audio libraries (first start: a few minutes; afterwards instant)"
# --only-binary: never compile from source (that can hang for hours); fail fast instead
.venv/bin/python -m pip install --disable-pip-version-check --only-binary=:all: --progress-bar on \
  -r backend/requirements.txt \
  || fail "Installing the Python libraries failed (see the lines above: usually a package with no ready-made build for this Mac)."
.venv/bin/python -c "import librosa, fastapi, soundfile, pyloudnorm" \
  || fail "The libraries installed but cannot be loaded (see above)."
# Optional: PyTorch for the Vocal Remover's "Best" quality (uses the Mac's GPU). Never fatal.
if [ "$(uname)-$(uname -m)" = "Darwin-arm64" ] && ! .venv/bin/python -c "import torch" 2>/dev/null; then
  echo "    Vocal Remover: installing PyTorch for Best quality (one time, 1-3 minutes)"
  .venv/bin/python -m pip install --disable-pip-version-check --only-binary=:all: --progress-bar on "torch>=2.4" \
    || echo "    (PyTorch could not be installed; the Vocal Remover will use Fast quality instead)"
fi

step 4 "Building the interface"
if [ ! -f frontend/dist/index.html ] || [ -n "$(find frontend/src frontend/package.json -newer frontend/dist/index.html 2>/dev/null | head -1)" ]; then
  (cd frontend && npm install --no-audit --no-fund && npm run build) || fail "Building the interface failed (see above)."
else
  echo "    up to date"
fi

step 5 "Starting the app"
[ -f .env ] && set -a && . ./.env && set +a
# open the browser by itself once the server answers (macOS)
if [ "$(uname)" = "Darwin" ]; then
  ( for i in $(seq 1 120); do
      if curl -s -o /dev/null "http://127.0.0.1:${PORT:-8000}/api/health"; then open "http://127.0.0.1:${PORT:-8000}"; break; fi
      sleep 1
    done ) &
fi
echo
echo "    Ready in a moment at  http://127.0.0.1:8000"
echo "    Keep this window open while you use the app. Close it (or press Ctrl+C) to stop."
echo
exec .venv/bin/python -m uvicorn composer.api:app --app-dir backend --host "${HOST:-127.0.0.1}" --port "${PORT:-8000}"
