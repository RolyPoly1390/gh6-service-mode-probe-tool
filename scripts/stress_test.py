#!/usr/bin/env python3
"""Read-only vendor-request budget stress test for GH6 service-mode USB.

Repeatedly issues OP 0x75 (DRAM halfword read) requests against a single,
already-known-safe address, counting how many succeed in a row before the
USB channel errors out (transient timeout / stall). Read-only the whole
time -- worst case is a timeout requiring a cable replug, same as we've
already hit during normal dumps.

Usage:
    termux-usb -r -e "python3 ~/stress_test.py <va_hex> [max_requests]" /dev/bus/usb/...

Example:
    python3 ~/stress_test.py 0x11d7f0000 5000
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
        lib.libusb_reset_device.argtypes = [ctypes.c_void_p]
        lib.libusb_reset_device.restype = ctypes.c_int
        lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_release_interface.restype = ctypes.c_int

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

    def recover(self):
        """Attempt in-process recovery after a transient failure, without a
        fresh termux-usb invocation (same fd/handle). Returns True if the
        interface was successfully reclaimed."""
        rc = self.lib.libusb_reset_device(self.handle)
        time.sleep(0.3)
        self.lib.libusb_release_interface(self.handle, 0)
        self.lib.libusb_detach_kernel_driver(self.handle, 0)
        rc2 = self.lib.libusb_claim_interface(self.handle, 0)
        self.ep_in = None  # renegotiate which bulk-in endpoint responds
        return rc2 == 0


def read16(link, va, gap_ms):
    rep = link.xfer(frame_op75(widx(va)), gap_ms=gap_ms)
    check_frame(rep, 0x08, 0x36)
    return rep[4] | (rep[5] << 8)


def main():
    fd = int(sys.argv[-1])
    args = sys.argv[1:-1]
    va = int(args[0], 16) if args else 0x11d7f0000
    max_requests = int(args[1]) if len(args) > 1 else 5000
    gap_ms = int(args[2]) if len(args) > 2 else 20
    max_recoveries = int(args[3]) if len(args) > 3 else 20

    print(f"Stress-testing read requests against 0x{va:x}, up to {max_requests} in a row, "
          f"gap_ms={gap_ms}, auto-recovering up to {max_recoveries} times on failure...")
    print("(read-only OP 0x75 the whole time)")

    link = Link(fd)
    t0 = time.time()
    count = 0
    recoveries = 0
    failures_since_last_report = 0
    while count < max_requests:
        try:
            read16(link, va, gap_ms)
            count += 1
            if count % 100 == 0:
                elapsed = time.time() - t0
                print(f"  {count} requests OK ({elapsed:.1f}s, {count/elapsed:.1f} req/s, "
                      f"{recoveries} recoveries so far)")
        except RuntimeError as e:
            elapsed = time.time() - t0
            if recoveries >= max_recoveries:
                print(f"\nGAVE UP after {count} successful requests, {recoveries} recoveries "
                      f"({elapsed:.2f}s, gap_ms={gap_ms}): {e}")
                print(f"COUNT={count} ELAPSED={elapsed:.2f} RECOVERIES={recoveries}")
                return
            print(f"  [failure at count={count}, {elapsed:.1f}s: {e} -- attempting in-process "
                  f"recovery, no termux-usb re-invocation]")
            ok = link.recover()
            recoveries += 1
            if not ok:
                print(f"  recover() reported failure (claim_interface didn't succeed) -- "
                      f"retrying anyway")
            time.sleep(0.2)

    elapsed = time.time() - t0
    print(f"\nCompleted all {count} requests ({elapsed:.1f}s, {count/elapsed:.1f} req/s overall), "
          f"using {recoveries} in-process recoveries along the way.")
    print(f"COUNT={count} ELAPSED={elapsed:.2f} RECOVERIES={recoveries}")


if __name__ == "__main__":
    main()
