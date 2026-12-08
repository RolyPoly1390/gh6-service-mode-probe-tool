#!/data/data/com.termux/files/usr/bin/bash
# Generic wrapper: auto-discovers the current camera USB device path via
# `termux-usb -l` (which changes every reconnect) and runs ANY script
# through termux-usb, passing your arguments straight through.
#
# Usage:
#   ./run.sh search_bytes.py 0x11da5c000 0x258 530065007400750070
#   ./run.sh dump_bytes.py 0x11d7f0000 0x40
#   ./run.sh -m gh6_explorer probe        (for the packaged CLI, same as gh6-run.sh)
#
# Override auto-detection if more than one USB device is attached:
#   GH6_DEV=/dev/bus/usb/001/003 ./run.sh search_bytes.py ...

set -euo pipefail

if [ -n "${GH6_DEV:-}" ]; then
    DEV="$GH6_DEV"
else
    DEV="$(termux-usb -l | sed -n 's/.*"\(\/dev\/bus\/usb\/[0-9]*\/[0-9]*\)".*/\1/p' | head -n1)"
    if [ -z "$DEV" ]; then
        echo "No USB device found via 'termux-usb -l'. Is the camera plugged in and in service mode?" >&2
        exit 1
    fi
fi

echo "Using device: $DEV" >&2

CMD="python3 $*"
exec termux-usb -r -e "$CMD" "$DEV"
