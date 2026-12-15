# GH6 Service Mode Probe Tool

A single self-contained web page that talks to a Panasonic GH6 directly from the browser
over [WebUSB](https://developer.mozilla.org/en-US/docs/Web/API/WebUSB_API) — no app, no
install, works from a phone or a desktop.

**Live page (once GitHub Pages is enabled on this repo): see the repo's "Environments" /
Pages link on the right-hand side of the GitHub page, or open `index.html` directly.**

## Screenshots

Connecting and confirming service mode from the camera's own Setup menu:

![Connect panel and normal-vs-service-mode Setup menu comparison](screenshots/connect-and-service-mode.png)

The read/dump/search/preset panels:

![Read, Dump, and Search panels](screenshots/tool-panels.png)

## What it implements

Only the two opcodes confirmed safe against a real GH6:

- `OP 0x75` — read one DRAM halfword
- `OP 0x76` — write one DRAM halfword (volatile only — lost on power cycle)

It does **not** implement any other opcode. Guessing an unconfirmed opcode against this
camera once caused it to power off, so this tool deliberately stays inside these two
confirmed operations and nothing else.

## Using it

1. Open the page in Chrome or Edge (desktop or Android) — works from a `file://` URL, or
   from this repo's GitHub Pages URL once enabled (WebUSB requires a secure context, so the
   `https://` Pages URL is what makes this usable on a phone without copying the file over).
2. Power off the camera, then hold **Playback + AF ON** while turning it back on to enter
   service mode, and plug it in over USB.
3. Click **Connect to camera** and pick it in the browser's device picker.
4. Use the Read / Dump / Search / Diff / Write / Patches panels.

Writes always ask for the value currently expected at that address and abort if it doesn't
match. All writes target volatile DRAM only, so a power cycle reloads the camera's firmware
fresh from flash and reverts anything written here, by design.

## Presets

Built-in search presets (common bitrates, file signatures, a few GH7-specific strings used
as a cross-check) live in `presets.json` next to the page, and can be edited directly, or
replaced/extended via the page's own Import/Export buttons — no code changes needed.

## Known limits over USB

- **Per-click dump cap:** the Dump panel reads at most `0x800` halfwords
  (2048 halfwords / 4096 bytes) in one click. This is just a UI-level sanity
  cap, not a protocol limit — click Dump again (or page forward) to read
  further.
- **Per-connection request ceiling:** measured repeatedly on a real GH6, the
  WebUSB channel reliably stalls after roughly **~1024 successful halfword
  reads (~2048 bytes) since the last connect**, regardless of how the
  requests are paced. That points to a per-session request-count ceiling
  rather than a time-based cooldown, so waiting longer after it trips
  doesn't help — only reconnecting does. Reconnecting means **unplugging
  the USB cable and plugging it back in** (then Connect in the page again);
  a camera **power cycle is not needed** and doesn't reset the count on its
  own — it's the USB connection itself that needs to be dropped and
  re-established. The tool tracks this with a live
  "Requests: n / ~1024" gauge and warns once you pass 900.
- **Inter-request pacing:** each read/write is paced ~100ms apart. Stress
  testing showed ~20ms pacing tends to trip the ceiling after only
  250–650 requests, while ~100ms reliably gets 1000+ requests before
  tripping it — so 100ms is a validated, better-performing setting, not an
  arbitrary default.

See the in-page "Learn more" panel for more detail and the exact numbers.

## Safety

This is read-only by default. The two opcodes above are the only ones this page will ever
send. See the in-page "Learn more" panel for the full safety notes (known-good reference
address, why a channel sometimes stalls, and so on).

## Related research

[`docs/firmware-update-format.md`](docs/firmware-update-format.md) — separate, offline
research on Panasonic's **firmware update file** format (not the live USB interface this
tool uses): confirms the GH6 update container matches an unrelated project's G9 research,
rules out that project's recovered key for the GH6, and documents the camera's own stock
"ROM BACKUP" menu feature as a source of known-plaintext for a possible future key-recovery
attempt.

## Credits

This tool builds on protocol research and prior work from:

- [rileydeacon/s5-unlocker](https://github.com/rileydeacon/s5-unlocker.git)
- [kajeagentspi/gh7-unlocker](https://github.com/kajeagentspi/gh7-unlocker.git)
