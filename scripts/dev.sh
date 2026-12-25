#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

pick_python() {
  if [[ -n "${CHAPTERFLOW_PYTHON:-}" ]]; then
    printf '%s\n' "$CHAPTERFLOW_PYTHON"
    return
  fi
  for candidate in \
    "$ROOT_DIR/.conda/python.exe" \
    "$ROOT_DIR/.conda/bin/python" \
    "$ROOT_DIR/.venv/Scripts/python.exe" \
    "$ROOT_DIR/.venv/bin/python"
  do
    if [[ -x "$candidate" ]]; then
      printf '%s\n' "$candidate"
      return
    fi
  done
  command -v python3 || command -v python
}

PYTHON_BIN="$(pick_python)"
if [[ -z "${PYTHON_BIN:-}" ]]; then
  echo "Error: Python interpreter not found. Set CHAPTERFLOW_PYTHON or create .conda/.venv." >&2
  exit 1
fi

BACKEND_HOST="${CHAPTERFLOW_HOST:-127.0.0.1}"
BACKEND_PORT="${CHAPTERFLOW_PORT:-8000}"
FRONTEND_PORT="${CHAPTERFLOW_UI_PORT:-5173}"

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  local exit_code=$?
  trap - EXIT INT TERM
  if [[ -n "$FRONTEND_PID" ]] && kill -0 "$FRONTEND_PID" 2>/dev/null; then
    kill "$FRONTEND_PID" 2>/dev/null || true
  fi
  if [[ -n "$BACKEND_PID" ]] && kill -0 "$BACKEND_PID" 2>/dev/null; then
    kill "$BACKEND_PID" 2>/dev/null || true
  fi
  wait 2>/dev/null || true
  exit "$exit_code"
}
trap cleanup EXIT INT TERM

export PYTHONPATH="$ROOT_DIR${PYTHONPATH:+:$PYTHONPATH}"

echo "[ChapterFlow] Python: $PYTHON_BIN"
echo "[ChapterFlow] Starting backend gateway on http://${BACKEND_HOST}:${BACKEND_PORT} ..."
"$PYTHON_BIN" -m uvicorn chapterflow.api.app:create_app --factory --host "$BACKEND_HOST" --port "$BACKEND_PORT" &
BACKEND_PID=$!

echo "[ChapterFlow] Starting frontend dev server on http://127.0.0.1:${FRONTEND_PORT} ..."
npm --prefix "$ROOT_DIR/ui" run dev -- --host 127.0.0.1 --port "$FRONTEND_PORT" &
FRONTEND_PID=$!

echo "[ChapterFlow] Ready! Open http://127.0.0.1:${FRONTEND_PORT} (or http://${BACKEND_HOST}:${BACKEND_PORT} for built UI)."
echo "[ChapterFlow] Press Ctrl+C to stop both services."

while true; do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "[ChapterFlow] Backend exited; stopping frontend." >&2
    wait "$BACKEND_PID"
    exit $?
  fi
  if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
    echo "[ChapterFlow] Frontend exited; stopping backend." >&2
    wait "$FRONTEND_PID"
    exit $?
  fi
  sleep 1
done
