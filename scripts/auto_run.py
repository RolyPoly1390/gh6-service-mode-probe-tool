#!/usr/bin/env python3
"""Auto-resuming driver for dump / search_bytes, so a big job completes
without you manually re-typing the resume command each time it stops.

Runs entirely OUTSIDE termux-usb (it shells out to run.sh / gh6-run.sh,
which handle device auto-discovery and the termux-usb invocation
themselves, once per chunk). On each failure or partial chunk, it parses
the resume point out of the tool's own output and re-invokes automatically
-- this is exactly the manual "run it again, no replug needed" pattern
we've already confirmed works, just automated.

Usage:
    python3 auto_run.py dump <start_hex> <total_len_hex> [chunk_hex]
    python3 auto_run.py search <start_hex> <total_len_hex> <pattern_hex> [chunk_hex]
    python3 auto_run.py sig <start_hex> <total_len_hex> [chunk_hex]

chunk_hex is optional and defaults to 0x100 (256 bytes) per underlying
call -- smaller than our per-run cap on purpose, so a stall costs less to
retry and (per observation) seems less likely to trigger the deeper
stuck state in the first place. Pass a larger value (e.g. 0x4b0, our
600-halfword per-run cap) for fewer, bigger round trips if the channel
is behaving well.

Examples:
    python3 auto_run.py dump 0x11d7f0000 0x2000
    python3 auto_run.py search 0x11da5c000 0x8000 530065007400750070
    python3 auto_run.py sig 0x11da5c000 0x8000
    python3 auto_run.py sig 0x11da5c000 0x8000 0x80

Run this directly with python3 -- NOT through termux-usb (it invokes
termux-usb itself, once per chunk, via run.sh/gh6-run.sh in the same
directory).
"""
import re
import subprocess
import sys
import time

MAX_ITERS = 300
SLEEP_BETWEEN_S = 1.0
DEFAULT_CHUNK_LEN = 0x100  # bytes per underlying call; small on purpose, see docstring

DUMP_RESUME_RE = re.compile(r"Resume with: dump (0x[0-9a-fA-F]+) (0x[0-9a-fA-F]+)")
SEARCH_NEXT_RE = re.compile(r"Next unsearched address \(if continuing\): (0x[0-9a-fA-F]+)")
MATCH_RE = re.compile(r"MATCH at: (.+)")
SIG_MATCH_RE = re.compile(r"MATCH \[(.+?)\] at: (0x[0-9a-fA-F]+)")


def run_cmd(argv):
    print(f"$ {' '.join(argv)}")
    proc = subprocess.run(argv, capture_output=True, text=True)
    out = proc.stdout + proc.stderr
    print(out)
    return out


def auto_dump(start, total_len, chunk_len=DEFAULT_CHUNK_LEN):
    import os
    script_dir = os.path.dirname(os.path.abspath(__file__))
    addr = start
    remaining = total_len
    iters = 0
    stall_retries = 0
    MAX_STALL_RETRIES = 5
    while remaining > 0 and iters < MAX_ITERS:
        iters += 1
        length = min(remaining, chunk_len)
        out = run_cmd(["bash", os.path.join(script_dir, "gh6-run.sh"), "dump",
                        hex(addr), hex(length)])
        m = DUMP_RESUME_RE.search(out)
        if m:
            new_addr = int(m.group(1), 16)
            consumed = new_addr - addr
            if consumed <= 0:
                stall_retries += 1
                if stall_retries > MAX_STALL_RETRIES:
                    print(f"  -> no progress after {MAX_STALL_RETRIES} retries at the same "
                          f"address, stopping")
                    break
                print(f"  -> no progress this attempt (likely a fresh-invocation hiccup), "
                      f"retrying same chunk ({stall_retries}/{MAX_STALL_RETRIES})")
                time.sleep(SLEEP_BETWEEN_S)
                continue
            stall_retries = 0
            addr = new_addr
            remaining -= consumed
            print(f"  -> partial chunk, resuming from {hex(addr)}, "
                  f"{hex(remaining)} bytes left, {iters}/{MAX_ITERS} iterations used")
        else:
            # assume the chunk fully completed
            stall_retries = 0
            addr += length
            remaining -= length
            print(f"  -> chunk complete, {hex(remaining)} bytes left")
        time.sleep(SLEEP_BETWEEN_S)

    if remaining <= 0:
        print(f"\nDONE: covered {hex(total_len)} bytes from {hex(start)} in {iters} iterations.")
    else:
        print(f"\nSTOPPED: hit the {MAX_ITERS}-iteration safety cap with {hex(remaining)} "
              f"bytes still remaining (next address: {hex(addr)}). Re-run with that as the "
              f"new start address and {hex(remaining)} as the length to keep going.")


def auto_search(start, total_len, pattern_hex, chunk_len=DEFAULT_CHUNK_LEN):
    import os
    script_dir = os.path.dirname(os.path.abspath(__file__))
    end = start + total_len
    addr = start
    all_matches = []
    iters = 0
    stall_retries = 0
    MAX_STALL_RETRIES = 5
    while addr < end and iters < MAX_ITERS:
        iters += 1
        remaining = end - addr
        length = min(remaining, chunk_len)
        out = run_cmd(["bash", os.path.join(script_dir, "run.sh"), "search_bytes.py",
                        hex(addr), hex(length), pattern_hex])
        for m in MATCH_RE.finditer(out):
            all_matches.append(m.group(1))
        nm = SEARCH_NEXT_RE.search(out)
        if nm:
            new_addr = int(nm.group(1), 16)
            if new_addr <= addr:
                stall_retries += 1
                if stall_retries > MAX_STALL_RETRIES:
                    print(f"  -> no progress after {MAX_STALL_RETRIES} retries at the same "
                          f"address, stopping")
                    break
                print(f"  -> no progress this attempt (likely a fresh-invocation hiccup), "
                      f"retrying same chunk ({stall_retries}/{MAX_STALL_RETRIES})")
                time.sleep(SLEEP_BETWEEN_S)
                continue
            stall_retries = 0
            addr = new_addr
            print(f"  -> continuing from {hex(addr)}, {iters}/{MAX_ITERS} iterations used")
        else:
            print("  -> no 'next address' line found in output, stopping (check for an error above)")
            break
        time.sleep(SLEEP_BETWEEN_S)

    print(f"\n=== Search complete: covered {hex(start)}..{hex(addr)} in {iters} iterations ===")
    if all_matches:
        print("Matches found:")
        for m in all_matches:
            print(f"  {m}")
    else:
        print("No matches found anywhere in the range searched.")
    if addr < end:
        remaining = end - addr
        print(f"\nNOTE: stopped before covering the full requested range -- "
              f"{hex(remaining)} bytes left (from {hex(addr)}). Re-run with that as the new "
              f"start and {hex(remaining)} as the length to keep going.")


def auto_scan_signatures(start, total_len, chunk_len=DEFAULT_CHUNK_LEN):
    import os
    script_dir = os.path.dirname(os.path.abspath(__file__))
    end = start + total_len
    addr = start
    all_matches = []
    iters = 0
    stall_retries = 0
    MAX_STALL_RETRIES = 5
    while addr < end and iters < MAX_ITERS:
        iters += 1
        remaining = end - addr
        length = min(remaining, chunk_len)
        out = run_cmd(["bash", os.path.join(script_dir, "run.sh"), "scan_signatures.py",
                        hex(addr), hex(length)])
        for m in SIG_MATCH_RE.finditer(out):
            all_matches.append((m.group(2), m.group(1)))
        nm = SEARCH_NEXT_RE.search(out)
        if nm:
            new_addr = int(nm.group(1), 16)
            if new_addr <= addr:
                stall_retries += 1
                if stall_retries > MAX_STALL_RETRIES:
                    print(f"  -> no progress after {MAX_STALL_RETRIES} retries at the same "
                          f"address, stopping")
                    break
                print(f"  -> no progress this attempt (likely a fresh-invocation hiccup), "
                      f"retrying same chunk ({stall_retries}/{MAX_STALL_RETRIES})")
                time.sleep(SLEEP_BETWEEN_S)
                continue
            stall_retries = 0
            addr = new_addr
            print(f"  -> continuing from {hex(addr)}, {iters}/{MAX_ITERS} iterations used")
        else:
            print("  -> no 'next address' line found in output, stopping (check for an error above)")
            break
        time.sleep(SLEEP_BETWEEN_S)

    print(f"\n=== Signature scan complete: covered {hex(start)}..{hex(addr)} in {iters} iterations ===")
    if all_matches:
        print("Signatures found:")
        for a, name in all_matches:
            print(f"  [{name}] at {a}")
    else:
        print("No known file signatures found anywhere in the range scanned.")
    if addr < end:
        remaining = end - addr
        print(f"\nNOTE: stopped before covering the full requested range -- "
              f"{hex(remaining)} bytes left (from {hex(addr)}). Re-run with that as the new "
              f"start and {hex(remaining)} as the length to keep going.")


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    mode = sys.argv[1]
    start = int(sys.argv[2], 16)
    total_len = int(sys.argv[3], 16)

    if mode == "dump":
        chunk_len = int(sys.argv[4], 16) if len(sys.argv) > 4 else DEFAULT_CHUNK_LEN
        auto_dump(start, total_len, chunk_len)
    elif mode == "search":
        if len(sys.argv) < 5:
            raise SystemExit("search mode needs a pattern_hex argument")
        chunk_len = int(sys.argv[5], 16) if len(sys.argv) > 5 else DEFAULT_CHUNK_LEN
        auto_search(start, total_len, sys.argv[4], chunk_len)
    elif mode == "sig":
        chunk_len = int(sys.argv[4], 16) if len(sys.argv) > 4 else DEFAULT_CHUNK_LEN
        auto_scan_signatures(start, total_len, chunk_len)
    else:
        raise SystemExit(f"unknown mode {mode!r}, expected 'dump', 'search', or 'sig'")


if __name__ == "__main__":
    main()
