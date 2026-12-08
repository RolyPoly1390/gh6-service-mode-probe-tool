#!/data/data/com.termux/files/usr/bin/bash
# Wrapper that auto-discovers the current camera USB device path (which
# changes -- e.g. /dev/bus/usb/001/002 vs .../003 -- every time the cable is
# unplugged/replugged or the camera reconnects) and runs a gh6_explorer
# command through termux-usb automatically.
#
# Usage (same arguments you'd pass to `python3 -m gh6_explorer`):
#   ./gh6-run.sh probe
#   ./gh6-run.sh dump 0x11d7f0000 0x40
#   ./gh6-run.sh disasm 0x11d7f91d0
#   ./gh6-run.sh write 0x11fbfbd60 0xdead --expect 0x0000
#
# If more than one USB device is attached, set GH6_DEV to force a specific
# path instead of auto-detecting:
#   GH6_DEV=/dev/bus/usb/001/003 ./gh6-run.sh probe

set -euo pipefail

if [ -n "${GH6_DEV:-}" ]; then
    DEV="$GH6_DEV"
else
    # termux-usb -l prints a JSON array of device paths, e.g.
    # ["/dev/bus/usb/001/003"]. Take the first one.
    DEV="$(termux-usb -l | sed -n 's/.*"\(\/dev\/bus\/usb\/[0-9]*\/[0-9]*\)".*/\1/p' | head -n1)"
    if [ -z "$DEV" ]; then
        echo "No USB device found via 'termux-usb -l'. Is the camera plugged in and in service mode?" >&2
        exit 1
    fi
fi

echo "Using device: $DEV" >&2

CMD="python3 -m gh6_explorer $*"
exec termux-usb -r -e "$CMD" "$DEV"
