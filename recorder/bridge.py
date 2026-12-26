"""Gives one real device to the Windows guest and keeps every change away from it.

The guest's reads reach the device. Its writes stop here: a changed settings or names report
goes into a copy in memory, and the guest reads that copy from then on. Commands and bulk
packets are noted and answered as accepted. So the Windows software shows its pages and
writes what each setting does, while the device keeps running as before.
"""

import threading
import time

from virtual_devices.descriptors import (
    BOS, CONFIGURATION, DEVICE, ERROR, GET_DESCRIPTOR, GET_STATUS, HID, HID_GET_REPORT, HID_REPORT, HID_SET_REPORT,
    INTERFACE, OK, STALL, STRING, Descriptors, Reply, Setup,
)
from virtual_devices.families import family, model_of
from .usbfs import FEATURE, INPUT, OUTPUT, parts, reports

MS_OS_20 = 7
CAPABILITY_20 = bytes.fromhex("df60ddd8 8945 c74c 9cd2 659d9e648a9f")


class Shape(Descriptors):
    """A device's own descriptors, as the USB server asks for them."""

    def __init__(self, device, configuration):
        self.device, self.configuration = device, configuration


class Source:
    """Descriptors and report map of a device that can only be read."""

    def __init__(self, usb):
        self.usb = usb
        self.shape = Shape(usb.device, usb.configuration)
        self.hid, self.about_hid = {}, {}
        number = None
        for part in parts(usb.configuration):
            if part[1] == INTERFACE:
                number = part[2]
            elif part[1] == HID:
                self.about_hid[number], length = part, int.from_bytes(part[7:9], "little")
                self.hid[number] = usb.read(0x81, 6, HID_REPORT << 8, number, length)
        self.map = {number: reports(raw) for number, raw in self.hid.items()}
        self.vendor_code, self.platform = None, {}
        self._platform()
        self.strings = self._strings()

    def _strings(self):
        """String descriptors by index, with the languages at 0. A device refuses the ones it lacks."""
        raw, found = self.usb.configuration, {}
        used = {0, 0xEE, *self.usb.device[14:17]}
        used |= {p[6] for p in parts(raw) if p[1] == CONFIGURATION} | {p[8] for p in parts(raw) if p[1] == INTERFACE}
        for index in sorted(used):
            try:
                found[index] = self.usb.read(0x80, GET_DESCRIPTOR, STRING << 8 | index, 0x0409 if index else 0, 255)
            except OSError:
                continue
        return {index: data for index, data in found.items() if data}

    def descriptor(self, kind, number, interface):
        """What was read at the start. The guest never makes the device answer such a request."""
        if kind == STRING:
            return self.strings.get(number)
        return None if number else {
            DEVICE: self.usb.device, CONFIGURATION: self.usb.configuration, BOS: self.platform.get("bos.bin"),
            HID: self.about_hid.get(interface), HID_REPORT: self.hid.get(interface)}.get(kind)

    def _platform(self):
        """The BOS descriptor and the Microsoft descriptor set it points to, if there are any."""
        try:
            size = int.from_bytes(self.usb.read(0x80, GET_DESCRIPTOR, BOS << 8, 0, 5)[2:4], "little")
            bos = self.usb.read(0x80, GET_DESCRIPTOR, BOS << 8, 0, size)
        except OSError:
            return
        self.platform["bos.bin"] = bos
        at = 5
        while at + 3 < len(bos) and bos[at] > 3:
            part = bos[at:at + bos[at]]
            if part[2] == 5 and part[4:20] == CAPABILITY_20:
                self.vendor_code = part[26]
                self.platform["msos20.bin"] = self.usb.read(0xC0, part[26], 0, MS_OS_20, int.from_bytes(part[24:26], "little"))
            at += bos[at]

    def interrupts(self):
        """Every interrupt IN endpoint with its interface and the bytes one transfer may carry."""
        for address, kind, _, interface, packet in self.shape.endpoints():
            if kind == 3 and address & 0x80:
                size = max((n for (k, _), n in self.map.get(interface, {}).items() if k == INPUT), default=packet)
                yield address, interface, size if size % packet == 0 else size + packet - size % packet

    def report(self, kind, id_, interface, length):
        return self.usb.read(0xA1, HID_GET_REPORT, kind << 8 | id_, interface, length)

    def features(self):
        for interface, found in self.map.items():
            for (kind, id_), length in sorted(found.items()):
                if kind == FEATURE:
                    yield interface, id_, length


class Bridge:
    """Stands where a virtual device would: `UsbredirServer(Bridge(...), clock)` serves it."""

    powered = True

    def __init__(self, source, on_status=None):
        self.source, self.descriptors, self.on_status = source, source.shape, on_status
        self.lock = threading.RLock()
        self.listeners, self.owner = [], None
        self.start = time.monotonic()
        self.copies, self.original = {}, {}
        self.events, self.errors, self.asked = [], [], []
        self.waiting = {}
        self._stop = threading.Event()
        self._threads = []
        known = family(model_of(int.from_bytes(source.usb.device[10:12], "little")))
        for interface, id_, length in source.features():
            if id_ in (known.settings, known.names):
                self.original[id_] = source.report(FEATURE, id_, interface, length)
        self.copies.update(self.original)

    def run(self):
        for endpoint, _, size in self.source.interrupts():
            thread = threading.Thread(target=self._receive, args=(endpoint, size), daemon=True)
            self._threads.append(thread)
            thread.start()

    def close(self):
        self._stop.set()
        for thread in self._threads:
            thread.join(4)

    def restore(self):
        """Forget the changes; the guest sees the device's own reports again after a replug."""
        with self.lock:
            self.copies = dict(self.original)

    def _receive(self, endpoint, size):
        while not self._stop.is_set():
            try:
                data = self.source.usb.receive(endpoint, size)
            except OSError as error:
                if not self._stop.is_set():
                    self.errors.append(f"the device stopped answering: {error.strerror}")
                return
            if not data:
                continue
            with self.lock:
                if self.on_status:
                    self.on_status(self.now(), endpoint, data)
                self.waiting[endpoint] = data
                for listener in list(self.listeners):
                    listener.in_ready(endpoint)

    def now(self):
        return round((time.monotonic() - self.start) * 1000)

    def note(self, kind, id_, data):
        self.events.append((self.now(), kind, id_, bytes(data)))

    def record(self, *_):
        pass

    def add_listener(self, listener):
        self.listeners.append(listener)

    def remove_listener(self, listener):
        if listener in self.listeners:
            self.listeners.remove(listener)

    def claim(self, owner):
        with self.lock:
            if self.owner not in (None, owner):
                return False
            self.owner = owner
            return True

    def release(self, owner):
        with self.lock:
            if self.owner is owner:
                self.owner = None

    def reset(self):
        self.waiting.clear()

    def get_configuration(self):
        return self.descriptors.configuration[5]

    def set_configuration(self, value):
        return value == self.get_configuration()

    def get_alt_setting(self, interface):
        return 0 if interface in {i[0] for i in self.descriptors.interfaces()} else None

    def set_alt_setting(self, interface, alt):
        return self.get_alt_setting(interface) == alt

    def interrupt_in(self, endpoint, length):
        data = self.waiting.get(endpoint)
        if not data:
            return None
        self.waiting[endpoint] = data[length:]
        return Reply(OK, data[:length])

    def bulk_in(self, endpoint, length):
        return None

    def bulk_out(self, endpoint, data):
        self.note("bulk", data[0] if data else 0, data)
        return Reply(OK, actual=len(data))

    def control(self, setup, data=b""):
        request = Setup.parse(setup)
        try:
            if not request.device_to_host:
                if (request.request_type, request.request) == (0x21, HID_SET_REPORT):
                    self._write(request.value >> 8, request.value & 0xFF, bytes(data))
                return Reply(OK, actual=len(data))
            return self._read(request, setup)
        except OSError as error:
            if error.errno == 32:
                return Reply(STALL)
            self.errors.append(f"a read failed: {error.strerror}")
            return Reply(ERROR)

    def _read(self, request, setup):
        """Only the reports the device lists are read from it, whole. All else is answered from memory or refused."""
        what, kind, number = (request.request_type, request.request), request.value >> 8, request.value & 0xFF
        if what == (0xA1, HID_GET_REPORT) and (kind, number) in self.source.map.get(request.index, {}):
            return Reply(OK, self._report(kind, number, request))
        if what in ((0x80, GET_DESCRIPTOR), (0x81, GET_DESCRIPTOR)) and (found := self.source.descriptor(kind, number, request.index)):
            return Reply(OK, found[:request.length])
        if what in ((0x80, GET_STATUS), (0x81, GET_STATUS), (0x82, GET_STATUS)):
            return Reply(OK, b"\0\0")
        if what == (0xC0, self.source.vendor_code) and (request.value, request.index) == (0, MS_OS_20):
            return Reply(OK, self.source.platform["msos20.bin"][:request.length])
        self.note("refused", request.request, setup)
        return Reply(STALL)

    def _report(self, kind, id_, request):
        self.asked.append((self.now(), kind, id_, request.length))
        if kind == FEATURE and id_ in self.copies:
            return self.copies[id_][:request.length]
        return self.source.report(kind, id_, request.index, self.source.map[request.index][kind, id_])[:request.length]

    def _write(self, kind, id_, data):
        if kind == FEATURE and id_ in self.copies and len(data) == len(self.copies[id_]):
            self.copies[id_] = data
            self.note("report", id_, data)
        else:
            self.note({OUTPUT: "output", FEATURE: "feature"}.get(kind, "other"), id_, data)
