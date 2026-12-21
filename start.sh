#!/usr/bin/env bash
# Start Price Tracker locally (no Docker) on macOS / Linux: backend API + scheduler and the web app.
# Usage: ./start.sh [--port 3000] [--backend-port 8000] [--no-browser] [--rebuild]
# First run sets everything up; later runs start in seconds. Press Ctrl+C to stop both servers.
set -euo pipefail

PORT=3000
BACKEND_PORT=8000
OPEN_BROWSER=1
REBUILD=0
while [ $# -gt 0 ]; do
  case "$1" in
    --port) PORT="$2"; shift 2 ;;
    --backend-port) BACKEND_PORT="$2"; shift 2 ;;
    --no-browser) OPEN_BROWSER=0; shift ;;
    --rebuild) REBUILD=1; shift ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

ROOT="$(cd "$(dirname "$0")" && pwd)"
BACKEND="$ROOT/backend"
FRONTEND="$ROOT/frontend"
VENV="$ROOT/.venv"
if [ -x "$VENV/bin/python" ]; then VPY="$VENV/bin/python"; else VPY="$VENV/Scripts/python.exe"; fi

say() { printf '\033[36m==> %s\033[0m\n' "$1"; }
fail() { printf '\033[31mERROR: %s\033[0m\n' "$1"; exit 1; }
sha() { if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }
port_in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then PY="$c"; break; fi
done
[ -x "$VPY" ] || [ -n "$PY" ] || fail "Python 3.11 or newer is required."
command -v node >/dev/null || fail "Node.js is required (https://nodejs.org/)."
for p in "$BACKEND_PORT" "$PORT"; do
  if port_in_use "$p"; then fail "Port $p is already in use. Is the app already running? Use --port / --backend-port to pick others."; fi
done

# backend
if [ ! -x "$VPY" ]; then
  say "Creating the Python environment (first run only)"
  "$PY" -m venv "$VENV"
  if [ -x "$VENV/bin/python" ]; then VPY="$VENV/bin/python"; else VPY="$VENV/Scripts/python.exe"; fi
fi
REQ_HASH="$(sha "$BACKEND/requirements.txt")"
if [ "$(cat "$VENV/.requirements.sha256" 2>/dev/null)" != "$REQ_HASH" ]; then
  say "Installing backend packages"
  "$VPY" -m pip install --disable-pip-version-check -q -r "$BACKEND/requirements.txt"
  echo "$REQ_HASH" > "$VENV/.requirements.sha256"
fi
say "Updating the database"
mkdir -p "$BACKEND/data"
(cd "$BACKEND" && "$VPY" -m alembic upgrade head)

# frontend
cd "$FRONTEND"
LOCK_HASH="$(sha package-lock.json)"
if [ "$(cat node_modules/.package-lock.sha256 2>/dev/null)" != "$LOCK_HASH" ]; then
  say "Installing web app packages"
  npm install --no-audit --no-fund --loglevel=error
  sha package-lock.json > node_modules/.package-lock.sha256
fi
if [ "$REBUILD" = 1 ] || [ ! -f .next/BUILD_ID ] || \
   [ -n "$(find src public package.json next.config.* tsconfig.json postcss.config.* -newer .next/BUILD_ID -print -quit 2>/dev/null)" ]; then
  say "Building the web app (takes a minute, only after code changes)"
  npm run build --silent
fi

# run
say "Starting the backend on port $BACKEND_PORT (logs: backend/data/backend.log)"
(cd "$BACKEND" && exec "$VPY" -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port "$BACKEND_PORT") \
  > "$BACKEND/data/backend.log" 2>&1 &
BACKEND_PID=$!
trap 'say "Stopping the backend"; kill "$BACKEND_PID" 2>/dev/null || true' EXIT

for _ in $(seq 1 60); do
  kill -0 "$BACKEND_PID" 2>/dev/null || break
  if curl -fs "http://127.0.0.1:$BACKEND_PORT/api/health" >/dev/null 2>&1; then READY=1; break; fi
  sleep 0.5
done
[ "${READY:-0}" = 1 ] || { tail -20 "$BACKEND/data/backend.log"; fail "The backend did not start. See backend/data/backend.log."; }

URL="http://localhost:$PORT"
printf '\n  \033[32mPrice Tracker is running at %s\n  Press Ctrl+C to stop.\033[0m\n\n' "$URL"
if [ "$OPEN_BROWSER" = 1 ]; then
  (sleep 3; if command -v open >/dev/null; then open "$URL"; elif command -v xdg-open >/dev/null; then xdg-open "$URL"; fi) >/dev/null 2>&1 &
fi
BACKEND_URL="http://127.0.0.1:$BACKEND_PORT" npm exec --no -- next start -p "$PORT"
