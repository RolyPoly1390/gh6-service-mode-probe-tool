#!/usr/bin/env python3
"""Read-only multi-signature file-magic scan over a VA range on GH6
service-mode USB. Same transport/budget-cap approach as search_bytes.py,
but checks a list of common file-format magic byte sequences instead of
one specific pattern -- for spotting an embedded image/archive/etc.
sitting in DRAM rather than hunting one known string.

Usage:
    termux-usb -r -e "python3 ~/scan_signatures.py <start_hex> <length_hex>" /dev/bus/usb/...

Example:
    python3 ~/scan_signatures.py 0x11da5c000 0x4000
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
MAX_HALFWORDS = 600

# (name, signature bytes). Order matters only for reporting; all are checked
# against every position. Keep signatures reasonably specific to avoid noise.
SIGNATURES = [
    ("JPEG (JFIF)",   bytes.fromhex("ffd8ffe0")),
    ("JPEG (Exif)",   bytes.fromhex("ffd8ffe1")),
    ("JPEG (generic)", bytes.fromhex("ffd8ffdb")),
    ("PNG",           bytes.fromhex("89504e470d0a1a0a")),
    ("GIF87a",        b"GIF87a"),
    ("GIF89a",        b"GIF89a"),
    ("ZIP",           bytes.fromhex("504b0304")),
    ("BMP",           b"BM"),
    ("TIFF (LE)",     bytes.fromhex("49492a00")),
    ("TIFF (BE)",     bytes.fromhex("4d4d002a")),
    ("ELF",           bytes.fromhex("7f454c46")),
    ("RIFF (WAV/AVI)", b"RIFF"),
    ("GZIP",          bytes.fromhex("1f8b08")),
    ("BDF font",      b"STARTFONT"),
    # Common video bitrate constants, as little-endian 32-bit integers --
    # a plausible marker for a video-mode descriptor table (seen in the
    # S5 Unlocker's own descriptor-table patches, different camera/SoC
    # but a similar design is plausible on the GH6 too).
    ("bitrate 72M",   bytes.fromhex("00a24a04")),
    ("bitrate 100M",  bytes.fromhex("00e1f505")),
    ("bitrate 150M",  bytes.fromhex("80d1f008")),
    ("bitrate 200M",  bytes.fromhex("00c2eb0b")),
    ("bitrate 400M",  bytes.fromhex("0084d717")),
]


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
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    fd = int(sys.argv[-1])
    start = int(sys.argv[1], 16)
    length = int(sys.argv[2], 16)

    n_halfwords = min((length + 1) // 2, MAX_HALFWORDS)
    actual_len = n_halfwords * 2
    print(f"Scanning {actual_len:#x} bytes from {start:#x} for {len(SIGNATURES)} known "
          f"file signatures...")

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
    for name, pattern in SIGNATURES:
        idx = 0
        while True:
            idx = buf.find(pattern, idx)
            if idx == -1:
                break
            found.append((start + idx, name))
            idx += 1

    if found:
        found.sort()
        for a, name in found:
            print(f"MATCH [{name}] at: {a:#x}")
    else:
        print("No known file signatures found in this range.")
    print(f"Next unsearched address (if continuing): {addr:#x}")


if __name__ == "__main__":
    main()
