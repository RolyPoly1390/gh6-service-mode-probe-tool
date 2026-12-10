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

## BDF keyword-to-code lookup table: `0x11fb6db38`

The font loader's tokenizer (`0x11d7f30a0`) resolves each BDF keyword to a
numeric type code via binary search over an 18-entry table (pointer stored
at `0x11d7f3160`), keyed by `(length, first-4-bytes-as-big-endian-u32)`.
Full decoded table (`ptr` = address of the keyword string itself):

| keyword            | length | code (hex) |
|---------------------|--------|------|
| COMMENT             | 7      | 0x1  |
| CONTENTVERSION      | 14     | 0x2  |
| FONT                | 4      | 0x3  |
| SIZE                | 4      | 0x4  |
| FONTBOUNDINGBOX     | 15     | 0x5  |
| METRICSSET          | 10     | 0x6  |
| SWIDTH              | 6      | 0x7  |
| DWIDTH              | 6      | 0x8  |
| SWIDTH1             | 7      | 0x9  |
| DWIDTH1             | 7      | 0xa  |
| VVECTOR             | 7      | 0xb  |
| STARTPROPERTIES     | 15     | 0xc  |
| ENDPROPERTIES       | 13     | 0xd  |
| CHARS               | 5      | 0xe  |
| ENDFONT             | 7      | 0xf  |
| (STARTCHAR, special-cased, see below) | 9 | 0x10 |
| ENCODING            | 8      | 0x11 |
| (length-3 special case, keyword unknown) | 3 | 0x12 |
| BITMAP              | 6      | 0x13 |
| (not-found/error, from `0x11d7f30a0`) | -- | 0x14 |
| ENDCHAR             | 7      | 0x15 |

`STARTCHAR` and the length-3 case are intercepted by special-case checks in
`0x11d7f30a0` itself (`STARTCHAR` detected by testing for `'C'` at index 5
of a 9-byte token) rather than going through the table, since `BITMAP`,
`STARTCHAR`, `ENDCHAR`, `ENDFONT` all need special multi-line handling that
a simple "one value on this line" keyword doesn't.

## STARTCHAR / BITMAP handling (the actual glyph-decode pipeline)

- **`STARTCHAR`'s handler**: `0x11d7f3b80`-`0x11d7f3c14`. Copies the glyph
  name (capped at 14 chars) into a local buffer, zero-pads it via a libc
  `memset` call (see below), and returns.
- **`BITMAP`'s handling**: NOT in the generic per-line dispatcher
  (`0x11d7f3170`) at all -- it's intercepted by the *outer* line-reading
  loop (`0x11d7f5140`), which special-cases codes `0x13` (BITMAP), `0x14`,
  `0x15` (ENDCHAR), `0xf` (ENDFONT) before ever calling the generic
  dispatcher. BITMAP's case jumps to `0x11d7f5244`, which sets up a row
  counter/pointer and jumps back into the line-reading loop body.
- **Hex-row decoder**: `0x11d7f53a0`-`0x11d7f552c`ish. For each of
  `height` (`*(glyph+0x26)`) rows: reads one CR-terminated line of ASCII
  hex digits, decodes each hex-digit pair into a byte (`sub #0x30` for
  `0-9`, `and #0xf; add #9` for `a-f`/`A-F`, selected via `cmp #0x3f`),
  and writes the decoded byte to `[x2 + row*stride + col]` (`x2` = this
  function's 3rd argument -- the actual pixel-row destination buffer).
- **libc functions found**: `0x11d80f360` = `memset`, `0x11d80f420` =
  `memmove`, `0x11d80f4e0` = `strlen`, `0x11d80f510` = a substring/memmem-
  style comparator. The firmware embeds a standard libc.

### Tracing the destination buffer (`x2` above)

Traced one level up: the hex-row-decoder is called from `0x11d7f55c0`,
which is in turn called from a larger function at `0x11d7f5670` (240-byte
stack frame, the biggest we've seen) that holds what looks like **a large
UI/display context struct**, reached via a pointer threaded through
several levels of register plumbing (`x21`, with fields referenced at
offsets up to `+0x2bd8`, i.e. the struct is at least ~11KB). Within that:

- `*(x21+0x68)` is an indirect **callback function pointer**
  (`blr x9` where `x9 = *(x21+0x68)`) -- looks like a generic
  "draw/blit" callback, called with several coordinate-looking arguments.
- The actual pixel buffer (`x2`/`x28` in the decoder call) comes from a
  **per-glyph cache entry** with a capacity field (`+0x10`) and a
  **separately allocated** data pointer (`+0x18`) -- i.e. this is a real
  dynamic glyph cache (allocate-on-demand, not one fixed static bitmap
  table), reached through a chain like
  `*(*(*(x21+0x1d8 or similar)+0x30)+0x50)+0x18` (exact chain not fully
  pinned down).

**Conclusion:** there is no single fixed address holding "the font
bitmaps" -- glyphs are rendered and cached dynamically per-character. A
"corrupt one glyph, see it glitch on screen" patch would need the buffer
address *at the moment a specific known glyph is on screen*, not a
cold/static address -- i.e. it would need to be read live while the
camera is showing that character, not patched once and left alone.

This specific call chain (font-cache rendering) does **not** appear to
connect to the menu item/label system -- it's generic text-rendering
machinery used by many UI elements, not something that reveals how menu
entries themselves are listed.

## Hunting for "Setup" (or other known on-screen text) live

No static/cold scan (see earlier sections) has found literal UI label
strings like "Setup". The next approach tried: a "trigger-and-catch"
search -- with a known menu actually displayed on the camera's screen,
search a bounded neighborhood (starting with the known-live string pool
near `0x11da5e000`, since UI resources tend to cluster) for the literal
UTF-16LE bytes of the displayed text, using `scripts/search_bytes.py`
(reports only matches, not full hex dumps, since blind-searching a wide
range byte-by-byte produces too much output to read line by line).
Status: in progress as of this writing, no confirmed hit yet.

## Live code-patch test #2 (non-boot-only function)

Unlike the first live-code patch test (`0x11d7f5020`, inside the BDF
tokenizer, which only runs once at boot and so showed no observable
effect by construction), this one targeted a branch inside
`0x11d7f5670` -- the larger glyph-rendering function described above,
which is on the live text-draw path (called whenever glyphs are
rendered, not just at boot).

- **Target**: `0x11d7f56f4`, `cbnz w2, #0x11d7f5754` -- looks like a
  cache-hit/fast-path check feeding off the per-character lookup table
  at `[x28+0x30]` (see disassembly above: `x21 = *(x0)`, i.e. the big
  UI-context pointer is loaded from this function's own first argument,
  not a fixed global -- so it's **not** reachable from a static anchor
  address without also finding this function's caller, which would need
  the same brute-force BL-scan we've already ruled out as impractical
  elsewhere).
- **Raw bytes** at `0x11d7f56f0`: `22 d8 60 b8 02 03 00 35`. The CBNZ
  opcode's top byte (`0x35`) sits in the halfword at `0x11d7f56f6`
  (value `0x3500`). CBZ's equivalent top byte is `0x34` -- same
  single-bit-flip technique as the first patch test.
- **Patch applied**: `0x11d7f56f6`: `0x3500` -> `0x3400` (CBNZ -> CBZ,
  inverting this branch's condition). Confirmed MATCH on write and on
  read-back.
- **Observed**: no visible on-screen difference while navigating menus
  afterward.
- **Restored**: `0x11d7f56f6`: `0x3400` -> `0x3500`. Confirmed MATCH.
- **Interpretation**: a clean negative result, not a failed patch --
  the write/read-back round-trip confirmed the flip took. Most likely
  this specific branch only matters for a code path (e.g. a particular
  cache-miss case, or a glyph/character range) that wasn't actually
  exercised by whatever was on screen during the test. Doesn't rule out
  this function as a future target; just rules out this one condition
  as a quick win.

A second flip was tried right next to it, same methodology:

- **Target**: `0x11d7f56e8`, `cbz w0, #0x11d7f56f8` (the lookup-table
  null-check immediately feeding the branch above). Raw bytes `80 00 00
  34`; top opcode byte `0x34` (CBZ) sits in the halfword at
  `0x11d7f56ea` (value `0x3400`).
- **Patch applied**: `0x11d7f56ea`: `0x3400` -> `0x3500` (CBZ -> CBNZ).
  Confirmed MATCH on write and read-back.
- **Observed**: again, no visible on-screen difference.
- **Restored**: `0x11d7f56ea`: `0x3500` -> `0x3400`. Confirmed MATCH.
- **Interpretation**: two clean patch/restore cycles on adjacent
  branches in this same function, neither producing a visible effect.
  Both write/read-back round trips confirmed cleanly, so the negative
  result is real, not a tooling failure. This small lookup (indexed by
  a byte derived from the character code, `[x28+0x30]`) is most
  plausibly some kind of font/variant/glyph-table selection check that
  doesn't change anything visible for the character set actually
  exercised during these tests -- rather than keep blindly flipping
  adjacent branches here, the better next step is to target something
  with a more *direct*, structurally-guaranteed visual effect (e.g. the
  hex-digit decode arithmetic itself, in the BITMAP row decoder at
  `0x11d7f53a0`-ish, which every freshly-decoded glyph's pixel bytes
  pass through -- though note that only affects characters not already
  sitting in the dynamic glyph cache, so it would need a character the
  camera hasn't rendered yet to actually show an effect).

## USB channel reliability (per-attach ceiling, recovery, tooling)

A session was spent characterizing the service-mode USB channel's
reliability rather than hunting new addresses, prompted by wanting
something stable enough to run unattended. Summary (full numbers and
reasoning in `README.md`'s Safety section):

- The per-attach request ceiling is **variable**, not a fixed count or a
  fixed elapsed time -- looks like a rate/duty-cycle throttle with
  substantial extra randomness on top (likely the camera's own
  background firmware activity).
- Two distinct failure modes exist: (1) quick transient blips, which
  either a fresh `termux-usb` invocation or an in-process
  `libusb_reset_device()` + reclaim can clear immediately; and (2) a
  deeper stuck state (seen both after deliberate stress-testing and
  during completely ordinary searches) where *every* subsequent fresh
  invocation fails identically on its first real command, and only a
  physical cable replug clears it.
- `probe` is **not** a reliable health check -- it never sends a real
  OP 0x75/0x76 frame, only confirms the interface claim succeeded. It
  reported success once right after a deep-stuck episode that turned
  out to still be unrecoverable for real reads. Use `read`/`dump` to
  verify recovery.
- Built `scripts/auto_run.py`: drives a big `dump` or `search_bytes.py`
  job to completion automatically, re-invoking with the reported resume
  address on a partial chunk, retrying a few times on a genuine stall
  before giving up with clear resume instructions. Validated across
  several real rounds against the GH6 -- correctly powers through
  ordinary transient failures unattended, and correctly recognizes and
  stops cleanly (rather than looping forever) when it hits the
  deeper stuck state requiring a physical replug.
- Doubled the per-run read cap from 300 to 600 halfwords (600 ->
  1200 bytes); held up fine in testing.

## Sibling-tool inspection: S5 Unlocker (WebUSB) -- block-read idea, and why we stopped

A public, unrelated tool ("S5 Unlocker" by Riley Deacon, a WebUSB page for
unlocking features on the original Panasonic Lumix DC-S5 firmware 2.9) was
inspected read-only in this session (its own JS source, not the camera).
Findings:

- It talks to the **exact same USB interface** as the GH6/GH7
  (`VID 0x04DA, PID 0x2370`), with the same overall 16-byte frame shape,
  checksum formula, and class-length table (`CLASS_LEN`) we've been using
  all along -- strong confirmation this is a shared service-mode protocol
  across Panasonic's whole camera line, not something GH7-unlocker
  invented standalone.
- Its unlock addresses are in a completely different address space
  (`0x8xxxxxxx`/`0x08xxxxxx`, 32-bit) than the GH6's `0x11dxxxxxxx` range --
  consistent with the S5 being an older/different SoC generation. As
  expected, none of it transfers directly.
- It implements a **block-read command** (class `0x01`, reads 1024 bytes
  in one USB round trip, versus the 2 bytes per round trip we get from
  `0x75`) -- a ~500x reduction in round trips if the GH6 supports an
  equivalent. This looked like a very promising efficiency win given
  everything we've learned this session about per-attach budgets and
  replug friction.
- **We tried it, and it went badly enough that we won't try this way
  again.** The S5's opcode for this (`0x5C`) and several plausible
  neighbors of the GH6's own confirmed opcodes were tried read-only
  (same frame shape, no write semantics intended) against a known-good
  address. The very first guess caused the GH6 to **power itself off and
  drop out of service mode entirely** -- not a clean "invalid command"
  error like we'd hoped, and a more disruptive failure mode than anything
  else we'd seen (USB timeouts, stuck channels, etc. all recovered
  without the camera itself powering down). The camera was unaffected
  after being turned back on and re-entering service mode (confirmed via
  a normal `0x75` read), consistent with everything here being
  volatile-DRAM-only -- but this is a clear signal that **opcodes on this
  protocol are not safe to probe by guessing**, even when the frame
  you're sending superficially looks read-only. A wrong guess can
  apparently map to something that forces a shutdown, and we have no way
  to know whether a different wrong guess could do something worse.
  **Do not guess unconfirmed opcodes against the camera again** -- only
  use opcodes verified either through our own careful testing history
  (`0x75`/`0x76`) or found in another tool's source *for this exact
  model*.

## Open threads / good next leads

- Trace callers of the curve-subdivision function (`0x11d7f91d0`) by some
  means other than brute-force `BL`-target scanning (impractical at the
  halfword-read-only, budget-capped pace used so far).
- Disassemble `0x11d7f7000`'s full extent (only partially explored).
- Finish pinning down the per-glyph cache-entry pointer chain under the
  large UI context struct at `x21` (see above) -- would let a live glyph
  bitmap actually be located and corrupted for a visual test, if read at
  the right moment.
- **Menu system (current goal: add a custom "Patches" menu entry).** No
  address/lead found yet for how menu items/labels are stored or
  rendered -- this is a fresh, unexplored subsystem, distinct from the BDF
  font-rendering engine above (which draws glyphs generically but doesn't
  reveal menu structure). Current approach: "trigger-and-catch" --
  display a known menu on the camera's screen, then search nearby DRAM for
  the literal on-screen text using `scripts/search_bytes.py`. If/when a
  literal menu-label string or a surrounding item-table structure is
  found, the real sub-goals become: (a) find or repurpose an unused menu
  slot, (b) find a safe code cave to inject a handler, (c) get that
  handler to perform a DRAM write via the same OP 0x76 mechanism this
  toolkit already uses externally -- a substantially larger undertaking
  than anything completed so far, closer in scope to a full homebrew
  firmware-mod project.

## WebUSB HTML tool (`web/index.html`)

Added a self-contained browser-based alternative to the Termux CLI, at
`web/index.html`. It is a direct JS port of `gh6_explorer/usb.py`'s frame
building and checking (`frame_op75`, `frame_op76`, `check_frame`, `widx`,
`DRAM_BASE`/`VA_TO_PA`) using the WebUSB API, kept byte-for-byte identical
to the Python implementation on purpose. It implements only `OP 0x75`
(read) and `OP 0x76` (write, volatile) -- the same two opcodes used
everywhere else in this project -- and deliberately does **not** implement
any block-read or other opcode from the S5 Unlocker or elsewhere; see
"Sibling-tool inspection" above for why guessing opcodes against this
camera is off the table.

Endpoint discovery and the two-`prepare()`-calls-per-transfer handshake
(`controlTransferOut` with `request:0` before both the bulk write and
before each bulk read) mirror the pattern already validated in this
project's own Python `Link.xfer()`, and separately corroborated by reading
the S5 Unlocker's own WebUSB code, which uses the identical handshake
shape against the same VID:PID family -- good independent confirmation
this is a Panasonic-wide control-transfer convention, not something
GH6/GH7-specific.

## Bitrate-constant signatures added to `scan_signatures.py`

Added five little-endian 32-bit integer patterns for common video bitrates
to the signature list used by `scripts/scan_signatures.py` (and therefore
`scripts/auto_run.py sig`), as a new angle for finding video-mode
descriptor tables -- inspired by (but not copied from) the S5 Unlocker's
own descriptor-table architecture (`DS.DESC24_BASE` etc.), which stores
per-mode parameters as fixed-size struct entries:

| bitrate (bps) | hex           | LE32 bytes   |
|---------------|---------------|--------------|
| 72,000,000    | `0x044aa200`  | `00a24a04`   |
| 100,000,000   | `0x05f5e100`  | `00e1f505`   |
| 150,000,000   | `0x08f0d180`  | `80d1f008`   |
| 200,000,000   | `0x0bebc200`  | `00c2eb0b`   |
| 400,000,000   | `0x17d78400`  | `0084d717`   |

Not yet matched anywhere in the ranges scanned so far (the string-pool
neighborhood around `0x11da5c000`-`0x11da5df10`). No targeted "video mode
code" region has been located on the GH6 yet to scan next; the obvious
next step is a broader scan rather than assuming this neighborhood is the
right one.

## Revised understanding: the ceiling looks count-based, not time-based

Earlier characterization (see "USB channel reliability" above) described a
rate/duty-cycle throttle, on the theory that slower pacing survived
proportionally more requests. Further testing over the WebUSB tool
complicates that:

- The stall point landed around **~1024 successful halfword requests
  since connecting** (~2048 bytes) repeatedly, fairly consistently,
  across runs at both ~20ms and ~100ms inter-request pacing -- i.e.
  slowing down the pacing did not obviously move the ceiling higher by
  request count, which argues against a pure duty-cycle/rate explanation
  and toward a **per-session request-count ceiling** instead (or some
  mix of both; sample size here is still small).
- Once hit, waiting longer (tested up to 32s backoff between retries, and
  up to ~6 retries / over 2 minutes total) did **not** recover it. Only a
  physical cable replug followed by a fresh connect did.
- A silent reconnect (reopening the same USB device without a physical
  replug, which WebUSB allows for a previously-granted device) also did
  **not** reset whatever is being counted -- consistent with the counter
  living on the camera side, not in anything host/session-local that a
  mere USB re-enumeration would clear.

Practical upshot, implemented in `web/index.html`: track a running count
of successful requests since the last real connect, warn as it
approaches ~900-1000, and once a stall happens past that point, skip the
long exponential backoff entirely and tell the user directly to replug
rather than grinding through retries that the evidence says won't help.

## Service mode confirmed visually via the Setup menu

Independent of the USB opcode behavior, entering service mode (power off,
hold Playback + AF ON while powering back on) was confirmed visually on
this GH6 by comparing the on-screen Setup ("wrench") menu's last page in
normal mode vs. after the entry sequence:

- **Normal mode**: a single "Others" page, ending at Firmware Version --
  Clock Set, Time Zone, System Frequency, Pixel Refresh, Sensor Cleaning,
  Language, Firmware Version. No second page, and no "Regis. at CLUB
  Panasonic" entry.
- **Service mode**: the first page (now labeled "Others 1") gains one
  item not present in normal mode -- "Regis. at CLUB Panasonic" -- and a
  new **"Others 2"** page appears with six further entries not present in
  normal mode at all: Approved Regulations, ROM BACKUP, Language Change,
  SCREEN CAPTURE, VERSION INFO DISP, ERR CODE DISP (the last three shown
  as OFF toggles).

This gives a camera-menu-level confirmation of service mode that's
independent of the USB protocol work -- useful as a sanity check before
connecting, and a signal other GH6 owners without a USB rig can use to
verify the entry sequence works on their unit. ROM BACKUP in particular
may be worth investigating separately as a menu-driven firmware dump
path (likely writes to the SD card rather than being interceptable over
USB), and SCREEN CAPTURE (if togglable) may allow grabbing the on-screen
display without any USB tooling at all.

## GH7 "5.1K" video-mode mod -- why it doesn't carry over directly

Looked at `gh7-unlocker`'s `video_modes.py` to see whether its "5.1K 3:2"
/ "5.4K 16:9" mod points to anything reusable on the GH6. It doesn't
unlock a genuinely new sensor resolution; it **repurposes an
already-present-but-hidden GH7 MOV Rec Quality QID slot**
(`0x0138`-`0x013D`) by overwriting a small tuple at a `d01p_va` address
(bitrate index, codec index, bitrate value, bit-depth flag, and an
internal "target" mode ID that already exists elsewhere in GH7
firmware, e.g. retargeting mode `1104` to mode `1271`), then swapping
the on-screen UTF-16LE label string (e.g. `5952x3968(3:2),29.97p` ->
`5088x3392(3:2),59.94p`) to match. The `5088x3392` number itself is a
GH7 sensor crop specific to that chip's readout -- it isn't a value we
have any reason to expect the GH6 to share, since the GH6 has a
different sensor, a different compiled firmware image (its GH7
signature addresses already read back unmapped here -- see "GH7 address
reuse check" above), and already exposes its own different native crops
in stock firmware.

What's actually reusable is the **technique**, not the value: GH7's mod
works because someone found a hidden/unused QID slot and an existing
internal mode ID to repoint it at. Finding the GH6's own version of
that (its own MOV Rec-Quality QID/string table, and any slots unused in
the stock menu) would be a new, GH6-specific structural hunt -- not yet
attempted, and likely similar in character (slow, blind, replug-heavy)
to the bitrate/file-signature/shots-counter searches above.

As a near-zero-cost sanity check (multi-pattern search costs nothing
extra per additional pattern), added the literal GH7 strings
(`5.1K`, `5088x3392`, `5088x3392(3:2)`, and the bracket-wrapped UI
variant, in both ASCII and UTF-16LE) as a preset group in
`web/index.html` -- worth running once during an otherwise-planned
search pass, but not expected to match given the above.

Ran it: no match in `0x11da5c000`-`0x11da5cfa6` (~3.3KB covered before
the channel stalled), as expected.

### Ceiling re-estimate: one run reached ~2004 requests, not ~1024

That same run is also a useful data point against the "~1024-request
ceiling" estimate above: it reached **2004 successful requests since
connecting** before stalling, roughly double the earlier estimate from
a small number of samples. Doesn't overturn the earlier count-vs-time
conclusion (still recovered only after a real stall + reconnect, not
by waiting), but does suggest the actual ceiling is noisier/higher
than one early batch of runs suggested -- treat "~1024" as a rough
early-warning threshold the tool uses to start flagging risk, not a
precise number. Left the web tool's `APPROACHING_CEILING_WARNING_AT`/
`ESTIMATED_CEILING` constants as-is for now (a premature warning is far
cheaper than an unexplained stall), but this is worth more samples
before tightening the estimate either way.
