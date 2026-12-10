# GH6 Explorer (WebUSB)

A single self-contained HTML page (`index.html`) that talks to the camera directly from a
browser via [WebUSB](https://developer.mozilla.org/en-US/docs/Web/API/WebUSB_API), as an
alternative to the Termux/Python toolkit in `../scripts` and `../gh6_explorer`.

## What it implements

Only the two opcodes confirmed safe this project uses everywhere else:

- `OP 0x75` — read one DRAM halfword
- `OP 0x76` — write one DRAM halfword (volatile only; lost on power cycle)

The frame layout, checksum, and address translation (`DRAM_BASE`, `VA_TO_PA`, `widx()`) are a
direct JS port of `gh6_explorer/usb.py`'s `frame_op75` / `frame_op76` / `check_frame`, kept
byte-for-byte identical on purpose. It does **not** implement the S5 Unlocker's block-read
opcode (`0x5C`) or any other unconfirmed opcode — guessing an opcode against this camera once
caused it to power off (see `../docs/FINDINGS.md`), so this tool deliberately stays inside the
same two confirmed operations as the rest of the project.

## Using it

1. Open `index.html` in Chrome or Edge (desktop or Android) — no server needed, it works from
   a `file://` URL or from any static host.
2. Put the camera in service mode, same as for the Termux tools, and connect it over USB.
3. Click **Connect to camera** and pick it in the browser's device picker. The page does a
   sanity read of the known `0x11d7f0000` "LOAD" header address right after connecting.
4. Use the read / dump / search / write panels. Search runs in-page with the same
   retry-a-few-times-then-stop behavior as `auto_run.py`, since the per-attach request ceiling
   measured over Termux is a camera-side thing and likely still applies here.

Writes always ask for the value currently expected at that address and abort if it doesn't
match, exactly like the CLI's `write --expect`.

## Why build this alongside the Python tools

- Works from a phone's own browser without Termux, `libusb`, or a termux-usb permission dance.
- Lets you watch raw hex update live while poking at the camera, instead of round-tripping
  through shell output.
- Same protocol, so anything found with it (an address, a value) is directly usable from the
  CLI tools too, and vice versa.
