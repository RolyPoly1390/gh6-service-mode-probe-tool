# gh6-explorer

A read-only-first reverse-engineering toolkit for the Panasonic Lumix DC-GH6's
service-mode USB interface (`04DA:2370`), built from scratch by
reimplementing the same low-level wire protocol used by
[gh7-unlocker](https://github.com/) (16-byte vendor command frames, OP 0x75
DRAM reads / OP 0x76 DRAM writes, checksum/status reply frames).

**This is not a feature-unlock tool.** Unlike gh7-unlocker, which ships
verified patches for one specific, previously-analyzed GH7 firmware build,
this project currently ships no verified patches at all for the GH6. The
GH6 speaks the same wire protocol but runs a differently-compiled firmware
image, so none of gh7-unlocker's absolute addresses carry over (confirmed
by direct testing -- see [`docs/FINDINGS.md`](docs/FINDINGS.md)). What this
project *does* provide is the transport layer and exploration tooling
needed to do that discovery work independently for the GH6, plus an
honest, cited write-up of everything found so far.

## Why this exists

The camera's normal firmware-update path doesn't expose a way to inspect
running state. Its service-mode USB interface does: a vendor-specific
protocol that can read (and, with care, write) the camera's volatile DRAM
directly. Because it's volatile DRAM, a power cycle reloads firmware fresh
from flash -- so a bad write is recoverable, which is what makes read/write
experimentation here reasonable at all.

## What's here

- `gh6_explorer/usb.py` -- the transport: frame building, checksums,
  libusb via `ctypes` (no pip dependency beyond `libusb-1.0` itself). Works
  two ways:
  - **Android/Termux**: wraps the fd `termux-usb` hands you
    (`libusb_wrap_sys_device`, bypassing Android's sandboxed device
    discovery, which otherwise makes normal libusb enumeration fail with a
    silent `NoBackendError`/I/O error).
  - **Desktop Linux/macOS**: opens by VID:PID directly, the normal way.
- `gh6_explorer/__main__.py` -- a CLI: `probe`, `read`, `dump`, `disasm`
  (needs `pip install capstone`), `write`, `widx`.
- `web/index.html` -- a self-contained WebUSB alternative to the above, for
  use straight from a browser (Chrome/Edge, desktop or Android) with no
  Termux/libusb setup at all. Same two confirmed opcodes only (`0x75`
  read / `0x76` write); see `web/README.md`.
- `docs/FINDINGS.md` -- everything discovered on a real GH6 so far: a
  `LOAD`-format firmware segment and its full PLT stub table, a fully
  disassembled Bezier curve-subdivision function (De Casteljau's
  algorithm) with no known caller yet, and a fully identified **BDF bitmap
  font loader** subsystem (confirmed via exact BDF-spec keyword strings
  found in firmware, including the full 18-entry keyword-to-code lookup
  table and the hex-row glyph decoder). Also documents a validated
  read/write round-trip, a reversible live code patch, and the current
  open effort to locate the camera's menu-item/label system (a distinct,
  not-yet-found subsystem) toward adding a custom menu entry.

## Usage

### Android / Termux

```sh
pkg install libusb termux-api python
pip install capstone   # optional, needed for `disasm`
```

**The device path changes every time the camera reconnects or the cable is
replugged** (e.g. `/dev/bus/usb/001/002` one time, `.../003` the next) --
run `termux-usb -l` to get the current path before each command, or use the
wrapper below which does that automatically:

```sh
./scripts/gh6-run.sh probe
./scripts/gh6-run.sh dump 0x11d7f0000 0x40
./scripts/gh6-run.sh disasm 0x11d7f91d0
```

If you get `Permission denied` running the wrapper, the executable bit
didn't survive extraction (some unzip tools don't restore it) -- just run
`chmod +x scripts/gh6-run.sh` once, or invoke it as `bash scripts/gh6-run.sh
probe` instead.

Or, running `termux-usb` directly yourself (substitute whatever path
`termux-usb -l` currently reports):

```sh
termux-usb -r -e "python3 -m gh6_explorer probe" /dev/bus/usb/001/003
```

`termux-usb` appends the open file descriptor as the final positional
argument automatically -- the CLI detects and strips it.

### Desktop Linux / macOS

```sh
pip install -e .
sudo python3 -m gh6_explorer probe   # root/udev rules needed for raw USB access
```

## Safety

- Everything defaults to **read-only** (OP 0x75). Nothing here claims the
  interface or sends a write frame unless you explicitly run `write`.
- `write` requires you to state the value you expect to currently be
  there (`--expect`); it aborts rather than writing if the live value
  doesn't match, so it can't silently clobber an address whose contents
  turned out to be different from what you thought.
- Writes only ever touch **volatile DRAM**. A power cycle reloads the
  camera's firmware fresh from flash.
- The service-mode USB channel has a practical per-attach request
  ceiling, and we measured it directly on a GH6 with
  `scripts/stress_test.py` (read-only the whole time, repeated reads of
  one address). It's **not a fixed count and not a fixed elapsed time**
  -- four consecutive runs, two at a 20ms gap between requests and two
  at a 100ms gap, gave:

  | gap between requests | requests before failure | time before failure |
  |---|---|---|
  | 20ms | 237 | 7.7s |
  | 20ms | 667 | 19.4s |
  | 100ms | 335 | 38.5s |
  | 100ms | 1012 | 111.2s |

  Slowing the request rate down 5x bought roughly *5.5x more time*
  before failure (far more than a flat time budget would allow) and
  somewhat more total requests too (not a flat count either) -- the
  shape looks like a **rate/duty-cycle throttle** (tolerates a certain
  average request rate, recovers gradually) rather than a hard counter
  or hard timer, with substantial extra run-to-run randomness on top
  (likely the camera's own background firmware activity, not something
  under our control). gh7-unlocker's own documentation informally cites
  "a few thousand" requests as a rule of thumb; treat any number here as
  an order of magnitude, not something to budget against precisely.
  **Recovering from a failure -- the fuller picture.** Testing this
  found two different things, not one:

  1. Most of the time, a failure does *not* need a physical replug --
     simply re-running the command (which re-claims the interface via a
     fresh `termux-usb -r`) is enough to continue. `scripts/stress_test.py`
     also has an in-process recovery mode (`libusb_reset_device` + reclaim,
     no new `termux-usb` call at all) that successfully cleared two
     transient failures in a row during testing, without any
     re-invocation or replug.
  2. But after enough sustained failures in a row (observed after the
     interface got stuck hard enough that 20 straight in-process recovery
     attempts over 100+ seconds all got **zero response on either bulk-in
     endpoint**), *every subsequent fresh invocation* also failed
     immediately on its very first command -- 6 in a row, all the exact
     same error, at the exact same address. That's a different signature
     from the usual transient blip, and only cleared after an actual
     physical cable replug.

  One caution from this testing: `probe` is **not** a reliable way to
  check whether the camera has actually recovered -- looking at its own
  implementation, it only confirms the USB interface claim succeeded, it
  never sends a real OP 0x75/0x76 command frame. It reported success
  immediately after the stuck episode above, which turned out to be
  misleading -- real reads kept failing afterward regardless. Use an
  actual `read`/`dump` to verify recovery, not `probe`.

  Practical takeaway: re-running without replugging is a fine first
  thing to try and often works, but if several fresh invocations in a
  row all fail identically on their first real command, stop retrying
  software-side and just replug the cable -- don't take a successful
  `probe` as proof the camera is responsive again.

## Status / what's not here yet

No verified feature-unlock patch exists for the GH6 yet. `docs/FINDINGS.md`
lists concrete open threads -- in particular, tracing who calls the
curve-subdivision function, and locating the actual embedded glyph/font
data the BDF loader parses (the most promising lead for a visually
confirmable live patch, since on-screen text is the one thing almost
certain to be redrawn while you're watching).

Contributions following the same read-first, verify-before-write
methodology are welcome.

## License

MIT -- see `LICENSE`. This is an independent, from-scratch implementation
of the wire protocol; no code was copied from gh7-unlocker.
