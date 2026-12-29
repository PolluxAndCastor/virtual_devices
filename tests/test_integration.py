import contextlib
import io
import struct
import unittest

from virtual_octo import fixture
from virtual_octo.clock import ManualClock
from virtual_octo.device import Device, Options
from virtual_octo.reports import (
    FAN_BASES, SAVE_REPORT, STATUS_FIRMWARE, STATUS_SAVED, STATUS_SOFTWARE, build_names, parse_names,
    parse_status, u16)
from virtual_octo.usbip import BUSID, UsbipServer
from virtual_octo.usbredir import UsbredirServer

from .test_device import vector, with_vector
from .test_usbip import IN, OUT, Client, devlist
from .test_usbredir import (
    BULK, CONFIGURATION_STATUS, CONTROL, GET_CONFIGURATION, INTERRUPT, INTERRUPT_STATUS, RESET,
    SET_CONFIGURATION, START_INTERRUPT, Guest, wait_for)

DUMP = fixture("usb-descriptors.bin")
DEVICE_DESCRIPTOR, CONFIGURATION = DUMP[:18], DUMP[18:18 + 65]
HID_REPORT_DESCRIPTOR = fixture("hid-report-descriptor-hidraw5.bin")
SETTINGS, NAMES = fixture("feature-03.bin"), fixture("feature-08.bin")
# Answer to C8 64 seen from the dumped OCTO (octo-protocol.md); the rest are fixtures/octo-1021 and golden vectors.
QUERY_ANSWER = bytes.fromhex("64 27 10 00 01 03 E8 03 FD 01 00 00")
FAN8_PRESET = with_vector(SETTINGS, "settings-fan8-preset")

CONTROLS = {
    "device": (0x80, 6, 0x0100, 0, 18),
    "configuration": (0x80, 6, 0x0200, 0, 255),
    "set-configuration": (0x00, 9, 1, 0, 0),
    "hid-report": (0x81, 6, 0x2200, 1, len(HID_REPORT_DESCRIPTOR)),
    "get-settings": (0xA1, 1, 0x0303, 1, len(SETTINGS)),
    "get-names": (0xA1, 1, 0x0308, 1, len(NAMES)),
    "set-settings": (0x21, 9, 0x0303, 1, len(SETTINGS)),
    "set-names": (0x21, 9, 0x0308, 1, len(NAMES)),
    "save": (0x21, 9, 0x0202, 1, len(SAVE_REPORT)),
}


def named_fan8(names: bytes) -> bytes:
    texts = parse_names(names)
    texts[7] = "Header 8 xy"
    return build_names(texts, names)


class Session:
    def check(self, test):
        test.assertEqual(self.control("device"), DEVICE_DESCRIPTOR)
        test.assertEqual(self.control("configuration"), CONFIGURATION)
        self.control("set-configuration")
        test.assertEqual(self.control("hid-report"), HID_REPORT_DESCRIPTOR)
        test.assertEqual(self.control("get-settings"), SETTINGS)
        test.assertEqual(self.control("get-names"), NAMES)

        status = self.status(1000)
        test.assertEqual(len(status), 327)
        parsed = parse_status(status)
        test.assertEqual((parsed.serial, parsed.firmware), ((10000, 1), 1021))
        test.assertEqual(u16(status, STATUS_SAVED), u16(SETTINGS, 0x65D))

        test.assertEqual(self.query(), QUERY_ANSWER)

        changed = FAN8_PRESET
        self.control("set-settings", changed)
        self.control("save", SAVE_REPORT)
        test.assertEqual(self.control("get-settings"), changed)
        test.assertEqual(test.device.memory.flash.settings, changed)
        status = self.status(2000)
        test.assertEqual(u16(status, STATUS_SAVED), u16(changed, 0x65D))
        test.assertEqual(u16(status, FAN_BASES[7]), test.device.firmware.drives[7].output)
        test.assertEqual(test.device.memory.parsed.channels[7].preset, 3700)

        names = named_fan8(NAMES)
        self.control("set-names", names)
        self.control("save", SAVE_REPORT)
        test.assertEqual(self.control("get-names"), names)
        test.assertEqual(parse_names(test.device.memory.flash.names)[7], "Header 8 xy")

        self.bulk_out(vector("bulk-sw-01"))
        status = self.status(1000)
        test.assertEqual(u16(status, STATUS_SOFTWARE), 3538)
        test.assertEqual(u16(status, STATUS_FIRMWARE), 1021)

        self.control("set-settings", SETTINGS)
        self.control("save", SAVE_REPORT)
        test.assertEqual(self.control("get-settings"), SETTINGS)


class UsbipSession(Session):
    def __init__(self, test, port):
        self.test = test
        self.client = Client(port)
        test.assertEqual(self.client.status, 0)

    def transfer(self, ep, direction, length, setup=bytes(8), data=b""):
        seqnum = self.client.submit(ep, direction, length, setup, data)
        reply = self.client.reply()
        self.test.assertEqual((reply[1], reply[2]), (seqnum, 0), reply)
        return reply[4] if direction == IN else reply[3]

    def control(self, name, data=b""):
        request_type, request, value, index, length = CONTROLS[name]
        setup = struct.pack("<BBHHH", request_type, request, value, index, length)
        direction = IN if request_type & 0x80 else OUT
        return self.transfer(0, direction, length, setup, data)

    def status(self, ms):
        self.test.clock.advance(ms)
        return self.transfer(3, IN, 327)

    def query(self):
        self.test.assertEqual(self.transfer(2, OUT, 2, data=b"\xc8\x64"), 2)
        return self.transfer(1, IN, 64)

    def bulk_out(self, data):
        self.test.assertEqual(self.transfer(2, OUT, len(data), data=data), len(data))

    def close(self):
        self.client.close()


class UsbredirSession(Session):
    def __init__(self, test, port):
        self.test = test
        self.guest = Guest(port)
        self.guest.hello()
        self.guest.plug()
        self.next_id = 100
        self.pieces = []
        self.guest.send(START_INTERRUPT, 0, b"\x83")
        test.assertEqual(self.guest.recv(), (INTERRUPT_STATUS, 0, b"\x00\x83"))

    def answer(self, kind, id_):
        while True:
            type_, got, body = self.guest.recv()
            if type_ == INTERRUPT:
                self.pieces.append(body)
            elif (type_, got) == (kind, id_):
                return body

    def control(self, name, data=b""):
        request_type, request, value, index, length = CONTROLS[name]
        self.next_id += 1
        self.guest.control(self.next_id, request_type, request, value, index, length, data)
        body = self.answer(CONTROL, self.next_id)
        self.test.assertEqual(body[3], 0, body[:10].hex())
        return body[10:]

    def status(self, ms):
        self.pieces.clear()
        self.test.clock.advance(ms)
        while sum(len(piece) - 4 for piece in self.pieces) < 327 or len(self.pieces[-1]) == 68:
            type_, _, body = self.guest.recv()
            if type_ == INTERRUPT:
                self.pieces.append(body)
        reports, current = [], b""
        for piece in self.pieces:
            self.test.assertEqual(piece[:2], b"\x83\x00")
            current += piece[4:]
            if len(piece) - 4 < 64:
                reports.append(current)
                current = b""
        self.test.assertEqual({len(report) for report in reports}, {327})
        return reports[-1]

    def bulk(self, endpoint, length, data=b""):
        self.next_id += 1
        self.guest.bulk(self.next_id, endpoint, length, data)
        body = self.answer(BULK, self.next_id)
        self.test.assertEqual(body[1], 0, body[:10].hex())
        return body[10:]

    def query(self):
        self.bulk(0x02, 2, b"\xc8\x64")
        return self.bulk(0x81, 64)

    def bulk_out(self, data):
        self.bulk(0x02, len(data), data)

    def close(self):
        self.guest.close()


class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.device = Device(self.clock, Options(status_period_ms=1000, paced=False))

    def test_a_session_over_usbip(self):
        server = UsbipServer(self.device, self.clock, port=0)
        server.start()
        try:
            _, _, _, devices = devlist(server.port)
            record, interfaces = devices[0]
            self.assertEqual(record[256:256 + 4], BUSID.encode())
            self.assertEqual(struct.unpack_from(">HHH", record, 300), (0x0C70, 0xF011, 0x0100))
            self.assertEqual(len(interfaces), 2)
            session = UsbipSession(self, server.port)
            try:
                session.check(self)
            finally:
                session.close()
        finally:
            server.stop()

    def test_a_session_over_usbredir(self):
        server = UsbredirServer(self.device, self.clock, port=0)
        server.start()
        try:
            session = UsbredirSession(self, server.port)
            try:
                session.check(self)
            finally:
                session.close()
        finally:
            server.stop()


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.device = Device(self.clock, Options(status_period_ms=1000, paced=False))
        self.servers = []

    def tearDown(self):
        for server in self.servers:
            server.stop()

    def serve(self, kind):
        server = kind(self.device, self.clock, port=0)
        server.start()
        self.servers.append(server)
        return server

    def guest(self, plug=True):
        guest = Guest(self.serve(UsbredirServer).port if not self.servers else self.servers[0].port)
        self.addCleanup(guest.close)
        guest.hello()
        if plug:
            guest.plug()
        return guest

    def receive(self, guest, count):
        return [guest.recv() for _ in range(count)]

    def test_a_usbredir_reset_keeps_configuration_1_as_usbredirhost_does(self):
        guest = self.guest()
        guest.control(1, 0x80, 6, 0x0100, 0, 18)
        self.assertEqual(guest.recv()[:2], (CONTROL, 1))
        guest.send(RESET, 0)
        guest.send(GET_CONFIGURATION, 2)
        self.assertEqual(guest.recv(), (CONFIGURATION_STATUS, 2, b"\x00\x01"), "host.c 1729-1740")
        guest.send(START_INTERRUPT, 3, b"\x83")
        self.assertEqual(guest.recv(), (INTERRUPT_STATUS, 3, b"\x00\x83"))
        guest.control(4, 0xA1, 1, 0x0303, 1, len(SETTINGS))
        type_, id_, body = guest.recv()
        self.assertEqual((type_, id_, body[3], body[10:]), (CONTROL, 4, 0, SETTINGS))
        guest.send(SET_CONFIGURATION, 5, b"\x01")
        self.assertEqual(guest.recv(), (CONFIGURATION_STATUS, 5, b"\x00\x01"), "host.c 1693-1696")

    def test_a_late_status_report_keeps_its_pieces_in_order(self):
        guest = self.guest()
        guest.send(START_INTERRUPT, 0, b"\x83")
        guest.recv()
        self.device.faults.set("latency", targets=["status"], count=1, value=1500)
        guest.expect_sync()
        self.clock.advance(2000)
        guest.expect_sync()
        self.clock.advance(1000)
        pieces = self.receive(guest, 12)
        self.assertEqual([(type_, id_) for type_, id_, _ in pieces], [(INTERRUPT, n) for n in range(12)])
        data = [body[4:] for _, _, body in pieces]
        self.assertEqual([len(piece) for piece in data], [64] * 5 + [7] + [64] * 5 + [7])
        reports = [parse_status(b"".join(data[:6])), parse_status(b"".join(data[6:]))]
        self.assertEqual([report.serial for report in reports], [(10000, 1)] * 2)
        self.assertEqual([report.uptime for report in reports], [10, 20], "the late report goes first")

    def test_the_query_answer_follows_the_bulk_out_over_usbredir(self):
        guest = self.guest()
        guest.bulk(10, 0x81, 64)
        guest.expect_sync()
        guest.bulk(11, 0x02, 2, b"\xc8\x64")
        out, answer = self.receive(guest, 2)
        self.assertEqual((out[:2], answer[:2], answer[2][10:]), ((BULK, 11), (BULK, 10), QUERY_ANSWER))
        self.device.faults.set("latency", targets=["query"], value=200)
        guest.bulk(12, 0x81, 64)
        guest.bulk(13, 0x02, 2, b"\xc8\x64")
        guest.expect_sync()
        self.clock.advance(500)
        out, answer = self.receive(guest, 2)
        self.assertEqual((out[:2], answer[:2], answer[2][10:]), ((BULK, 13), (BULK, 12), QUERY_ANSWER))

    def test_the_query_answer_follows_the_bulk_out_over_usbip(self):
        client = Client(self.serve(UsbipServer).port)
        self.addCleanup(client.close)
        self.device.faults.set("latency", targets=["query"], value=200)
        read = client.submit(1, IN, 64)
        write = client.submit(2, OUT, 2, data=b"\xc8\x64")
        client.sync()
        self.clock.advance(500)
        self.assertEqual([client.reply()[1] for _ in range(2)], [write, read])

    def test_one_host_at_a_time_across_usbredir_and_usbip(self):
        guest = self.guest()
        usbip = self.serve(UsbipServer)
        self.assertEqual(devlist(usbip.port)[3], [])
        refused = Client(usbip.port)
        self.addCleanup(refused.close)
        self.assertEqual(refused.status, 2, "ST_DEV_BUSY")
        guest.close()
        wait_for(lambda: self.device.owner is None)
        client = Client(usbip.port)
        self.addCleanup(client.close)
        self.assertEqual(client.status, 0)
        waiting = Guest(self.servers[0].port)
        self.addCleanup(waiting.close)
        waiting.hello()
        waiting.expect_sync()
        self.assertFalse(self.servers[0].attached)
        client.close()
        waiting.plug()
        self.assertTrue(self.servers[0].attached)

    def test_an_error_inside_a_request_is_answered_not_dropped(self):
        guest = self.guest()
        client_server = self.serve(UsbipServer)
        control = self.device.control

        def broken(setup, data=b""):
            raise RuntimeError("broken on purpose")

        self.device.control = broken
        with contextlib.redirect_stderr(io.StringIO()):
            guest.control(7, 0xA1, 1, 0x0303, 1, len(SETTINGS))
            type_, id_, body = guest.recv()
        self.assertEqual((type_, id_, body[3]), (CONTROL, 7, 3), "IOERROR")
        self.device.control = control
        guest.control(8, 0x80, 6, 0x0100, 0, 18)
        self.assertEqual(guest.recv()[2][10:], DEVICE_DESCRIPTOR)
        guest.close()
        wait_for(lambda: self.device.owner is None)
        client = Client(client_server.port)
        self.addCleanup(client.close)
        self.device.control = broken
        with contextlib.redirect_stderr(io.StringIO()):
            seqnum = client.control(struct.pack("<BBHHH", 0xA1, 1, 0x0303, 1, len(SETTINGS)))
            self.assertEqual(client.reply()[1:3], (seqnum, -71), "EPROTO")
        self.device.control = control
        self.assertEqual(client.sync()[4], DEVICE_DESCRIPTOR)


if __name__ == "__main__":
    unittest.main()
