# GH6 service-mode firmware findings

Everything below was found read-only (OP 0x75 only) over the GH6's service-mode
USB interface, except for one deliberately reversible write/read-back test
(see "Write path validation"). All addresses are virtual addresses (VA) as
used by `widx()` -- i.e. the same scheme `gh7-unlocker` uses
(`PA = VA + 0x300000000`, `DRAM_BASE = 0x400000000`).

## Device identity

- VID:PID `04da:2370` -- same PID as the GH7's service-mode interface.
- bcdDevice `0x0100`, `bNumConfigurations: 2`.
- The GH7 tool's hardcoded FW 1.8 signature anchor addresses
  (`0x11DE142BC`, `0x11DDF0750`) read back as `0xFFFFFFFFFFFFFFFF` on this
  GH6 -- i.e. unmapped/floating, not GH7 code. The GH6 speaks the same wire
  protocol but runs a differently-compiled firmware image; none of the GH7
  tool's absolute patch addresses can be reused as-is (confirmed by direct
  read-only checks against several of its `CAVE_*`/`D0xP_BASE` constants --
  see "GH7 address reuse check" below).

## A `LOAD`-format firmware segment at `0x11d7f0000`

```
0x11d7f0000: "LOAD" magic, 00 00 00 00
0x11d7f0008..0x11d7f0038: six embedded 64-bit LE pointers, including
                          self-referential start/end-of-segment pointers
```

Immediately followed by a PLT-style import-stub table:

- **Stub table bounds:** `0x11d7f0038` .. `0x11d7f1870` (~6.2 KB). Each
  entry: `adrp`/`add`/`br x16` (standard ELF-style PLT stub pattern), with a
  distinct larger first ("PLT0"-style) entry.
- Zero padding follows from `0x11d7f1870`.

## Scattered code beyond the stub table (not a clean padding gap)

- `0x11d7f3040`, `0x11d7f30a0`: tokenizer/classifier helpers.
- `0x11d7f3170`: large token-type dispatcher (BDF property-value parser,
  see below) -- dispatches on a numeric token-type code (0, 4, 6, `0xa`,
  `0xf`, `0x11`, `0x12`, `0x15`, ...) to many handler blocks.
- `0x11d7f5000`..: decimal-integer-pair parser. Parses CR-delimited text
  lines, calls the `0x11d7f3170` dispatcher per field, and stores two
  signed 16-bit values (classic ASCII-to-int loop: subtract `0x30` per
  digit, `*10` accumulate, handle leading `-`) into a struct at offsets
  `+8`/`+0xa` -- an (x, y) coordinate pair. Likely feeds coordinate-pair
  tables (see curve-subdivision function below) from a text source.
- `0x11d7f7000`..: more code in the same family (not fully disassembled).

## Bezier curve-subdivision function: `0x11d7f91d0`

Fully disassembled with Capstone (AArch64). Confirmed to be De Casteljau's
algorithm (recursive midpoint subdivision: repeated
`(a+b+((a+b)>>31))>>1` signed-rounding-average idiom applied across
multiple control-point pairs), plus two helper envelope-update routines at
`0x11d7f8e10` and inside `0x11d7f8df0`. Every branch closes cleanly to a
`ret` or already-seen code.

**Unresolved:** no caller of this function has been found. Every lead we
chased for a name/symbol table came up empty:
- The `DCW_FDLA`-magic table at `0x11f9c0000` (self-referential pointers to
  `0x11f9c00e0` [empty] and `0x11f9c0450` [a short type/tag byte array,
  ~45 bytes, then zero padding] -- not a name table).
- All six pointers in the original `LOAD` header (`0x11d7f0008`..`0x38`):
  two already used to find the stub table/header itself, the rest either
  zero/empty (`0x11fbfbd60`, `0x11fce558c`) or unmapped (`0x11fce5590`).

So we know *what* this function computes, but not *which camera feature*
(lens curve? IBIS limit curve? tone curve?) it belongs to.

## BDF bitmap font loader (the best-identified subsystem)

The `0x11d7f3170` dispatcher plus a string/constant pool at
`0x11da5e100`..`0x11da5e520` together identify a **BDF (Glyph Bitmap
Distribution Format) font loader** -- almost certainly what the camera uses
to load the font it renders on-screen menu/overlay text with.

Evidence (exact BDF spec keywords found as literal ASCII strings):
`CHARS`, `BITMAP`, `DWIDTH`, `SWIDTH`, `COMMENT`, `DWIDTH1`, `ENDCHAR`,
`ENDFONT`, `SWIDTH1`, `VVECTOR`, `ENCODING`, `METRICSSET`,
`ENDPROPERTIES`, `CONTENTVERSION`, `FONTBOUNDINGBOX`, `STARTPROPERTIES`,
plus Thai-script font-metric properties (`THAI_TOP`, `THAI_ABOVE`,
`THAI_BASE`, `THAI_BELOW`, `THAI_SHIFT`) and version strings `"2.1"`/`"2.2"`
(matching the real BDF spec's `STARTFONT 2.1` header line).

A large pointer table at `0x11da5e540`..`0x11da5e700` pairs each keyword
with two function-pointer addresses back in the `0x11d7f7000`-`0x11d7f9000`
code range -- a property-handler dispatch table, one pair per keyword.

Nearby in the same pool: printf-style format strings (`%c`, `%s`, `%s: `,
`%s / %s`, `%2d:%02d` -- likely a clock/time display format), Japanese
hiragana/katakana text (`か な` / `カナ`), and internal technical labels
(`GripBottom`, `Horizontally`, `GripTop` -- paired with adjacent
floating-point constants, likely grip-orientation/IBIS calibration data).

String pool is bounded: before `0x11da5e100` is back in code/lookup-table
territory (JPEG-style quantization-table-shaped byte sequences); after
`0x11da5e700` it's the pointer table above, then zero padding.

## `DCW_FDLA` table: `0x11f9c0000`

Page-aligned (nothing mapped on the preceding page). Header has two
self-referential pointers (to `0x11f9c00e0` [empty] and `0x11f9c0450` [see
above]). Rest of the page is reserved zero space. Purpose not fully
understood; does not contain a name/symbol table.

## Write path validation

Confirmed OP 0x76 (write) works exactly as `gh7-unlocker`'s `usb.py`
defines it, using a harmless, fully-reversible round trip:

```
target: 0x11fbfbd60  (confirmed all-zero across 0x40 bytes beforehand)
before: 0x0000
write:  0xdead  -> read back 0xdead (MATCH)
write:  0x0000  -> read back 0x0000 (RESTORED OK)
```

Also validated a live code patch (branch-condition flip:
`cmp w0,#0xd; b.eq` -> `b.ne` at `0x11d7f5020`, i.e. halfword
`0x0620`->`0x0621`), applied and then cleanly restored. No observable
effect on the camera was reported, consistent with that parser code
running only once at boot.

## GH7 address reuse check

Read-only checks of several of `gh7-unlocker`'s own hardcoded constants,
directly on the GH6:

| GH7 constant         | address         | result on GH6                       |
|----------------------|-----------------|--------------------------------------|
| lens-signature anchor| `0x11DE142BC`   | unmapped (`0xFFFF...`)                |
| lens-signature anchor| `0x11DDF0750`   | unmapped (`0xFFFF...`)                |
| `D07P_BASE`           | `0x11D674000`   | unmapped (`0xFFFF...`)                |
| `CAVE_ENTRY`          | `0x11DDEE500`   | unmapped (`0xFFFF...`)                |
| `D03P_BASE`           | `0x11DA00000`   | **mapped**, real ARM64 code (but almost certainly a *different* function than whatever occupies this offset in the GH7 build -- no way to verify equivalence) |

Conclusion: none of GH7-unlocker's absolute patch addresses can be reused
on the GH6. They are byte offsets into one specific compiled GH7 FW 1.8
image, not platform-wide constants. Getting an equivalent GH6 patch for
any specific feature would require redoing that tool's original discovery
work from scratch, on the GH6's own firmware.

## Open threads / good next leads

- Trace callers of the curve-subdivision function (`0x11d7f91d0`) by some
  means other than brute-force `BL`-target scanning (impractical at the
  halfword-read-only, budget-capped pace used so far).
- Disassemble `0x11d7f7000`'s full extent (only partially explored).
- The BDF loader strongly implies there's an actual embedded `.bdf` font
  *file* (or equivalent glyph bitmap data) being parsed somewhere -- finding
  it would both (a) be a rich source of further readable strings and (b) be
  the most promising path to a visually-confirmable live patch (corrupt one
  glyph's bitmap, see a broken character on screen), if glyphs are
  re-rendered from that cache during normal operation rather than purely
  cached once at boot.
