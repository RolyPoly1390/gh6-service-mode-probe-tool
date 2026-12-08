#!/usr/bin/env python3
"""CLI for gh6-explorer.

On Android/Termux, invoke via termux-usb, which appends the open fd as the
LAST positional argument automatically:

    termux-usb -r -e "python3 -m gh6_explorer probe" /dev/bus/usb/001/004
    termux-usb -r -e "python3 -m gh6_explorer read 0x11d7f0000 0x40" /dev/bus/usb/001/004
    termux-usb -r -e "python3 -m gh6_explorer disasm 0x11d7f91d0" /dev/bus/usb/001/004
    termux-usb -r -e "python3 -m gh6_explorer write 0x11fbfbd60 0xdead --expect 0x0000" /dev/bus/usb/001/004

On desktop Linux/macOS with the camera already enumerable by libusb, omit
the trailing fd and it opens by VID:PID directly:

    sudo python3 -m gh6_explorer probe
"""
import argparse
import sys

from .usb import Link, read16, write16, read_bytes, widx, USBError, StatusError


def _open_link(fd_arg):
    """fd_arg is either an int fd (Termux) or None (desktop vid/pid open)."""
    return Link(fd=fd_arg)


def cmd_probe(link, args):
    # Device descriptor isn't exposed via this minimal ctypes surface; report
    # what we *can* confirm: that the claim+interface handshake succeeded.
    print("Interface claimed OK. Camera is responding to service-mode control transfers.")


def cmd_read(link, args):
    va = int(args.addr, 16)
    val = read16(link, va)
    print(f"0x{va:x}: 0x{val:04x}")


def cmd_dump(link, args):
    va = int(args.addr, 16)
    length = int(args.length, 16)
    print(f"Dumping 0x{length:x} bytes from 0x{va:x} (contiguous, read-only OP 0x75)\n")
    data, stopped_early, next_va = read_bytes(link, va, length)
    for off in range(0, len(data), 16):
        chunk = data[off:off + 16]
        hexs = " ".join(f"{b:02x}" for b in chunk)
        asci = "".join(chr(b) if 0x20 <= b < 0x7f else "." for b in chunk)
        print(f"  0x{va+off:x}: {hexs:<47}  {asci}")
    if stopped_early:
        print(f"\nStopped early (transient USB error). Resume with: dump 0x{next_va:x} <remaining_len>")


def cmd_disasm(link, args):
    try:
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    except ImportError:
        raise SystemExit("capstone not installed. Run: pip install capstone")
    va = int(args.addr, 16)
    length = int(args.length, 16) if args.length else 0x258
    print(f"Reading 0x{length:x} bytes from 0x{va:x} (contiguous, read-only OP 0x75)...")
    data, stopped_early, next_va = read_bytes(link, va, length)
    print(f"Got {len(data)} bytes. Disassembling as AArch64...\n")
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    for insn in md.disasm(data, va):
        print(f"  0x{insn.address:x}:  {insn.mnemonic:<7} {insn.op_str}")
    if stopped_early:
        aligned = next_va - (next_va % 4)
        print(f"\nStopped early (transient USB error). Resume with: disasm 0x{aligned:x}")


def cmd_write(link, args):
    va = int(args.addr, 16)
    new_val = int(args.value, 16)
    expect = int(args.expect, 16) if args.expect is not None else None

    current = read16(link, va)
    print(f"Target VA: 0x{va:x}")
    print(f"1) current value: 0x{current:04x}")

    if expect is not None and current != expect:
        print(f"ABORT: current value 0x{current:04x} != expected 0x{expect:04x}. Refusing to write.")
        return

    print(f"2) writing new value 0x{new_val:04x} ...")
    write16(link, va, new_val)

    confirm = read16(link, va)
    print(f"3) read back: 0x{confirm:04x}  ->  {'MATCH' if confirm == new_val else 'MISMATCH'}")


def cmd_widx(link_unused, args):
    va = int(args.addr, 16)
    print(f"widx(0x{va:x}) = 0x{widx(va):x}")


def build_parser():
    p = argparse.ArgumentParser(prog="gh6_explorer")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("probe", help="confirm the service-mode interface claims OK")
    sp.set_defaults(func=cmd_probe, needs_link=True)

    sp = sub.add_parser("read", help="read one 16-bit halfword")
    sp.add_argument("addr", help="virtual address, hex (e.g. 0x11d7f91d0)")
    sp.set_defaults(func=cmd_read, needs_link=True)

    sp = sub.add_parser("dump", help="hex+ASCII dump of a contiguous byte range")
    sp.add_argument("addr", help="start address, hex")
    sp.add_argument("length", help="length in bytes, hex")
    sp.set_defaults(func=cmd_dump, needs_link=True)

    sp = sub.add_parser("disasm", help="disassemble a contiguous range as AArch64 (needs capstone)")
    sp.add_argument("addr", help="start address, hex")
    sp.add_argument("length", nargs="?", default=None, help="length in bytes, hex (default 0x258)")
    sp.set_defaults(func=cmd_disasm, needs_link=True)

    sp = sub.add_parser("write", help="write one 16-bit halfword (volatile DRAM only, OP 0x76)")
    sp.add_argument("addr", help="virtual address, hex")
    sp.add_argument("value", help="new 16-bit value, hex")
    sp.add_argument("--expect", default=None, help="abort unless current value matches this, hex")
    sp.set_defaults(func=cmd_write, needs_link=True)

    sp = sub.add_parser("widx", help="print the computed halfword index for a VA (no device needed)")
    sp.add_argument("addr", help="virtual address, hex")
    sp.set_defaults(func=cmd_widx, needs_link=False)

    return p


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv

    # termux-usb appends the open fd as the final positional argument. We
    # detect this by checking whether the very last argv token is a bare
    # small integer (a fd), which none of our own arguments ever are.
    fd = None
    if argv and argv[-1].isdigit() and int(argv[-1]) < 4096:
        fd = int(argv[-1])
        argv = argv[:-1]

    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.needs_link:
        args.func(None, args)
        return

    try:
        link = _open_link(fd)
    except USBError as e:
        raise SystemExit(f"USB error opening device: {e}")

    try:
        args.func(link, args)
    except StatusError as e:
        print(f"Camera returned an error status: {e}", file=sys.stderr)
    except USBError as e:
        print(f"USB transport error (try unplugging/replugging the cable -- camera stays in "
              f"service mode -- then re-run): {e}", file=sys.stderr)
    finally:
        link.close()


if __name__ == "__main__":
    main()
