#!/bin/sh
# HEUSC kiosk session.
#
# Start this as the login session (see docs/kiosk.md). It brings up the
# control plane and then hands the whole screen to the intent surface.
#
# Escape hatch: Ctrl+Alt+F2 switches to a plain TTY at any time.

set -eu

HEUSC_DIR="${HEUSC_DIR:-$HOME/heusc}"
HEUSC_URL="http://127.0.0.1:8420/"
BROWSER="${BROWSER:-chromium}"

cd "$HEUSC_DIR"

# 1. Control plane: web UI + proactivity scheduler + phone bridge.
python3 -m heusc serve --host 127.0.0.1 --port 8420 &
SERVE_PID=$!

cleanup() {
    kill "$SERVE_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

# 2. Wait until it answers, then take over the screen.
i=0
while [ "$i" -lt 120 ]; do
    if curl -fsS "${HEUSC_URL}api/safety" >/dev/null 2>&1; then
        break
    fi
    i=$((i + 1))
    sleep 0.5
done

export XDG_SESSION_TYPE=wayland
exec cage -- "$BROWSER" \
    --kiosk \
    --app="$HEUSC_URL" \
    --no-first-run \
    --no-default-browser-check \
    --disable-pinch \
    --use-fake-ui-for-media-stream \
    --overscroll-history-navigation=0 \
    --user-data-dir="$HOME/.cache/heusc-kiosk"
