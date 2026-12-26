import struct
from dataclasses import dataclass, field

from devices.octo import fixture

OK, STALL, ERROR, BABBLE, HANG, DROP = "ok", "stall", "error", "babble", "hang", "drop"

DEVICE_LEN = 18
GET_STATUS, CLEAR_FEATURE, SET_FEATURE, SET_ADDRESS = 0x00, 0x01, 0x03, 0x05
GET_DESCRIPTOR, GET_CONFIGURATION, SET_CONFIGURATION = 0x06, 0x08, 0x09
GET_INTERFACE, SET_INTERFACE = 0x0A, 0x0B
HID_GET_REPORT, HID_GET_IDLE, HID_GET_PROTOCOL = 0x01, 0x02, 0x03
HID_SET_REPORT, HID_SET_IDLE, HID_SET_PROTOCOL = 0x09, 0x0A, 0x0B
DEVICE, CONFIGURATION, STRING, INTERFACE, ENDPOINT, BOS = 0x01, 0x02, 0x03, 0x04, 0x05, 0x0F
HID, HID_REPORT = 0x21, 0x22
ENDPOINT_HALT = 0
HID_INTERFACE = 1
VENDOR_CODE = 0x07
MSOS20_INDEX, MSOS10_COMPAT_INDEX, MSOS10_PROPERTIES_INDEX = 7, 4, 5
MSOS10_COMPAT_LEN, MSOS10_PROPERTIES_LEN = 40, 146
FIXED_STRINGS = {0: "string0.bin", 1: "string1.bin", 2: "string2.bin", 4: "string4.bin",
                 5: "string5.bin", 0xEE: "string0xEE.bin"}


@dataclass(frozen=True)
class Setup:
    request_type: int
    request: int
    value: int
    index: int
    length: int

    @classmethod
    def parse(cls, raw: bytes) -> "Setup":
        if len(raw) != 8:
            raise ValueError(f"a setup packet has 8 bytes, not {len(raw)}")
        return cls(*struct.unpack("<BBHHH", raw))

    @property
    def device_to_host(self) -> bool:
        return bool(self.request_type & 0x80)


@dataclass(frozen=True)
class Reply:
    kind: str = OK
    data: bytes = b""
    actual: int = 0
    delay_ms: int = 0


@dataclass
class UsbState:
    configuration: int = 1
    alt: dict[int, int] = field(default_factory=lambda: {0: 0, 1: 0})
    halted: set[int] = field(default_factory=set)
    idle_rate: int = 0
    protocol: int = 1

    def reset(self) -> None:
        self.halted.clear()
        self.idle_rate = 0
        self.protocol = 1


def string_descriptor(text: str) -> bytes:
    body = text.encode("utf-16-le")
    if len(body) + 2 > 0xFF:
        raise ValueError(f"string {text!r} is too long for a descriptor")
    return bytes([len(body) + 2, STRING]) + body


STALLED = Reply(STALL)
DONE = Reply(OK)


class Descriptors:
    hid_interface = HID_INTERFACE
    device: bytes
    configuration: bytes
    hid: bytes
    report: bytes
    bos: bytes
    msos20: bytes

    def __init__(self, serial: str):
        recorded = fixture("usb-descriptors.bin")
        self.device = recorded[:DEVICE_LEN]
        self.configuration = recorded[DEVICE_LEN:DEVICE_LEN + struct.unpack_from("<H", recorded, DEVICE_LEN + 2)[0]]
        self.auxiliary = {}
        self.hid = next(d for d in self._walk() if d[1] == HID)
        self.report = fixture("hid-report-descriptor-hidraw5.bin")
        self.bos = fixture("descriptors/bos.bin")
        self.msos20 = fixture("descriptors/msos20.bin")
        self.strings = {index: fixture("descriptors/" + name) for index, name in FIXED_STRINGS.items()}
        self.strings[3] = string_descriptor(serial)
        self.vendor = {MSOS20_INDEX: self.msos20,
                       MSOS10_COMPAT_INDEX: bytes(MSOS10_COMPAT_LEN),
                       MSOS10_PROPERTIES_INDEX: bytes(MSOS10_PROPERTIES_LEN)}

    def _walk(self) -> list[bytes]:
        parts, at = [], 0
        while at < len(self.configuration):
            length = self.configuration[at]
            parts.append(self.configuration[at:at + length])
            at += length
        return parts

    def string(self, index: int, langid: int) -> bytes | None:
        return self.strings.get(index)

    def interfaces(self) -> list[tuple[int, int, int, int]]:
        return [(d[2], d[5], d[6], d[7]) for d in self._walk() if d[1] == INTERFACE]

    def endpoints(self) -> list[tuple[int, int, int, int, int]]:
        found, interface = [], None
        for d in self._walk():
            if d[1] == INTERFACE:
                interface = d[2]
            elif d[1] == ENDPOINT:
                found.append((d[2], d[3] & 0x03, d[6], interface, struct.unpack_from("<H", d, 4)[0]))
        return found

    def answer(self, setup: Setup, data: bytes, usb: UsbState) -> Reply | None:
        kind = setup.request_type & 0x60
        if kind == 0x00:
            reply = self._standard(setup, usb)
        elif kind == 0x20:
            if setup.request_type & 0x1F != 0x01 or setup.index != self.hid_interface or not usb.configuration:
                return STALLED
            if (setup.request_type, setup.request) in ((0xA1, HID_GET_REPORT), (0x21, HID_SET_REPORT)):
                return None
            reply = self._hid_class(setup, usb)
        elif kind == 0x40:
            reply = self._vendor(setup)
        else:
            reply = None
        if reply is None:
            return STALLED
        if setup.device_to_host:
            return Reply(OK, reply[:setup.length])
        return DONE

    def _standard(self, setup: Setup, usb: UsbState) -> bytes | None:
        recipient = setup.request_type & 0x1F
        if recipient == 0x01 and not self._interface_ok(setup.index, usb):
            return None
        if recipient == 0x02 and not self._endpoint_ok(setup.index, usb):
            return None
        handler = self.standard_handlers.get((setup.request_type, setup.request))
        return None if handler is None else handler(self, setup, usb)

    def _get_descriptor(self, setup: Setup, usb: UsbState) -> bytes | None:
        kind, number = setup.value >> 8, setup.value & 0xFF
        if kind == STRING:
            return self.string(number, setup.index)
        if number != 0:
            return None
        return {DEVICE: self.device, CONFIGURATION: self.configuration, BOS: self.bos}.get(kind)

    def _get_class_descriptor(self, setup: Setup, usb: UsbState) -> bytes | None:
        if setup.index in self.auxiliary and not setup.value & 0xFF:
            return self.auxiliary[setup.index].get(setup.value >> 8)
        if setup.index != self.hid_interface or setup.value & 0xFF:
            return None
        return {HID: self.hid, HID_REPORT: self.report}.get(setup.value >> 8)

    def _status(self, setup: Setup, usb: UsbState) -> bytes:
        return b"\0\0"

    def _endpoint_status(self, setup: Setup, usb: UsbState) -> bytes:
        return b"\x01\0" if setup.index in usb.halted else b"\0\0"

    def _get_configuration(self, setup: Setup, usb: UsbState) -> bytes:
        return bytes([usb.configuration])

    def _get_interface(self, setup: Setup, usb: UsbState) -> bytes:
        return bytes([usb.alt[setup.index]])

    def _set_configuration(self, setup: Setup, usb: UsbState) -> bytes | None:
        if setup.value not in (0, 1):
            return None
        usb.configuration = setup.value
        usb.alt = {number: 0 for number in usb.alt}
        usb.halted.clear()
        return b""

    def _set_interface(self, setup: Setup, usb: UsbState) -> bytes | None:
        if setup.value != 0:
            return None
        usb.alt[setup.index] = 0
        usb.halted -= {e[0] for e in self.endpoints() if e[3] == setup.index}
        return b""

    def _clear_halt(self, setup: Setup, usb: UsbState) -> bytes | None:
        if setup.value != ENDPOINT_HALT:
            return None
        usb.halted.discard(setup.index)
        return b""

    def _set_halt(self, setup: Setup, usb: UsbState) -> bytes | None:
        if setup.value != ENDPOINT_HALT:
            return None
        if setup.index not in (0x00, 0x80):
            usb.halted.add(setup.index)
        return b""

    def _set_address(self, setup: Setup, usb: UsbState) -> bytes:
        return b""

    standard_handlers = {
        (0x80, GET_DESCRIPTOR): _get_descriptor,
        (0x81, GET_DESCRIPTOR): _get_class_descriptor,
        (0x80, GET_STATUS): _status,
        (0x81, GET_STATUS): _status,
        (0x82, GET_STATUS): _endpoint_status,
        (0x80, GET_CONFIGURATION): _get_configuration,
        (0x81, GET_INTERFACE): _get_interface,
        (0x00, SET_CONFIGURATION): _set_configuration,
        (0x01, SET_INTERFACE): _set_interface,
        (0x02, CLEAR_FEATURE): _clear_halt,
        (0x02, SET_FEATURE): _set_halt,
        (0x00, SET_ADDRESS): _set_address,
    }

    def _interface_ok(self, index: int, usb: UsbState) -> bool:
        return bool(usb.configuration) and index in usb.alt

    def _endpoint_ok(self, address: int, usb: UsbState) -> bool:
        if address in (0x00, 0x80):
            return True
        return bool(usb.configuration) and address in {e[0] for e in self.endpoints()}

    def _hid_class(self, setup: Setup, usb: UsbState) -> bytes | None:
        if (setup.request_type, setup.request) == (0x21, HID_SET_IDLE):
            usb.idle_rate = setup.value >> 8
            return b""
        if (setup.request_type, setup.request) == (0xA1, HID_GET_IDLE):
            return bytes([usb.idle_rate])
        if (setup.request_type, setup.request) == (0x21, HID_SET_PROTOCOL) and setup.value <= 1:
            usb.protocol = setup.value
            return b""
        if (setup.request_type, setup.request) == (0xA1, HID_GET_PROTOCOL):
            return bytes([usb.protocol])
        return None

    def _vendor(self, setup: Setup) -> bytes | None:
        if setup.request_type not in (0xC0, 0xC1) or setup.request != VENDOR_CODE:
            return None
        return self.vendor.get(setup.index)
