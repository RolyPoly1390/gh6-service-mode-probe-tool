# GH6 firmware update format (read-only, structural research)

This is separate from the WebUSB tool in this repo (which talks to the camera live
over its service-mode USB interface). This note covers Panasonic's **firmware update
file** instead — the `.zip`/`.bin` Panasonic distributes from its support site — and
what's been established about its container format, purely by offline, read-only
parsing. No camera was accessed for any of this; it's entirely analysis of the
downloaded update file.

**Tested file:** `GH6__V30.zip` (firmware 3.0, from Panasonic's DC-GH6 download page),
which unzips to `GH6_VV30.bin`.

## It's the same container format an unrelated project already documented for the G9

A separate, unaffiliated open-source project,
[lumix-g9-firmware](https://github.com/flwrgirl/lumix-g9-firmware), reverse-engineered
Panasonic's firmware update container (`UPD\0` magic, CRC32, an ECDSA P-256 signature,
a component directory, AES-encrypted components) against a Panasonic **DC-G9** update.
The GH6's update file uses the identical container layout — same magic, same `0x5C`-byte
directory entry format, same per-entry fields (name, stored offset/size, a SHA-256 of the
decrypted plaintext, a CBC IV, and a flag for "stored clear" vs "stored encrypted"). The
model identifier embedded in the file differs, as expected (GH6 is `MC501`, vs. G9's
`MC471`), confirming it's a shared Panasonic-wide packaging format, not something
G9-specific.

## What differs: **G9's recovered AES key does not work on the GH6**

The G9 project separately recovered the actual AES-128-CBC key used for G9 firmware
(5 rounds instead of the standard 10 — a weaker, reduced-round variant). That exact key
was tested directly against several of the GH6's own encrypted components (checking the
decrypted output's SHA-256 against the directory's own stored digest) and **does not
decrypt any of them**. This isn't surprising: the GH6 is a visibly different, much more
complex SoC generation than the G9 — the GH6's live firmware (see this repo's own
probe-tool findings) runs full ARM64 code with ELF-style import stubs and an embedded
libc, rather than the G9's bare-metal Cortex-A7 image. A real key recovery for the GH6
would need to be redone from scratch, specific to this camera.

## Component directory (generic structure, not camera-specific)

The tested GH6 update file declares 43 components. Names and sizes come from Panasonic's
own packaging and are the same for every GH6 unit on this firmware version — nothing
camera-specific here. A representative sample of what's declared (not exhaustive):

- `boot`, `loader1`, `loader2`, `loader3`, `storage`, `program` — core boot/runtime image
- `postboot1_r`..`postboot5_r` (plus duplicated/alternate entries) — further boot-stage
  payloads
- `eep_ow_a` / `eep_ow_b`, `eep_adj`, `eep_fix`, `eep_act_a` / `eep_act_b` — EEPROM
  calibration-management code/data (encrypted in the shipped file)
- `history`, `music`, `osdover`, `osddata` — UI/audio/on-screen-display assets
- `fileinfo`, `ninsho_db`, `wifi_info`, `menu_save`, `kizu_data`, `vkizu_data` — stored as
  **plaintext, blank placeholders** in the shipped file (near-zero entropy, all-constant
  bytes); these are per-unit runtime data stores the camera fills in itself, not real
  shipped content
- `koutei_kao`, `tc_fpga`, `usbcharge`, `hm_c_prog`/`hm_d_prog`/`hm_c_ddr`/`hm_d_ddr`/
  `hm_d_nw`/`hm_d_nw_sng`, `hr_c_prog`/`hr_d_prog`/`hr_c_ddr`, `pzm_data` — assorted
  co-processor firmware / calibration blobs (two distinct co-processor families, "hm"
  and "hr"), all encrypted

Everything listed as encrypted above is high-entropy (~8 bits/byte), consistent with real
AES output rather than padding.

## The camera's own "ROM BACKUP" menu (a stock, unmodified feature)

Entering service mode (power off, then hold **Playback + AF ON** while powering back on
— same entry sequence this repo's probe tool already documents) exposes a genuine,
unmodified Panasonic menu item under Setup → Others 2 → **ROM BACKUP**, which writes a
human-readable text dump of several EEPROM areas to the SD card. This needs no USB
connection and no opcode of any kind — it's a stock camera feature, not something this
project built.

Format (observed, not vendor-documented): a small header block naming the area ("ADJUST
ONLY", "FIX ONLY", "KIZU ONLY", "VKIZU ONLY", "UPDATE", each with a one-byte area code)
and a declared size, followed by a hex grid (row label, then 16 four-hex-digit "words"
per row). Two things worth recording for anyone else decoding this format:

- The declared "DATA SIZE" header field counts **16-bit words**, not bytes — the actual
  parsed byte count is double the number the header states.
- Once that's accounted for, the **ADJUST** and **FIX** areas' sizes match the shipped
  update file's `eep_adj`/`eep_fix` component sizes exactly (131,072 bytes each), and
  **KIZU**/**VKIZU** match `kizu_data`/`vkizu_data` exactly too (524,288 / 6,291,456
  bytes) — strong structural confirmation these live areas correspond directly to those
  named firmware components.

This matters for a possible future key-recovery attempt: "FIX" data is expected to be
identical across every unit of a given camera model (unlike "ADJUST", which is per-unit
factory calibration), so a FIX-area ROM BACKUP dump is a real, substantial known-plaintext
candidate for the shipped update's encrypted `eep_fix` component — a cleaner oracle than
having only the component's own stored SHA-256 to check a candidate key against.

## Status: key recovery not attempted to completion

Turning that known-plaintext/ciphertext relationship into the actual key needs an
algebraic/SAT-based attack on the reduced 5-round cipher (a legitimate, established
cryptanalysis technique against *reduced-round* AES specifically — this says nothing
about full AES-128, which remains practically unbreakable). That hasn't been completed
here; it needs proper tooling (a SAT solver or equivalent) that wasn't available in the
environment this was explored from. Left as an open item for anyone picking this up.

## Credits

- [lumix-g9-firmware](https://github.com/flwrgirl/lumix-g9-firmware) (MIT) — the UPD
  container format and reduced-round AES-128 details this builds on, established against
  a Panasonic DC-G9 update.
- Panasonic's own DC-GH6 support/download page for the firmware file itself (not
  redistributed here).
