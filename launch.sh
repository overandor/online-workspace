#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"

PORT="${PORT:-7373}"
WORKSPACE_ROOT="${WORKSPACE_ROOT:-$HOME/Downloads}"

# Generate a random bearer token if not provided
if [ -z "${WORKSPACE_AUTH_TOKEN:-}" ]; then
  WORKSPACE_AUTH_TOKEN=$(openssl rand -hex 16 2>/dev/null || python3 -c "import secrets; print(secrets.token_hex(16))")
fi

export WORKSPACE_AUTH_TOKEN
export WORKSPACE_ROOT
export PORT

echo "========================================"
echo "  Online Workspace — Launching"
echo "========================================"
echo "Root:     $WORKSPACE_ROOT"
echo "Port:     $PORT"
echo "Token:    $WORKSPACE_AUTH_TOKEN"
echo ""

# Start server in background
.venv/bin/uvicorn server:app --host 127.0.0.1 --port "$PORT" --no-access-log &
SERVER_PID=$!
sleep 3

# Verify server is up
if ! kill -0 $SERVER_PID 2>/dev/null; then
  echo "Server failed to start."
  exit 1
fi

echo "Local:    http://127.0.0.1:$PORT"
echo ""

# Start cloudflared quick tunnel (no account needed)
cloudflared tunnel --url "http://127.0.0.1:$PORT" > /tmp/cloudflared.log 2>&1 &
TUNNEL_PID=$!
sleep 5

# Extract public URL
URL=$(grep -oE 'https://[a-zA-Z0-9\-]+\.trycloudflare\.com' /tmp/cloudflared.log | head -n1 || true)

if [ -n "$URL" ]; then
  echo "Public:   $URL"
  echo "Token:    $WORKSPACE_AUTH_TOKEN"
  echo ""
  echo "Paste the token into the 'Token…' box in the top-right of the UI."
  echo ""
else
  echo "Waiting for tunnel URL..."
  sleep 3
  URL=$(grep -oE 'https://[a-zA-Z0-9\-]+\.trycloudflare\.com' /tmp/cloudflared.log | head -n1 || true)
  echo "Public:   ${URL:-'(check /tmp/cloudflared.log)' }"
  echo "Token:    $WORKSPACE_AUTH_TOKEN"
fi

echo ""
echo "Press Ctrl+C to stop."

# Cleanup on exit
cleanup() {
  echo ""
  echo "Shutting down..."
  kill $TUNNEL_PID 2>/dev/null || true
  kill $SERVER_PID 2>/dev/null || true
  wait 2>/dev/null || true
  echo "Stopped."
}
trap cleanup INT TERM EXIT

wait $SERVER_PID
