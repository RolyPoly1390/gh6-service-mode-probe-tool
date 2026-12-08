# Legacy standalone scripts

These are the original single-file scripts used during the initial
exploration session, before the project was packaged into `gh6_explorer/`.
They're kept here because they're already proven working, standalone (no
package install needed), and convenient for quick one-off runs via
`termux-usb -r -e "python3 ~/<script>.py ..." /dev/bus/usb/...`.

- `probe_fd.py` -- read-only device descriptor probe.
- `write_test.py` -- the original safe write/read-back round-trip test
  (hardcoded to the one address this was validated against,
  `0x11fbfbd60`).
- `patch_halfword.py` -- general single-halfword patch tool with a
  before-value safety check. Superseded by `python3 -m gh6_explorer write`,
  which does the same thing from the packaged CLI.

For everything else (dump, disasm), use the packaged CLI:
`python3 -m gh6_explorer dump ...` / `python3 -m gh6_explorer disasm ...`.
