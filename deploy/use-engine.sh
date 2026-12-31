#!/usr/bin/env bash
# Lets the engine (native/engine) drive the panel instead of the app. Run on the Pi:
#
#   bash deploy/use-engine.sh           # switch to the engine
#   bash deploy/use-engine.sh --undo    # and back
#
# If the engine doesn't get the panel going, this goes back by itself.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
UNIT=/etc/systemd/system/pixel-engine.service
ENV_FILE=backend/.env

set_backend() {
  if grep -q '^MATRIX_BACKEND=' "$ENV_FILE"; then
    sed -i "s/^MATRIX_BACKEND=.*/MATRIX_BACKEND=$1/" "$ENV_FILE"
  else
    echo "MATRIX_BACKEND=$1" >> "$ENV_FILE"
  fi
}

undo() {
  # Two programs on the same pins would show garbage, so never both at once.
  sudo systemctl stop pixel-pusher
  sudo systemctl disable --now pixel-engine 2>/dev/null || true
  set_backend hardware
  sudo systemctl start pixel-pusher
}

# Prints what's wrong with the engine, or nothing if the app is connected to it.
problem() {
  { curl -fsS --max-time 3 http://localhost:8000/api/status 2>/dev/null \
    || curl -fsSk --max-time 3 https://localhost:8000/api/status 2>/dev/null; } | python3 -c '
import json, sys
try:
    engine = json.load(sys.stdin)["matrix"]["engine"]
except (ValueError, KeyError):
    sys.exit(print("the app is not answering"))
if not engine:
    print("the app is not using the engine")
elif engine["problem"] or not engine["connected"]:
    print(engine["problem"] or "not connected")'
}

if [ ! -f "$ENV_FILE" ] || [ ! -f /etc/systemd/system/pixel-pusher.service ]; then
  echo "Run deploy/install-pi.sh first." >&2; exit 1
fi
case "${1:-}" in
  "") ;;
  --undo) undo; echo "The app drives the panel again."; exit 0 ;;
  *) echo "unknown option: $1" >&2; exit 1 ;;
esac

echo "==> Getting the engine"
bash deploy/get-engine.sh

echo "==> Switching over (the panel goes dark for a moment)"
sudo cp deploy/pixel-engine.service "$UNIT"
sudo sed -i "s#/home/pi/pixel-pusher#$PWD#g" "$UNIT"
sudo systemctl daemon-reload
sudo systemctl stop pixel-pusher
set_backend engine
sudo systemctl enable --now pixel-engine
sudo systemctl start pixel-pusher

echo "==> Checking"
for _ in $(seq 30); do
  sleep 2
  WRONG="$(problem || true)"
  if [ -z "$WRONG" ]; then
    echo "The engine drives the panel. Back: bash deploy/use-engine.sh --undo"
    exit 0
  fi
done
echo "It doesn't work: $WRONG"
echo "What the engine says: "
sudo journalctl -u pixel-engine -n 15 --no-pager || true
undo
echo "Went back: the app drives the panel again."
exit 1
