"""Pure-ctypes USB transport for Panasonic Lumix DC-GH6 service mode (04DA:2370).

Reimplements the same wire protocol used by gh7-unlocker's usb.py (frame
format, checksums, class/opcode scheme) from scratch, verified against a
real GH6 over many read-only sessions. No pip packages required beyond
libusb-1.0 itself.

Two ways to open the device:
  - fd=<int>   : wrap an already-open file descriptor (what Android/Termux's
                 `termux-usb -r -e "..." /dev/bus/usb/...` hands you as the
                 last positional argument). Required on Android because
                 normal libusb device *discovery* is blocked by the sandbox;
                 libusb_wrap_sys_device() bypasses discovery entirely.
  - fd=None    : normal libusb_open_device_with_vid_pid() lookup, for
                 desktop Linux/macOS where discovery works normally.
"""
import ctypes
import ctypes.util
import re
import struct
import sys
import time

PANASONIC_VID = 0x04DA
GH6_SERVICE_PID = 0x2370  # same PID as GH7's service-mode interface

DRAM_BASE = 0x400000000
VA_TO_PA = 0x300000000

LIBUSB_OPTION_NO_DEVICE_DISCOVERY = 2
LIBUSB_ENDPOINT_OUT = 0x00
LIBUSB_REQUEST_TYPE_VENDOR = 0x40
LIBUSB_ERROR_NO_DEVICE = -4

CLASS_LEN = {
    0x08: 16,
    0x01: 1030,
    0x02: 32774,
    0x03: 8198,
    0x04: 4102,
    0x05: 106,
    0x10: 262,
}

# Per-USB-attach request budget. The GH7 tool's own documentation notes the
# camera's service-mode USB channel tends to need a cable replug after
# roughly ~2000 vendor requests on one attach. We stay well under that per
# single script invocation.
MAX_HALFWORDS_PER_RUN = 300


class USBError(RuntimeError):
    pass


class ReplyError(USBError):
    pass


class StatusError(ReplyError):
    pass


def widx(va):
    """Translate a virtual address into the 32-bit halfword index OP 0x75/0x76 expect."""
    pa = va + VA_TO_PA
    if pa % 2 != 0 or not (DRAM_BASE <= pa < DRAM_BASE + 0x100000000):
        raise ValueError(f"VA {va:#x} (PA {pa:#x}) is outside the aligned DRAM window")
    return (pa - DRAM_BASE) >> 1


def frame_op75(idx):
    """16-byte OP 0x75 RAM-relative halfword READ frame."""
    b = bytearray(16)
    b[0], b[1], b[2], b[3] = 0x08, 0x00, 0xFF, 0x75
    struct.pack_into("<I", b, 4, idx & 0xFFFFFFFF)
    b[14] = sum(b[1:14]) & 0xFF
    return bytes(b)


def frame_op76(idx, val16):
    """16-byte OP 0x76 RAM-relative volatile-DRAM halfword WRITE frame."""
    b = bytearray(16)
    b[0], b[1], b[2], b[3] = 0x08, 0x00, 0xFF, 0x76
    struct.pack_into("<I", b, 4, idx & 0xFFFFFFFF)
    struct.pack_into("<H", b, 8, val16 & 0xFFFF)
    b[15] = sum(b[1:15]) & 0xFF
    return bytes(b)


def check_frame(rep, cls, op):
    n = CLASS_LEN[cls]
    if len(rep) != n:
        raise ReplyError(f"short reply: {len(rep)} of {n} bytes")
    if rep[0] != cls or rep[3] != op:
        raise ReplyError(f"unexpected reply header {rep[:4].hex()} (want {cls:02x} 00 FF {op:02x})")
    if rep[n - 2] != (sum(rep[1:n - 2]) & 0xFF):
        raise ReplyError(f"bad checksum (rx {rep[n-2]:02x}, calc {sum(rep[1:n-2]) & 0xFF:02x})")
    if rep[n - 1] != 0:
        raise StatusError(f"camera returned status 0x{rep[n-1]:02x}")


def _load_libusb():
    for name in (
        ctypes.util.find_library("usb-1.0"),
        "libusb-1.0.so",
        "libusb-1.0.so.0",
        "/data/data/com.termux/files/usr/lib/libusb-1.0.so",
        "/opt/homebrew/lib/libusb-1.0.dylib",
        "/usr/local/lib/libusb-1.0.dylib",
    ):
        if not name:
            continue
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    raise SystemExit(
        "ERROR: could not load libusb-1.0.\n"
        "  Termux:  pkg install libusb\n"
        "  Ubuntu:  sudo apt install libusb-1.0-0\n"
        "  macOS:   brew install libusb"
    )


class Link:
    """Single-handle libusb-1.0 transport for Panasonic service-mode USB."""

    def __init__(self, fd=None, vid=PANASONIC_VID, pid=GH6_SERVICE_PID, timeout_ms=1500):
        self.lib = _load_libusb()
        self._setup_prototypes()
        self.timeout_ms = timeout_ms
        self.ep_in = None
        self.ep_out = 0x01

        if fd is not None and hasattr(self.lib, "libusb_set_option"):
            self.lib.libusb_set_option(None, LIBUSB_OPTION_NO_DEVICE_DISCOVERY)

        self.ctx = ctypes.c_void_p()
        rc = self.lib.libusb_init(ctypes.byref(self.ctx))
        if rc != 0:
            raise USBError(f"libusb_init failed: {self._err(rc)}")

        self.handle = ctypes.c_void_p()
        if fd is not None:
            if not hasattr(self.lib, "libusb_wrap_sys_device"):
                raise USBError("libusb_wrap_sys_device missing (need libusb >= 1.0.23)")
            rc = self.lib.libusb_wrap_sys_device(self.ctx, ctypes.c_ssize_t(fd), ctypes.byref(self.handle))
            if rc != 0 or not self.handle:
                raise USBError(f"libusb_wrap_sys_device(fd={fd}) failed: {self._err(rc)}")
        else:
            self.handle = self.lib.libusb_open_device_with_vid_pid(self.ctx, vid, pid)
            if not self.handle:
                raise USBError(
                    f"Camera {vid:04X}:{pid:04X} not found. Ensure the GH6 is in service mode "
                    "and connected via USB."
                )

        self.lib.libusb_detach_kernel_driver(self.handle, 0)
        rc = self.lib.libusb_claim_interface(self.handle, 0)
        if rc != 0:
            self.close()
            raise USBError(f"libusb_claim_interface failed: {self._err(rc)}")

    def _setup_prototypes(self):
        lib = self.lib
        lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
        lib.libusb_init.restype = ctypes.c_int
        lib.libusb_exit.argtypes = [ctypes.c_void_p]
        lib.libusb_exit.restype = None
        if hasattr(lib, "libusb_set_option"):
            lib.libusb_set_option.argtypes = [ctypes.c_void_p, ctypes.c_int]
            lib.libusb_set_option.restype = ctypes.c_int
        if hasattr(lib, "libusb_wrap_sys_device"):
            lib.libusb_wrap_sys_device.argtypes = [ctypes.c_void_p, ctypes.c_ssize_t, ctypes.POINTER(ctypes.c_void_p)]
            lib.libusb_wrap_sys_device.restype = ctypes.c_int
        lib.libusb_open_device_with_vid_pid.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16]
        lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
        lib.libusb_close.argtypes = [ctypes.c_void_p]
        lib.libusb_close.restype = None
        lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_claim_interface.restype = ctypes.c_int
        lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_release_interface.restype = ctypes.c_int
        lib.libusb_detach_kernel_driver.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.libusb_detach_kernel_driver.restype = ctypes.c_int
        lib.libusb_clear_halt.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]
        lib.libusb_clear_halt.restype = ctypes.c_int
        lib.libusb_control_transfer.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint8,
            ctypes.c_uint16, ctypes.c_uint16, ctypes.c_void_p,
            ctypes.c_uint16, ctypes.c_uint,
        ]
        lib.libusb_control_transfer.restype = ctypes.c_int
        lib.libusb_bulk_transfer.argtypes = [
            ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_void_p,
            ctypes.c_int, ctypes.POINTER(ctypes.c_int), ctypes.c_uint,
        ]
        lib.libusb_bulk_transfer.restype = ctypes.c_int
        lib.libusb_strerror.argtypes = [ctypes.c_int]
        lib.libusb_strerror.restype = ctypes.c_char_p

    def _err(self, rc):
        msg = self.lib.libusb_strerror(rc)
        return f"{rc} ({msg.decode('utf-8', 'replace') if msg else 'unknown'})"

    def close(self):
        if getattr(self, "handle", None):
            try:
                self.lib.libusb_release_interface(self.handle, 0)
            except Exception:
                pass
            try:
                self.lib.libusb_close(self.handle)
            except Exception:
                pass
            self.handle = ctypes.c_void_p()
        if getattr(self, "ctx", None):
            try:
                self.lib.libusb_exit(self.ctx)
            except Exception:
                pass
            self.ctx = ctypes.c_void_p()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def ctl(self, index):
        rc = self.lib.libusb_control_transfer(
            self.handle, LIBUSB_REQUEST_TYPE_VENDOR | LIBUSB_ENDPOINT_OUT,
            0, 0, index, None, 0, self.timeout_ms,
        )
        if rc < 0:
            raise USBError(f"ctl({index}) failed: {self._err(rc)}")

    def bulk_out(self, data):
        buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
        xfer = ctypes.c_int(0)
        rc = self.lib.libusb_bulk_transfer(self.handle, self.ep_out, buf, len(data), ctypes.byref(xfer), self.timeout_ms)
        if rc != 0 or xfer.value != len(data):
            raise USBError(f"bulk_out failed: {self._err(rc)}")

    def bulk_in(self, ep, length):
        buf = (ctypes.c_ubyte * length)()
        xfer = ctypes.c_int(0)
        rc = self.lib.libusb_bulk_transfer(self.handle, ep, buf, length, ctypes.byref(xfer), self.timeout_ms)
        if rc != 0:
            raise USBError(f"bulk_in(ep=0x{ep:02x}, len={length}) failed: {self._err(rc)}")
        return bytes(buf[: xfer.value])

    def clear_halt(self, ep):
        self.lib.libusb_clear_halt(self.handle, ep)

    def xfer(self, frame, gap_ms=20):
        self.ctl(0)
        self.bulk_out(frame)
        if gap_ms > 0:
            time.sleep(gap_ms / 1000.0)
        self.ctl(1)

        if self.ep_in is None:
            for cand in (0x81, 0x82):
                try:
                    tbyte = self.bulk_in(cand, 1)
                    self.ep_in = cand
                    break
                except USBError:
                    self.clear_halt(cand)
            else:
                raise USBError("no reply type byte on bulk IN 0x81 or 0x82")
        else:
            tbyte = self.bulk_in(self.ep_in, 1)

        cls = tbyte[0]
        rlen = CLASS_LEN.get(cls)
        if rlen is None:
            raise ReplyError(f"unknown reply class 0x{cls:02x}")

        self.ctl(1)
        return self.bulk_in(self.ep_in, rlen)


def read16(link, va, gap_ms=20):
    rep = link.xfer(frame_op75(widx(va)), gap_ms=gap_ms)
    check_frame(rep, 0x08, 0x36)
    return rep[4] | (rep[5] << 8)


def write16(link, va, val16, gap_ms=12, settle_s=0.005):
    rep = link.xfer(frame_op76(widx(va), val16), gap_ms=gap_ms)
    check_frame(rep, 0x08, 0x01)
    ack = rep[4] | (rep[5] << 8)
    if ack != 0:
        raise StatusError(f"OP 0x76 NAK val=0x{ack:04x}")
    time.sleep(settle_s)


def read_bytes(link, va, length, max_halfwords=MAX_HALFWORDS_PER_RUN, on_progress=None):
    """Contiguous byte read, halfword at a time, capped by the per-run budget.

    Returns (data: bytes, stopped_early: bool, next_va: int). On a transient
    USB error (e.g. approaching the per-attach request budget), stops
    cleanly and reports where to resume from after a cable replug, rather
    than raising.
    """
    n_halfwords = min((length + 1) // 2, max_halfwords)
    out = bytearray()
    addr = va
    for i in range(n_halfwords):
        try:
            val = read16(link, addr)
        except USBError as e:
            return bytes(out), True, addr
        out += struct.pack("<H", val)
        addr += 2
        if on_progress:
            on_progress(i + 1, n_halfwords)
    return bytes(out[:length]), False, addr
