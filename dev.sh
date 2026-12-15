#!/usr/bin/env bash
# Starts the backend and frontend dev servers together, in one terminal.
# Ctrl+C stops both. See USAGE.md for manual (two-terminal) instructions
# and troubleshooting.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$ROOT_DIR/backend"
FRONTEND_DIR="$ROOT_DIR/frontend"

port_in_use() {
  lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
}

check_port() {
  if port_in_use "$1"; then
    echo "ERROR: port $1 is already in use (needed for $2)." >&2
    echo "  See what's using it: lsof -nP -iTCP:$1 -sTCP:LISTEN" >&2
    echo "  Stop it with: kill <PID>" >&2
    exit 1
  fi
}

# Git refuses to run hooks from a fresh clone on its own -- that would make
# `git clone` remote code execution -- so core.hooksPath is local config that
# has to be set once per clone. Doing it here means nobody has to remember.
if [ "$(git -C "$ROOT_DIR" config --get core.hooksPath || true)" != "scripts/hooks" ]; then
  git -C "$ROOT_DIR" config core.hooksPath scripts/hooks
  echo "Enabled repo git hooks (backlog checks). See README.md."
fi

check_port 8000 backend
check_port 5173 frontend

[ -d "$BACKEND_DIR/.venv" ] || {
  echo "ERROR: backend/.venv not found. One-time setup:" >&2
  echo "  cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt -r requirements-dev.txt" >&2
  exit 1
}

[ -f "$BACKEND_DIR/.env" ] || {
  echo "ERROR: backend/.env not found. Run:" >&2
  echo "  cp backend/.env.example backend/.env" >&2
  echo "  then edit it and set your real ANTHROPIC_API_KEY." >&2
  exit 1
}

[ -d "$FRONTEND_DIR/node_modules" ] || {
  echo "ERROR: frontend/node_modules not found. Run:" >&2
  echo "  cd frontend && npm install" >&2
  exit 1
}

# DATABASE_URL is required (S1.1.1) -- the backend refuses to start without it,
# so catch it here with instructions rather than a Pydantic traceback.
if ! grep -q "^DATABASE_URL=" "$BACKEND_DIR/.env"; then
  echo "ERROR: backend/.env has no DATABASE_URL." >&2
  echo "  Add this line (Homebrew Postgres, the documented local setup):" >&2
  echo "    DATABASE_URL=postgresql+asyncpg://localhost/ai_companion" >&2
  echo "  See USAGE.md 'Database' for installing and starting Postgres." >&2
  exit 1
fi

# MESSAGE_ENCRYPTION_KEYS is required (S1.3.3): chat content is encrypted at rest and
# the backend refuses to start without a valid key. Never lose it: without it the
# stored conversations cannot be read.
if ! grep -Eq "^MESSAGE_ENCRYPTION_KEYS=.+" "$BACKEND_DIR/.env"; then
  echo "ERROR: backend/.env has no MESSAGE_ENCRYPTION_KEYS." >&2
  echo "  Generate one and add it as MESSAGE_ENCRYPTION_KEYS=<key>:" >&2
  echo "    cd backend && source .venv/bin/activate && python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"" >&2
  exit 1
fi

if grep -q "sk-ant-your-key-here" "$BACKEND_DIR/.env"; then
  echo "WARNING: backend/.env still has the placeholder ANTHROPIC_API_KEY." >&2
  echo "  Chat requests will fail with 401 until you set a real key and restart." >&2
fi

# Pictures that keep her face (S8.7) run on a local ComfyUI. Started here only when COMFYUI_BASE_URL points at this
# machine, ComfyUI is installed at COMFYUI_DIR (default ~/ComfyUI) and nothing is already listening on its port.
COMFYUI_PID=""
COMFYUI_DIR="${COMFYUI_DIR:-$HOME/ComfyUI}"
COMFYUI_URL=$(grep -E "^COMFYUI_BASE_URL=" "$BACKEND_DIR/.env" | cut -d= -f2- || true)
COMFYUI_PORT=$(printf '%s' "$COMFYUI_URL" | sed -nE 's#^https?://(127\.0\.0\.1|localhost):([0-9]+).*#\2#p')
if [ -n "$COMFYUI_PORT" ]; then
  if lsof -ti "tcp:$COMFYUI_PORT" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "ComfyUI already running on port $COMFYUI_PORT; using it."
  elif [ -x "$COMFYUI_DIR/.venv/bin/python" ]; then
    (cd "$COMFYUI_DIR" && exec .venv/bin/python main.py --listen 127.0.0.1 --port "$COMFYUI_PORT" > /tmp/comfyui-dev.log 2>&1) &
    COMFYUI_PID=$!
    echo "Starting ComfyUI on port $COMFYUI_PORT (log: /tmp/comfyui-dev.log)."
  else
    echo "WARNING: COMFYUI_BASE_URL is set but ComfyUI was not found at $COMFYUI_DIR (set COMFYUI_DIR)." >&2
    echo "  Pictures and videos that need it will fail until it runs." >&2
  fi
fi

cleanup() {
  echo ""
  echo "Stopping backend and frontend${COMFYUI_PID:+ and ComfyUI}..."
  kill "$BACKEND_PID" "$FRONTEND_PID" $COMFYUI_PID 2>/dev/null || true
}
trap cleanup EXIT INT TERM

(cd "$BACKEND_DIR" && source .venv/bin/activate && exec python -m uvicorn src.main:app --reload --port 8000) &
BACKEND_PID=$!

(cd "$FRONTEND_DIR" && exec npm run dev) &
FRONTEND_PID=$!

echo ""
echo "Backend:  http://localhost:8000"
echo "Frontend: http://localhost:5173"
[ -n "$COMFYUI_PID" ] && echo "ComfyUI:  $COMFYUI_URL"
echo "Press Ctrl+C to stop everything this started."
echo ""

wait
