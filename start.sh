#!/bin/sh
# Starts the hospital tools server (internal, port 8000) and the voice bot (public, $PORT).
set -e

# Tables, and the sample hospital data on an empty database (skipped when doctors exist).
python -m backend.db.seed

# The tools server is only reached from inside this container.
python -m backend.mcp_server.mcp &
MCP_PID=$!

# Wait for it, so the bot's warm-up finds the tools (up to 30 s).
i=0
until python -c "import socket; socket.create_connection(('127.0.0.1', 8000), 1)" 2>/dev/null; do
  i=$((i + 1))
  if [ "$i" -ge 30 ]; then echo "Tools server did not start" >&2; exit 1; fi
  if ! kill -0 "$MCP_PID" 2>/dev/null; then echo "Tools server exited" >&2; exit 1; fi
  sleep 1
done

# If the tools server dies, stop the bot (exec below keeps this PID), so Render restarts the container.
BOT_PID=$$
( while kill -0 "$MCP_PID" 2>/dev/null; do sleep 5; done; echo "Tools server exited" >&2; kill -TERM "$BOT_PID" ) &

TRANSPORT_ARGS=""
if [ -n "$LIVEKIT_URL" ] && [ -n "$LIVEKIT_API_KEY" ] && [ -n "$LIVEKIT_API_SECRET" ]; then
  TRANSPORT_ARGS="-t livekit"
fi

exec python -m backend.pipecat.pipeline $TRANSPORT_ARGS --host 0.0.0.0 --port "${PORT:-7860}"
