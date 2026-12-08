#!/usr/bin/env python3
"""Read-only USB device-descriptor probe for Termux (libusb_wrap_sys_device path).

Usage (run via termux-usb, which appends the open fd as the final argument):
    termux-usb -r -e "python3 probe_fd.py" /dev/bus/usb/001/004

Does NOT claim the interface, send control/bulk transfers, or touch camera
state in any way. Only reads the USB device descriptor already cached by
the kernel/libusb from enumeration.
"""
import ctypes
import ctypes.util
import sys

LIBUSB_OPTION_NO_DEVICE_DISCOVERY = 2

CANDIDATES = [
    ctypes.util.find_library("usb-1.0"),
    "libusb-1.0.so",
    "libusb-1.0.so.0",
    "/data/data/com.termux/files/usr/lib/libusb-1.0.so",
]


class libusb_device_descriptor(ctypes.Structure):
    _fields_ = [
        ("bLength", ctypes.c_uint8),
        ("bDescriptorType", ctypes.c_uint8),
        ("bcdUSB", ctypes.c_uint16),
        ("bDeviceClass", ctypes.c_uint8),
        ("bDeviceSubClass", ctypes.c_uint8),
        ("bDeviceProtocol", ctypes.c_uint8),
        ("bMaxPacketSize0", ctypes.c_uint8),
        ("idVendor", ctypes.c_uint16),
        ("idProduct", ctypes.c_uint16),
        ("bcdDevice", ctypes.c_uint16),
        ("iManufacturer", ctypes.c_uint8),
        ("iProduct", ctypes.c_uint8),
        ("iSerialNumber", ctypes.c_uint8),
        ("bNumConfigurations", ctypes.c_uint8),
    ]


def load():
    lib = None
    for name in CANDIDATES:
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
            break
        except OSError:
            continue
    if lib is None:
        raise SystemExit("could not load libusb-1.0")

    lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
    lib.libusb_init.restype = ctypes.c_int
    lib.libusb_set_option.argtypes = [ctypes.c_void_p, ctypes.c_int]
    lib.libusb_set_option.restype = ctypes.c_int
    lib.libusb_wrap_sys_device.argtypes = [
        ctypes.c_void_p, ctypes.c_ssize_t, ctypes.POINTER(ctypes.c_void_p)
    ]
    lib.libusb_wrap_sys_device.restype = ctypes.c_int
    lib.libusb_get_device.argtypes = [ctypes.c_void_p]
    lib.libusb_get_device.restype = ctypes.c_void_p
    lib.libusb_get_device_descriptor.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(libusb_device_descriptor)
    ]
    lib.libusb_get_device_descriptor.restype = ctypes.c_int
    lib.libusb_close.argtypes = [ctypes.c_void_p]
    lib.libusb_close.restype = None
    lib.libusb_exit.argtypes = [ctypes.c_void_p]
    lib.libusb_exit.restype = None
    lib.libusb_strerror.argtypes = [ctypes.c_int]
    lib.libusb_strerror.restype = ctypes.c_char_p
    return lib


def main():
    if len(sys.argv) < 2:
        raise SystemExit(
            "no fd argument received — run this via termux-usb -r -e, "
            "which appends the fd automatically, e.g.:\n"
            '  termux-usb -r -e "python3 probe_fd.py" /dev/bus/usb/001/004'
        )
    fd = int(sys.argv[1])
    print("using fd:", fd)

    lib = load()
    lib.libusb_set_option(None, LIBUSB_OPTION_NO_DEVICE_DISCOVERY)

    ctx = ctypes.c_void_p()
    rc = lib.libusb_init(ctypes.byref(ctx))
    if rc != 0:
        raise SystemExit(f"libusb_init failed: {rc} {lib.libusb_strerror(rc).decode()}")

    handle = ctypes.c_void_p()
    rc = lib.libusb_wrap_sys_device(ctx, ctypes.c_ssize_t(fd), ctypes.byref(handle))
    if rc != 0 or not handle:
        raise SystemExit(f"libusb_wrap_sys_device failed: {rc} {lib.libusb_strerror(rc).decode()}")

    dev = lib.libusb_get_device(handle)
    desc = libusb_device_descriptor()
    rc = lib.libusb_get_device_descriptor(dev, ctypes.byref(desc))
    if rc != 0:
        raise SystemExit(f"libusb_get_device_descriptor failed: {rc}")

    print(f"idVendor:  0x{desc.idVendor:04x}")
    print(f"idProduct: 0x{desc.idProduct:04x}")
    print(f"bcdDevice: 0x{desc.bcdDevice:04x}")
    print(f"bDeviceClass: {desc.bDeviceClass}  bDeviceSubClass: {desc.bDeviceSubClass}")
    print(f"bNumConfigurations: {desc.bNumConfigurations}")

    lib.libusb_close(handle)
    lib.libusb_exit(ctx)


if __name__ == "__main__":
    main()
