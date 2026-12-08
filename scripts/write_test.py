#!/usr/bin/env python3
"""Minimal read/WRITE test for Panasonic service-mode USB (GH6), Termux fd path.

SAFETY DESIGN:
  - Targets ONLY 0x11fbfbd60 (VA), a location already confirmed all-zero
    across 0x40 bytes in a prior read-only dump, and not part of any
    executing code or populated structure found so far.
  - Sequence: read current value -> write test pattern 0xDEAD -> read back
    to confirm -> write original value back (0x0000) -> read back to
    confirm restoration. Net effect on camera state: none (restored).
  - Uses OP 0x76 (volatile DRAM write) exactly as defined in the original
    gh7-unlocker usb.py (frame_op76 / class 0x08 op 0x01 ACK).
  - DRAM is volatile; even if something here were later found to be used,
    a power cycle reloads firmware from flash.

Usage:
    termux-usb -r -e "python3 ~/write_test.py" /dev/bus/usb/001/004
"""
import ctypes
import ctypes.util
import struct
import sys
import time

VA = 0x11FBFBD60
DRAM_BASE = 0x400000000
VA_TO_PA = 0x300000000

LIBUSB_OPTION_NO_DEVICE_DISCOVERY = 2
LIBUSB_ENDPOINT_OUT = 0x00
LIBUSB_REQUEST_TYPE_VENDOR = 0x40

CLASS_LEN = {0x08: 16, 0x01: 1030, 0x02: 32774, 0x03: 8198, 0x04: 4102, 0x05: 106, 0x10: 262}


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


def frame_op76(idx, val16):
    b = bytearray(16)
    b[0], b[1], b[2], b[3] = 0x08, 0x00, 0xFF, 0x76
    struct.pack_into("<I", b, 4, idx & 0xFFFFFFFF)
    struct.pack_into("<H", b, 8, val16 & 0xFFFF)
    b[15] = sum(b[1:15]) & 0xFF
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
        raise RuntimeError(f"camera status 0x{rep[n - 1]:02x}")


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


def write16(link, va, val):
    rep = link.xfer(frame_op76(widx(va), val), gap_ms=12)
    check_frame(rep, 0x08, 0x01)
    ack = rep[4] | (rep[5] << 8)
    if ack != 0:
        raise RuntimeError(f"OP76 NAK val=0x{ack:04x}")
    time.sleep(0.005)


def main():
    if len(sys.argv) < 2:
        raise SystemExit("run via termux-usb -r -e, which appends the fd")
    fd = int(sys.argv[1])
    link = Link(fd)

    print(f"Target VA: 0x{VA:x}")
    before = read16(link, VA)
    print(f"1) current value: 0x{before:04x}")

    test_pattern = 0xDEAD
    print(f"2) writing test pattern 0x{test_pattern:04x} ...")
    write16(link, VA, test_pattern)

    confirm = read16(link, VA)
    print(f"3) read back: 0x{confirm:04x}  ->  {'MATCH' if confirm == test_pattern else 'MISMATCH'}")

    print(f"4) restoring original value 0x{before:04x} ...")
    write16(link, VA, before)

    restored = read16(link, VA)
    print(f"5) read back after restore: 0x{restored:04x}  ->  {'RESTORED OK' if restored == before else 'RESTORE FAILED'}")


if __name__ == "__main__":
    main()
