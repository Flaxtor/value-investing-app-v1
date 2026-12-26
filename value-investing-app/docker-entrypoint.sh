#!/bin/sh
set -eu

rm -f /tmp/.X0-lock /tmp/.X11-unix/X0
Xvfb :0 -screen 0 1600x1200x24 -nolisten tcp &
XVFB_PID=$!
i=0
while [ ! -S /tmp/.X11-unix/X0 ]; do
  if ! kill -0 "$XVFB_PID" 2>/dev/null; then
    wait "$XVFB_PID"
    exit 1
  fi
  i=$((i + 1))
  if [ "$i" -ge 100 ]; then
    echo "Xvfb did not become ready on display :0." >&2
    exit 1
  fi
  sleep 0.1
done
openbox --sm-disable &
OPENBOX_PID=$!
sleep 0.3
if ! kill -0 "$OPENBOX_PID" 2>/dev/null; then
  echo "Openbox window manager failed to start." >&2
  exit 1
fi
x11vnc -display :0 -forever -shared -nopw -rfbport 5900 -localhost &
websockify --web=/usr/share/novnc 6080 localhost:5900 &

exec python -m app.main
