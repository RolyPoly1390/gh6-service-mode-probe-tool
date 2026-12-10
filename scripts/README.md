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
- `search_bytes.py` -- reads a range and only prints where a given byte
  pattern matches, instead of dumping everything. Useful for hunting a
  known string (e.g. UTF-16LE menu text) across a range too wide to
  eyeball as a hex dump.
- `run.sh` -- generic device-auto-discovery wrapper for *any* script (not
  just the packaged CLI): `./run.sh search_bytes.py 0x11da5c000 0x258
  530065007400750070`. `gh6-run.sh` is the same idea but specifically for
  `python3 -m gh6_explorer ...`.
- `stress_test.py` -- read-only (OP 0x75 only) vendor-request ceiling
  test: hammers reads against one address in a loop until the USB
  channel fails, reporting how many succeeded and how long it took.
  Takes an optional 3rd argument, the gap in ms between requests
  (default 20), for comparing different request rates. On a real GH6
  the ceiling looks like a rate/duty-cycle throttle rather than a fixed
  count or fixed time -- see the README's Safety section for measured
  numbers. `./run.sh stress_test.py 0x11d7f0000 5000 20`. A failure
  does *not* require a physical replug to recover from -- just re-run
  the next command.

For everything else (dump, disasm), use the packaged CLI:
`python3 -m gh6_explorer dump ...` / `python3 -m gh6_explorer disasm ...`.

- `scan_signatures.py` -- like `search_bytes.py`, but checks each chunk
  against a list of common file-format magic byte sequences (JPEG, PNG,
  GIF, ZIP, BMP, TIFF, ELF, RIFF/WAV/AVI, GZIP, BDF font) instead of one
  specific pattern -- for spotting an embedded image/archive/resource
  sitting in DRAM rather than hunting one known string.
  `./run.sh scan_signatures.py 0x11da5c000 0x4000`.
- `auto_run.py` -- auto-resuming driver for a big `dump`, `search_bytes.py`,
  or `scan_signatures.py` job. Run this with **plain `python3`, not
  through `termux-usb`** -- unlike every other script here, it doesn't
  talk to the camera directly; it repeatedly shells out to
  `gh6-run.sh`/`run.sh` (one `termux-usb` invocation per chunk) and
  automatically re-runs with the next resume address whenever a chunk
  stops early, instead of you having to notice and re-type the command
  yourself. Caps out at 60 iterations as a safety limit, then tells you
  how to continue manually from there.

  ```
  python3 auto_run.py dump 0x11d7f0000 0x2000
  python3 auto_run.py search 0x11da5c000 0x8000 530065007400750070
  python3 auto_run.py sig 0x11da5c000 0x8000
  ```
