#!/usr/bin/env python3
"""Read-only byte-pattern search over a VA range on GH6 service-mode USB.

Reads halfword-by-halfword (same transport as dump_bytes.py/dump_disasm.py),
capped at MAX_HALFWORDS per run, but only PRINTS where the given byte
pattern is found -- much less output than a full hex dump for scanning a
wide range.

Usage:
    termux-usb -r -e "python3 ~/search_bytes.py <start_hex> <length_hex> <pattern_hex>" /dev/bus/usb/...

Example (search for UTF-16LE "Setup" = 53 00 65 00 74 00 75 00 70 00):
    python3 ~/search_bytes.py 0x11da5c000 0x4000 530065007400750070
"""
import ctypes
import ctypes.util
import struct
import sys
import time

DRAM_BASE = 0x400000000
VA_TO_PA = 0x300000000
LIBUSB_OPTION_NO_DEVICE_DISCOVERY = 2
LIBUSB_ENDPOINT_OUT = 0x00
LIBUSB_REQUEST_TYPE_VENDOR = 0x40
CLASS_LEN = {0x08: 16, 0x01: 1030, 0x02: 32774, 0x03: 8198, 0x04: 4102, 0x05: 106, 0x10: 262}
MAX_HALFWORDS = 300


def widx(va):
    pa = va + VA_TO_PA
    assert pa % 2 == 0 and DRAM_BASE <= pa < DRAM_BASE + 0x100000000, "VA out of range"
    return (pa - DRAM_BASE) >> 1


def frame_op75(idx):
    b = bytearray(16)
    b[0], b[1], b[2], b[3] = 0x08, 0x00, 0xFF, 0x75
    struct.pack_into("<I", b, 4, idx & 0xFFFFFFFF)
    b[14] = sum(b[1:14]) & 0xFF
    return bytes(b)


def check_frame(rep, cls, op):
    n = CLASS_LEN[cls]
    if len(rep) != n:
        raise RuntimeError(f"short reply: {len(rep)} of {n}")
    if rep[0] != cls or rep[3] != op:
        raise RuntimeError(f"bad header {rep[:4].hex()}")
    if rep[n - 2] != (sum(rep[1:n - 2]) & 0xFF):
        raise RuntimeError("bad checksum")
    if rep[n - 1] != 0:
        raise RuntimeError(f"camera status 0x{rep[n-1]:02x}")


def load_libusb():
    for name in (ctypes.util.find_library("usb-1.0"), "libusb-1.0.so",
                 "/data/data/com.termux/files/usr/lib/libusb-1.0.so"):
        if not name:
            continue
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    raise SystemExit("could not load libusb-1.0")


class Link:
    def __init__(self, fd):
        self.lib = load_libusb()
        lib = self.lib
        lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        lib.libusb_init.restype = ctypes.c_int
        lib.libusb_set_option.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_set_option.restype = ctypes.c_int
        lib.libusb_wrap_sys_device.argtypes = [ctypes.c_void_p, ctypes.c_ssize_t, ctypes.POINTER(ctypes.c_void_p)]
        lib.libusb_wrap_sys_device.restype = ctypes.c_int
        lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_claim_interface.restype = ctypes.c_int
        lib.libusb_detach_kernel_driver.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_detach_kernel_driver.restype = ctypes.c_int
        lib.libusb_control_transfer.argtypes = [ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8,
                                                 ctypes.c_uint16, ctypes.c_uint16, ctypes.c_void_p,
                                                 ctypes.c_uint16, ctypes.c_uint]
        lib.libusb_control_transfer.restype = ctypes.c_int
        lib.libusb_bulk_transfer.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_void_p,
                                              ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_uint]
        lib.libusb_bulk_transfer.restype = ctypes.c_int
        lib.libusb_clear_halt.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]
        lib.libusb_clear_halt.restype = ctypes.c_int
        lib.libusb_strerror.argtypes = [ctypes.c_int]
        lib.libusb_strerror.restype = ctypes.c_char_p

        lib.libusb_set_option(None, LIBUSB_OPTION_NO_DEVICE_DISCOVERY)
        ctx = ctypes.c_void_p()
        rc = lib.libusb_init(ctypes.byref(ctx))
        if rc != 0:
            raise SystemExit(f"libusb_init failed: {rc}")
        self.ctx = ctx
        handle = ctypes.c_void_p()
        rc = lib.libusb_wrap_sys_device(ctx, ctypes.c_ssize_t(fd), ctypes.byref(handle))
        if rc != 0 or not handle:
            raise SystemExit(f"wrap_sys_device failed: {rc}")
        self.handle = handle
        lib.libusb_detach_kernel_driver(handle, 0)
        rc = lib.libusb_claim_interface(handle, 0)
        if rc != 0:
            raise SystemExit(f"claim_interface failed: {rc}")
        self.ep_in = None
        self.ep_out = 0x01
        self.timeout_ms = 1500

    def ctl(self, index):
        rc = self.lib.libusb_control_transfer(
            self.handle, LIBUSB_REQUEST_TYPE_VENDOR | LIBUSB_ENDPOINT_OUT,
            0, 0, index, None, 0, self.timeout_ms)
        if rc < 0:
            raise RuntimeError(f"ctl({index}) failed: {rc}")

    def bulk_out(self, data):
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        xfer = ctypes.c_int(0)
        rc = self.lib.libusb_bulk_transfer(self.handle, self.ep_out, buf, len(data),
                                            ctypes.byref(xfer), self.timeout_ms)
        if rc != 0 or xfer.value != len(data):
            raise RuntimeError(f"bulk_out failed: {rc}")

    def bulk_in(self, ep, length):
        buf = (ctypes.c_ubyte * length)()
        xfer = ctypes.c_int(0)
        rc = self.lib.libusb_bulk_transfer(self.handle, ep, buf, length,
                                            ctypes.byref(xfer), self.timeout_ms)
        if rc != 0:
            raise RuntimeError(f"bulk_in failed: {rc}")
        return bytes(buf[:xfer.value])

    def xfer(self, frame, gap_ms=20):
        self.ctl(0)
        self.bulk_out(frame)
        time.sleep(gap_ms / 1000.0)
        self.ctl(1)
        if self.ep_in is None:
            for cand in (0x81, 0x82):
                try:
                    t = self.bulk_in(cand, 1)
                    self.ep_in = cand
                    break
                except RuntimeError:
                    self.lib.libusb_clear_halt(self.handle, cand)
            else:
                raise RuntimeError("no reply on 0x81/0x82")
        else:
            t = self.bulk_in(self.ep_in, 1)
        cls = t[0]
        rlen = CLASS_LEN[cls]
        self.ctl(1)
        return self.bulk_in(self.ep_in, rlen)


def read16(link, va):
    rep = link.xfer(frame_op75(widx(va)), gap_ms=20)
    check_frame(rep, 0x08, 0x36)
    return rep[4] | (rep[5] << 8)


def main():
    if len(sys.argv) < 5:
        raise SystemExit(__doc__)
    fd = int(sys.argv[-1])
    start = int(sys.argv[1], 16)
    length = int(sys.argv[2], 16)
    pattern = bytes.fromhex(sys.argv[3])

    n_halfwords = min((length + 1) // 2, MAX_HALFWORDS)
    actual_len = n_halfwords * 2
    print(f"Searching {actual_len:#x} bytes from {start:#x} for pattern {pattern.hex()} "
          f"({len(pattern)} bytes)...")

    link = Link(fd)
    buf = bytearray()
    addr = start
    for i in range(n_halfwords):
        try:
            val = read16(link, addr)
        except RuntimeError as e:
            print(f"Stopped early at {addr:#x} ({e}). Resume with start={addr:#x}")
            break
        buf += struct.pack("<H", val)
        addr += 2
    else:
        print(f"Completed full read through {addr:#x}.")

    found = []
    idx = 0
    while True:
        idx = buf.find(pattern, idx)
        if idx == -1:
            break
        found.append(start + idx)
        idx += 1

    if found:
        print(f"MATCH at: {', '.join(hex(a) for a in found)}")
    else:
        print("No match in this range.")
    print(f"Next unsearched address (if continuing): {addr:#x}")


if __name__ == "__main__":
    main()
