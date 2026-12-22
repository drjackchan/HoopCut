#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

STUDIO_PORT="${HOOPCUT_STUDIO_PORT:-5001}"
UI_PORT="${HOOPCUT_UI_PORT:-5173}"
STUDIO_URL="http://127.0.0.1:${STUDIO_PORT}"
UI_URL="http://127.0.0.1:${UI_PORT}"
LOG_DIR="$ROOT/.hoopcut"
STUDIO_PID=""
UI_PID=""

need() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "HoopCut needs $1 on this Mac."
    exit 1
  fi
}

listening() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

studio_ready() {
  curl --noproxy '*' -sf "${STUDIO_URL}/api/health" >/dev/null
}

ui_ready() {
  curl --noproxy '*' -sf "$UI_URL" >/dev/null
}

wait_for() {
  local label="$1"
  local check="$2"
  local i
  for i in $(seq 1 40); do
    if "$check"; then
      return 0
    fi
    sleep 0.25
  done
  echo "HoopCut could not start the ${label}. See ${LOG_DIR}."
  exit 1
}

cleanup() {
  if [[ -n "$UI_PID" ]]; then
    kill "$UI_PID" >/dev/null 2>&1 || true
  fi
  if [[ -n "$STUDIO_PID" ]]; then
    kill "$STUDIO_PID" >/dev/null 2>&1 || true
  fi
}

need curl
need lsof
need ffmpeg
need npm

if [[ ! -x "$ROOT/.venv/bin/hoopcut" ]]; then
  echo "HoopCut is not installed yet. From this folder run:"
  echo "  python3 -m venv .venv"
  echo "  source .venv/bin/activate"
  echo "  python -m pip install -e ./src/vendor/ultralytics -e \".[studio]\""
  exit 1
fi

if [[ ! -d "$ROOT/studio/node_modules" ]]; then
  echo "Installing the workbench..."
  npm --prefix studio ci
fi

mkdir -p "$LOG_DIR"

if studio_ready; then
  echo "Processing service already running on ${STUDIO_URL}"
elif listening "$STUDIO_PORT"; then
  echo "Port ${STUDIO_PORT} is already in use by another program."
  exit 1
else
  "$ROOT/.venv/bin/hoopcut" studio --port "$STUDIO_PORT" >"$LOG_DIR/studio.log" 2>&1 &
  STUDIO_PID=$!
  wait_for "processing service" studio_ready
  echo "Processing service started on ${STUDIO_URL}"
fi

if ui_ready; then
  echo "Workbench already running on ${UI_URL}"
elif listening "$UI_PORT"; then
  echo "Port ${UI_PORT} is already in use by another program."
  cleanup
  exit 1
else
  HOOPCUT_STUDIO_TARGET="$STUDIO_URL" npm --prefix studio run dev -- --host 127.0.0.1 --port "$UI_PORT" >"$LOG_DIR/vite.log" 2>&1 &
  UI_PID=$!
  wait_for "workbench" ui_ready
  echo "Workbench started on ${UI_URL}"
fi

echo "Open ${UI_URL}"
if command -v open >/dev/null 2>&1; then
  open "$UI_URL"
fi

if [[ -z "$STUDIO_PID" && -z "$UI_PID" ]]; then
  exit 0
fi

echo "Leave this window open while you use HoopCut. Press Ctrl+C to stop it."
trap cleanup EXIT INT TERM
wait
