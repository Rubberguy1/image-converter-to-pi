#!/usr/bin/env bash
# Gives the panel a CPU core of its own, which steadies its refresh. For a Pi with
# four cores (3, 4, Zero 2 W). Run on the Pi, then reboot:
#
#   bash deploy/tune-pi.sh           # turn it on
#   bash deploy/tune-pi.sh --undo    # put back what was there
#
# It changes four options in the kernel's command line, the ones the matrix library
# recommends, and keeps the original next to it as cmdline.txt.before-tuning.
set -euo pipefail

OPTIONS="isolcpus=domain,managed_irq,3 nohz_full=3 rcu_nocbs=3 irqaffinity=0,1,2"
NAMES='^(isolcpus|nohz_full|rcu_nocbs|irqaffinity)='

FILE="${CMDLINE_FILE:-}"
for f in /boot/firmware/cmdline.txt /boot/cmdline.txt; do
  if [ -z "$FILE" ] && [ -f "$f" ]; then FILE="$f"; fi
done
if [ -z "$FILE" ]; then echo "No cmdline.txt found. Is this a Raspberry Pi?" >&2; exit 1; fi
BACKUP="$FILE.before-tuning"

words() { tr -s '[:space:]' '\n' < "$1" | sed '/^$/d'; }
one_line() { paste -sd' ' -; }

case "${1:-}" in
  "")
    if [ "$(getconf _NPROCESSORS_CONF)" -lt 4 ]; then
      echo "This Pi has fewer than four cores, so it can't spare one." >&2; exit 1
    fi
    [ -f "$BACKUP" ] || sudo cp "$FILE" "$BACKUP"
    WANTED="$OPTIONS" ;;
  --undo)
    if [ ! -f "$BACKUP" ]; then echo "Nothing to undo."; exit 0; fi
    WANTED="$( (words "$BACKUP" | grep -E "$NAMES" || true) | one_line)" ;;
  *) echo "unknown option: $1" >&2; exit 1 ;;
esac

# The file must stay one line, and without root= the Pi doesn't boot.
LINE="$(words "$FILE" | grep -vE "$NAMES" | one_line)${WANTED:+ $WANTED}"
if ! grep -q 'root=' <<< "$LINE"; then echo "$FILE looks unusual; leaving it alone." >&2; exit 1; fi
if [ "$LINE" = "$(words "$FILE" | one_line)" ]; then echo "Already done, nothing changed."; exit 0; fi

echo "$LINE" | sudo tee "$FILE.new" > /dev/null
sudo mv "$FILE.new" "$FILE"
if [ "${1:-}" = --undo ]; then sudo rm -f "$BACKUP"; fi
sync
echo "$FILE is now:"
echo "  $LINE"
echo "Reboot to apply it: sudo reboot"
