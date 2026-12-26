"""Reads one USB device through Linux's usbfs. It has no call that writes to the device."""

import ctypes
import errno
import fcntl
import os
import signal
import struct
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import ROOT

VENDOR = 0x0C70
GAP_S = 0.2
SYS = Path("/sys/bus/usb/devices")
CONTROL, BULK = 0xC0185500, 0xC0185502
CLAIM, RELEASE = 0x8004550F, 0x80045510
IOCTL, DISCONNECT, CONNECT = 0xC0105512, 0x5516, 0x5517
DEVICE, CONFIGURATION, STRING, INTERFACE, ENDPOINT, HID, HID_REPORT, BOS = 1, 2, 3, 4, 5, 0x21, 0x22, 15
INPUT, OUTPUT, FEATURE = 1, 2, 3


@dataclass(frozen=True)
class Found:
    path: Path
    product: int
    name: str
    node: Path
    serial: str = ""

    @property
    def writable(self):
        return os.access(self.node, os.R_OK | os.W_OK)


def text(path):
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def find(root=SYS):
    found = []
    for path in sorted(root.glob("*"), key=lambda p: [int(n) for n in p.name.replace("-", ".").split(".") if n.isdigit()]):
        if text(path / "idVendor").lower() != f"{VENDOR:04x}":
            continue
        node = Path(f"/dev/bus/usb/{int(text(path / 'busnum')):03}/{int(text(path / 'devnum')):03}")
        product = int(text(path / "idProduct"), 16)
        found.append(Found(path, product, text(path / "product") or f"device {product:04x}", node, text(path / "serial")))
    return found


def parts(configuration):
    at = 0
    while at + 1 < len(configuration) and configuration[at] > 1:
        yield configuration[at:at + configuration[at]]
        at += configuration[at]


def reports(descriptor):
    """The reports a HID report descriptor lists: {(type, id): length with the id byte}."""
    bits, size, count, id_, at = {}, 0, 0, 0, 0
    while at < len(descriptor):
        head = descriptor[at]
        length = (0, 1, 2, 4)[head & 3]
        value = int.from_bytes(descriptor[at + 1:at + 1 + length], "little")
        at += 1 + length
        tag = head & 0xFC
        if tag == 0x74:
            size = value
        elif tag == 0x94:
            count = value
        elif tag == 0x84:
            id_ = value
        elif tag in (0x80, 0x90, 0xB0):
            kind = {0x80: INPUT, 0x90: OUTPUT, 0xB0: FEATURE}[tag]
            bits[kind, id_] = bits.get((kind, id_), 0) + size * count
    return {key: total // 8 + bool(key[1]) for key, total in bits.items()}


def give_back(node, path, numbers):
    """Let the kernel's drivers take the interfaces that have none, and say if all have one now."""
    links = [(number, path / f"{path.name}:1.{number}" / "driver") for number in numbers]
    fd = os.open(node, os.O_RDWR | os.O_CLOEXEC)
    try:
        for number, driver in links:
            if not driver.exists():
                fcntl.ioctl(fd, IOCTL, struct.pack("@iiP", number, CONNECT, 0))
    finally:
        os.close(fd)
    return all(driver.exists() for _, driver in links)


def guard(node, path, *numbers):
    """Runs beside the recorder. If the recorder dies without a word, its pipe ends and this returns the device."""
    for name in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(name, signal.SIG_IGN)
    sys.stdin.read()
    for _ in range(20):
        try:
            if give_back(node, Path(path), [int(n) for n in numbers]):
                return
        except OSError:
            pass
        time.sleep(0.5)
    sys.exit(1)


class Usb:
    """An open device. Takes its HID interfaces from the kernel driver and gives them back on close."""

    def __init__(self, found):
        self.found, self.taken, self.guard = found, [], None
        self.lock, self.last = threading.Lock(), 0.0
        try:
            self.fd = os.open(found.node, os.O_RDWR | os.O_CLOEXEC)
        except OSError as error:
            raise OSError(f"cannot open {found.node}: {error.strerror}") from error
        try:
            raw = os.pread(self.fd, 65536, 0)
            self.device = raw[:18]
            self.configuration = raw[18:18 + struct.unpack_from("<H", raw, 20)[0]]
            numbers = sorted({p[2] for p in parts(self.configuration) if p[1] == INTERFACE and p[5] == 3})
            self.guard = subprocess.Popen([sys.executable, "-m", "recorder.usbfs", found.node, found.path, *map(str, numbers)],
                                          cwd=ROOT, stdin=subprocess.PIPE, start_new_session=True)
            for number in numbers:
                self._take(number)
        except BaseException:
            self.close()
            raise

    def _take(self, number):
        driver = self.found.path / f"{self.found.path.name}:1.{number}" / "driver"
        self.taken.append(number)
        if driver.exists() and driver.resolve().name == "usbhid":
            self._driver(number, DISCONNECT)
        try:
            fcntl.ioctl(self.fd, CLAIM, struct.pack("I", number))
        except OSError as error:
            raise OSError(f"another program uses {self.found.name}; close it and run this again") from error

    def _driver(self, number, code):
        try:
            fcntl.ioctl(self.fd, IOCTL, struct.pack("@iiP", number, code, 0))
        except OSError as error:
            if error.errno != errno.ENODATA:
                raise

    def close(self):
        if self.fd is None:
            return
        for number in reversed(self.taken):
            try:
                fcntl.ioctl(self.fd, RELEASE, struct.pack("I", number))
            except OSError:
                pass
        os.close(self.fd)
        self.fd, self.taken = None, []
        if self.guard:
            self.guard.stdin.close()
            if self.guard.wait():
                print(f"Linux did not take {self.found.name} back. Its fans and pump keep running. "
                      "Restart the computer, or unplug its USB cable and plug it in again.", flush=True)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def read(self, request_type, request, value, index, length, timeout_ms=2000):
        """One control read. The device-to-host bit is required, so nothing can be written here.

        Requests keep 200 ms apart: an OCTO stalled when two came 56 ms apart."""
        if not request_type & 0x80:
            raise PermissionError("the recorder only reads the device")
        buffer = ctypes.create_string_buffer(max(length, 1))
        packed = bytearray(struct.pack("@BBHHHIP", request_type, request, value, index, length, timeout_ms,
                                       ctypes.addressof(buffer)))
        with self.lock:
            time.sleep(max(0.0, self.last + GAP_S - time.monotonic()))
            try:
                got = fcntl.ioctl(self.fd, CONTROL, packed)
            finally:
                self.last = time.monotonic()
        return buffer.raw[:got]

    def receive(self, endpoint, length, timeout_ms=2500):
        """One packet run from an IN endpoint, or None when nothing came in time."""
        if not endpoint & 0x80:
            raise PermissionError("the recorder only reads the device")
        buffer = ctypes.create_string_buffer(length)
        try:
            got = fcntl.ioctl(self.fd, BULK, bytearray(struct.pack("@IIIP", endpoint, length, timeout_ms,
                                                                   ctypes.addressof(buffer))))
        except OSError as error:
            if error.errno == errno.ETIMEDOUT:
                return None
            raise
        return buffer.raw[:got]


if __name__ == "__main__":
    guard(*sys.argv[1:])
