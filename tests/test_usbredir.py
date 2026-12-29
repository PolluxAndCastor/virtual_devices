import queue
import socket
import time
import struct
import threading
import unittest
from collections import deque

from virtual_octo import fixture
from virtual_octo.clock import ManualClock
from virtual_octo.descriptors import BABBLE, DROP, HANG, OK, STALL, Reply
from virtual_octo.usbredir import OUR_CAPS, Reader, UsbredirServer, encode, type_header_len

HELLO, DEVICE_CONNECT, DEVICE_DISCONNECT, RESET, INTERFACE_INFO, EP_INFO = range(6)
SET_CONFIGURATION, GET_CONFIGURATION, CONFIGURATION_STATUS = 6, 7, 8
SET_ALT_SETTING, GET_ALT_SETTING, ALT_SETTING_STATUS = 9, 10, 11
START_ISO_STREAM, ISO_STREAM_STATUS = 12, 14
START_INTERRUPT, STOP_INTERRUPT, INTERRUPT_STATUS = 15, 16, 17
ALLOC_BULK_STREAMS, BULK_STREAMS_STATUS = 18, 20
CANCEL, FILTER_REJECT, FILTER_FILTER, DISCONNECT_ACK = 21, 22, 23, 24
CONTROL, BULK, INTERRUPT = 100, 101, 103
QEMU_CAPS = 0xFF

# usb-descriptors.bin: device descriptor, then the 65-byte configuration.
DUMP = fixture("usb-descriptors.bin")
DEVICE_DESCRIPTOR = DUMP[:18]
CONFIGURATION = DUMP[18:18 + 65]
REPORT = bytes([1]) + bytes(range(256)) + bytes(70)


def walk(configuration):
    interfaces, endpoints, offset, current = [], [], 0, None
    while offset < len(configuration):
        length, kind = configuration[offset], configuration[offset + 1]
        item = configuration[offset:offset + length]
        if kind == 4:
            current = item[2]
            interfaces.append((item[2], item[5], item[6], item[7]))
        elif kind == 5:
            endpoints.append((item[2], item[3] & 3, item[6], current, struct.unpack_from("<H", item, 4)[0]))
        offset += length
    return interfaces, endpoints


def wait_for(condition):
    deadline = time.monotonic() + 3
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in 3 s")
        time.sleep(0.005)


class FakeDescriptors:
    device = DEVICE_DESCRIPTOR
    configuration = CONFIGURATION

    def interfaces(self):
        return walk(CONFIGURATION)[0]

    def endpoints(self):
        return walk(CONFIGURATION)[1]


class FakeDevice:
    def __init__(self, clock):
        self.lock = threading.RLock()
        self.clock = clock
        self.descriptors = FakeDescriptors()
        self.powered = True
        self.listeners = []
        self.calls = []
        self.events = []
        self.configuration = 1
        self.alts = {0: 0, 1: 0}
        self.control_reply = None
        self.bulk_out_reply = None
        self.report = b""
        self.interrupt_reply = None
        self.answers = deque()
        self.resets = 0

    def control(self, setup, data=b""):
        with self.lock:
            self.calls.append(("control", setup, data))
            if self.control_reply is not None:
                return self.control_reply
            request_type, request, value, index, length = struct.unpack("<BBHHH", setup)
            if (request_type, request, value) == (0x80, 6, 0x0100):
                return Reply(OK, DEVICE_DESCRIPTOR[:length])
            if (request_type, request) == (0x21, 9):
                return Reply(OK, actual=len(data))
            return Reply(STALL)

    def bulk_out(self, endpoint, data):
        with self.lock:
            self.calls.append(("bulk_out", endpoint, data))
            return self.bulk_out_reply or Reply(OK, actual=len(data))

    def bulk_in(self, endpoint, length):
        with self.lock:
            if not self.answers:
                return None
            answer = self.answers.popleft()
            if isinstance(answer, Reply):
                return answer
            return Reply(BABBLE, answer[:length]) if length < len(answer) else Reply(OK, answer)

    def interrupt_in(self, endpoint, length):
        with self.lock:
            if self.interrupt_reply is not None:
                return self.interrupt_reply
            if not self.report:
                return None
            piece, self.report = self.report[:length], self.report[length:]
            return Reply(OK, piece)

    def set_configuration(self, value):
        with self.lock:
            if value not in (0, 1):
                return False
            self.configuration = value
            return True

    def get_configuration(self):
        return self.configuration

    def set_alt_setting(self, interface, alt):
        return interface in self.alts and alt == 0

    def get_alt_setting(self, interface):
        return self.alts.get(interface) if self.configuration else None

    def reset(self):
        with self.lock:
            self.resets += 1
            self.report = b""

    def add_listener(self, listener):
        with self.lock:
            self.listeners.append(listener)

    def claim(self, owner):
        return True

    def release(self, owner):
        pass

    def remove_listener(self, listener):
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def record(self, kind, text):
        with self.lock:
            self.events.append(f"{kind}: {text}")

    def produce(self, report=REPORT):
        with self.lock:
            self.report = report
            for listener in list(self.listeners):
                listener.in_ready(0x83)

    def answer(self, data):
        with self.lock:
            self.answers.append(data)
            for listener in list(self.listeners):
                listener.in_ready(0x81)

    def power(self, on):
        with self.lock:
            self.powered = on
            for listener in list(self.listeners):
                listener.power(on)


class Guest:
    def __init__(self, port, caps=QEMU_CAPS):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=3)
        self.caps = caps
        self.ids64 = False

    def close(self):
        self.sock.close()

    def send(self, type_, id_, body=b""):
        header = struct.pack("<IIQ" if self.ids64 else "<III", type_, len(body), id_)
        self.sock.sendall(header + body)

    def exact(self, count):
        data = b""
        while len(data) < count:
            chunk = self.sock.recv(count - len(data))
            if not chunk:
                raise EOFError
            data += chunk
        return data

    def recv(self):
        size = 16 if self.ids64 else 12
        raw = self.exact(size)
        type_, length = struct.unpack_from("<II", raw)
        id_ = struct.unpack_from("<Q" if self.ids64 else "<I", raw, 8)[0]
        return type_, id_, self.exact(length)

    def raw(self, count):
        return self.exact(count)

    def hello(self):
        type_, id_, body = self.recv()
        assert type_ == HELLO and id_ == 0, (type_, id_)
        self.server_caps = struct.unpack_from("<I", body, 64)[0]
        self.send(HELLO, 0, b"qemu usb-redir guest 11.1.3".ljust(64, b"\0") + struct.pack("<I", self.caps))
        self.ids64 = bool(self.caps & self.server_caps & 0x20)
        return body

    def plug(self):
        packets = [self.recv() for _ in range(3)]
        assert [p[0] for p in packets] == [INTERFACE_INFO, EP_INFO, DEVICE_CONNECT], packets
        return packets

    def sync(self):
        self.send(GET_CONFIGURATION, 0x5EC)
        return self.recv()

    def expect_sync(self):
        type_, id_, _ = self.sync()
        assert (type_, id_) == (CONFIGURATION_STATUS, 0x5EC), (type_, id_)

    def control(self, id_, request_type, request, value, index, length, data=b""):
        self.send(CONTROL, id_, struct.pack("<BBBBHHH", request_type & 0x80, request, request_type, 0,
                                            value, index, length) + data)

    def bulk(self, id_, endpoint, length, data=b""):
        self.send(BULK, id_, struct.pack("<BBHIH", endpoint, 0, length & 0xFFFF, 0, length >> 16) + data)


class ServerTest(unittest.TestCase):
    caps = QEMU_CAPS

    def setUp(self):
        self.clock = ManualClock()
        self.device = FakeDevice(self.clock)
        self.server = UsbredirServer(self.device, self.clock, port=0)
        self.server.start()
        self.guests = []

    def tearDown(self):
        for guest in self.guests:
            guest.close()
        self.server.stop()

    def connect(self, caps=None, plug=True):
        guest = Guest(self.server.port, self.caps if caps is None else caps)
        self.guests.append(guest)
        guest.hello()
        if plug:
            guest.plug()
        return guest

    def advance(self, guest, ms):
        guest.expect_sync()
        self.clock.advance(ms)


class FramingTest(unittest.TestCase):
    def test_encode_uses_the_header_the_caps_allow(self):
        self.assertEqual(encode(3, 7, b"", False).hex(), "030000000000000007000000")
        self.assertEqual(encode(3, 0x1_0000_0002, b"ab", True).hex(),
                         "03000000020000000200000001000000" + "6162")

    def test_type_header_lengths_follow_the_shared_caps(self):
        self.assertEqual(type_header_len(DEVICE_CONNECT, 0xFE), 10)
        self.assertEqual(type_header_len(DEVICE_CONNECT, 0xFC), 8)
        self.assertEqual(type_header_len(EP_INFO, 0xFE), 160)
        self.assertEqual(type_header_len(EP_INFO, 0xEE), 96)
        self.assertEqual(type_header_len(EP_INFO, 0xFF), 288)
        self.assertEqual(type_header_len(BULK, 0xFE), 10)
        self.assertEqual(type_header_len(BULK, 0xBE), 8)
        self.assertEqual(type_header_len(CONTROL, 0), 10)
        self.assertEqual(type_header_len(INTERFACE_INFO, 0), 132)
        self.assertEqual(type_header_len(99, 0), -1)

    def test_reader_switches_to_64_bit_ids_after_the_hello_even_byte_by_byte(self):
        stream = encode(HELLO, 0, bytes(64) + struct.pack("<I", 0xFF), False)
        stream += encode(RESET, 0x1_0000_0001, b"", True)
        stream += encode(SET_CONFIGURATION, 0x02C90270, b"\x01", True)
        reader = Reader()
        packets = []
        for byte in stream:
            packets += reader.feed(bytes([byte]))
        self.assertTrue(reader.ids64)
        self.assertEqual([(t, i) for t, i, _ in packets], [(HELLO, 0), (RESET, 0x1_0000_0001), (SET_CONFIGURATION, 0x02C90270)])
        self.assertEqual(reader.errors, [])

    def test_reader_keeps_32_bit_ids_when_the_peer_lacks_the_cap(self):
        reader = Reader()
        packets = reader.feed(encode(HELLO, 0, bytes(64) + struct.pack("<I", 0xDF), False)
                              + encode(RESET, 5, b"", False))
        self.assertFalse(reader.ids64)
        self.assertEqual(packets[1][:2], (RESET, 5))

    def test_reader_skips_bad_packets_and_goes_on(self):
        reader = Reader()
        reader.feed(encode(HELLO, 0, bytes(64) + struct.pack("<I", 0xFF), False))
        bad = [
            encode(DEVICE_CONNECT, 1, bytes(10), True),
            encode(SET_CONFIGURATION, 2, b"", True),
            encode(RESET, 3, b"x", True),
            encode(START_INTERRUPT, 4, b"\x03", True),
            encode(CONTROL, 5, struct.pack("<BBBBHHH", 0x80, 6, 0x80, 0, 0x100, 0, 18) + b"x", True),
            encode(CONTROL, 6, struct.pack("<BBBBHHH", 0, 9, 0x21, 0, 0x200, 1, 4) + b"xyz", True),
            encode(77, 7, b"", True),
            encode(HELLO, 0, bytes(68), True),
            struct.pack("<IIQ", BULK, 1024 + 128 * 1024 * 1024 + 1, 8) + bytes(100),
        ]
        packets = reader.feed(b"".join(bad))
        megabyte = bytes(1 << 20)
        for _ in range(128):
            packets += reader.feed(megabyte)
        packets += reader.feed(bytes(1024 + 1 - 100))
        packets += reader.feed(encode(RESET, 9, b"", True))
        self.assertEqual([(t, i) for t, i, _ in packets], [(RESET, 9)])
        self.assertEqual(len(reader.errors), len(bad))

    def test_reader_refuses_packets_before_the_hello(self):
        reader = Reader()
        self.assertEqual(reader.feed(encode(RESET, 0, b"", False)), [])
        self.assertEqual(len(reader.errors), 1)


class HandshakeTest(ServerTest):
    def test_hello_interface_ep_info_and_connect_match_the_recorded_run(self):
        guest = Guest(self.server.port)
        self.guests.append(guest)
        # Bytes seen with QEMU 11.1.3 and Linux 7.3.6 on 9 Dec 2026 (docs/usb.md); version text is ours.
        self.assertEqual(guest.raw(12).hex(), "000000004400000000000000")
        body = guest.raw(0x44)
        self.assertEqual(body[:13], b"virtual_OCTO\0")
        self.assertEqual(body[64:], bytes.fromhex("fe000000"))
        self.assertFalse(self.server.attached)
        guest.server_caps = OUR_CAPS
        guest.send(HELLO, 0, b"qemu usb-redir guest 11.1.3".ljust(64, b"\0") + struct.pack("<I", 0xFF))
        guest.ids64 = True
        self.assertEqual(guest.raw(16).hex(), "04000000840000000000000000000000")
        interface_info = guest.raw(132)
        self.assertEqual(interface_info[:6].hex(), "020000000001")
        self.assertEqual(interface_info[36:38].hex(), "ff03")
        self.assertEqual(interface_info, bytes.fromhex("02000000 0001") + bytes(30) + bytes.fromhex("ff03")
                         + bytes(30) + bytes(64))
        self.assertEqual(guest.raw(16).hex(), "05000000a00000000000000000000000")
        ep_info = guest.raw(160)
        self.assertEqual(ep_info.hex(), (
            "00ff02ffffffffffffffffffffffffff"
            "0002ff03ffffffffffffffffffffffff"
            + "00" * 16 + "00000005" + "00" * 12
            + "00" * 16 + "00000001" + "00" * 12
            + "0000000040000000" + "00" * 24
            + "0000400000004000" + "00" * 24), "docs/usb.md, usbredir: endpoint 0 carries 0, as host.c 470-487")
        self.assertEqual(guest.raw(16).hex(), "010000000a0000000000000000000000")
        self.assertEqual(guest.raw(10).hex(), "01ef0201700c11f00001")
        guest.expect_sync()
        self.assertTrue(self.server.attached)

    def test_32_bit_ids_and_short_layouts_without_the_caps(self):
        guest = self.connect(caps=0x08, plug=False)
        self.assertFalse(guest.ids64)
        interface_info, ep_info, connect = guest.plug()
        self.assertEqual(len(ep_info[2]), 96)
        self.assertEqual(connect[2].hex(), "01ef0201700c11f0")
        guest.control(0xFFFFFFFF, 0x80, 6, 0x0100, 0, 18)
        type_, id_, body = guest.recv()
        self.assertEqual((type_, id_), (CONTROL, 0xFFFFFFFF))
        guest.send(BULK, 3, struct.pack("<BBHI", 0x02, 0, 2, 0) + b"\xc8\x64")
        self.assertEqual(guest.recv(), (BULK, 3, bytes.fromhex("02000200 00000000")))

    def test_the_device_waits_for_power(self):
        self.device.powered = False
        guest = self.connect(plug=False)
        guest.expect_sync()
        self.device.power(True)
        guest.plug()

    def test_a_second_hello_is_ignored(self):
        guest = self.connect()
        guest.send(HELLO, 0, bytes(68))
        guest.expect_sync()


class ControlTest(ServerTest):
    def test_get_descriptor_reply_matches_the_recorded_run(self):
        # Seen with QEMU 11.1.3 and Linux 7.3.6 on 9 Dec 2026.
        guest = self.connect()
        guest.sock.sendall(bytes.fromhex("640000000a00000030 00c902 00000000") + bytes.fromhex("80068000000100001200"))
        self.assertEqual(guest.raw(16).hex(), "640000001c00000030" + "00c90200000000")
        self.assertEqual(guest.raw(28).hex(), "80068000000100001200" + "12011002ef020140700c11f00001010203 01".replace(" ", ""))
        self.assertEqual(self.device.calls[-1], ("control", bytes.fromhex("8006000100001200"), b""))

    def test_a_stall_has_status_4_and_no_data_and_64_bit_ids_echo(self):
        guest = self.connect()
        guest.control(0x1_2345_6789_ABCD, 0x80, 6, 0x0600, 0, 10)
        self.assertEqual(guest.recv(), (CONTROL, 0x1_2345_6789_ABCD, bytes.fromhex("80068004000600000000")))

    def test_an_out_request_passes_its_data_and_gets_its_length(self):
        guest = self.connect()
        guest.control(41, 0x21, 9, 0x0200, 1, 11, bytes(11))
        self.assertEqual(guest.recv(), (CONTROL, 41, bytes.fromhex("00092100000201000b00")))
        self.assertEqual(self.device.calls[-1], ("control", bytes.fromhex("210900020100 0b00".replace(" ", "")), bytes(11)))

    def test_an_in_answer_is_cut_to_the_asked_length(self):
        guest = self.connect()
        self.device.control_reply = Reply(OK, bytes(range(30)))
        guest.control(1, 0x80, 6, 0x0300, 0, 4)
        self.assertEqual(guest.recv()[2], bytes.fromhex("80068000000300000400") + bytes(range(4)))

    def test_a_late_reply_waits_for_the_clock(self):
        guest = self.connect()
        self.device.control_reply = Reply(OK, b"\x01\x02", delay_ms=1500)
        guest.control(2, 0xA1, 1, 0x0303, 1, 2)
        self.advance(guest, 1499)
        guest.expect_sync()
        self.clock.advance(1)
        self.assertEqual(guest.recv(), (CONTROL, 2, bytes.fromhex("80 01 a1 00 0303 0100 0200 0102".replace(" ", ""))))

    def test_a_hung_request_times_out_after_5_s(self):
        guest = self.connect()
        self.device.control_reply = Reply(HANG)
        guest.control(3, 0x21, 9, 0x0300, 1, 3, b"abc")
        self.advance(guest, 4999)
        guest.expect_sync()
        self.clock.advance(1)
        self.assertEqual(guest.recv(), (CONTROL, 3, bytes.fromhex("00092105000301000000")))

    def test_a_control_packet_on_another_endpoint_is_invalid(self):
        guest = self.connect()
        guest.send(CONTROL, 4, struct.pack("<BBBBHHH", 0x83, 6, 0x80, 0, 0x100, 0, 18))
        self.assertEqual(guest.recv(), (CONTROL, 4, struct.pack("<BBBBHHH", 0x83, 6, 0x80, 2, 0x100, 0, 0)))
        self.assertEqual(len(self.device.calls), 0)


class ConfigurationTest(ServerTest):
    def test_the_same_configuration_is_acknowledged_without_info(self):
        guest = self.connect()
        guest.send(SET_CONFIGURATION, 0x02C90270, b"\x01")
        # Seen with QEMU 11.1.3 and Linux 7.3.6 on 9 Dec 2026.
        self.assertEqual(guest.recv(), (CONFIGURATION_STATUS, 0x02C90270, b"\x00\x01"))

    def test_configuration_0_sends_empty_info_first_then_1_again(self):
        guest = self.connect()
        guest.send(SET_CONFIGURATION, 1, b"\x00")
        interface_info, ep_info, status = guest.recv(), guest.recv(), guest.recv()
        self.assertEqual(interface_info[2][:4], bytes(4))
        self.assertEqual(ep_info[2][:32], b"\x00" + b"\xff" * 15 + b"\x00" + b"\xff" * 15)
        self.assertEqual(status, (CONFIGURATION_STATUS, 1, b"\x00\x00"))
        self.assertEqual(guest.sync()[2], b"\x00\x00")
        guest.send(SET_CONFIGURATION, 2, b"\x01")
        self.assertEqual([guest.recv()[0] for _ in range(3)], [INTERFACE_INFO, EP_INFO, CONFIGURATION_STATUS])

    def test_an_unknown_configuration_fails(self):
        guest = self.connect()
        guest.send(SET_CONFIGURATION, 5, b"\x02")
        self.assertEqual(guest.recv(), (CONFIGURATION_STATUS, 5, b"\x03\x01"))

    def test_alt_settings(self):
        guest = self.connect()
        guest.send(SET_ALT_SETTING, 1, b"\x01\x00")
        self.assertEqual([guest.recv()[0] for _ in range(2)], [INTERFACE_INFO, EP_INFO])
        self.assertEqual(guest.recv(), (ALT_SETTING_STATUS, 1, b"\x00\x01\x00"))
        guest.send(SET_ALT_SETTING, 2, b"\x01\x01")
        self.assertEqual(guest.recv(), (ALT_SETTING_STATUS, 2, b"\x03\x01\x00"))
        guest.send(SET_ALT_SETTING, 3, b"\x07\x00")
        self.assertEqual(guest.recv(), (ALT_SETTING_STATUS, 3, b"\x02\x07\xff"))
        guest.send(GET_ALT_SETTING, 4, b"\x00")
        self.assertEqual(guest.recv(), (ALT_SETTING_STATUS, 4, b"\x00\x00\x00"))
        guest.send(GET_ALT_SETTING, 5, b"\x09")
        self.assertEqual(guest.recv(), (ALT_SETTING_STATUS, 5, b"\x02\x09\xff"))


class InterruptTest(ServerTest):
    def start(self, guest):
        guest.send(START_INTERRUPT, 0, b"\x83")
        # Seen with QEMU 11.1.3 and Linux 7.3.6 on 9 Dec 2026.
        self.assertEqual(guest.recv(), (INTERRUPT_STATUS, 0, b"\x00\x83"))

    def fragments(self, guest, count):
        return [guest.recv() for _ in range(count)]

    def test_a_327_byte_report_goes_as_64_64_64_64_64_7(self):
        guest = self.connect()
        self.start(guest)
        guest.expect_sync()
        self.device.produce()
        packets = self.fragments(guest, 6)
        # Seen with QEMU 11.1.3 and Linux 7.3.6 on 9 Dec 2026: ids 0-5, fragment lengths 64 and 7.
        self.assertEqual([(t, i) for t, i, _ in packets], [(INTERRUPT, n) for n in range(6)])
        self.assertEqual([b[:4] for _, _, b in packets], [bytes.fromhex("83004000")] * 5 + [bytes.fromhex("83000700")])
        self.assertEqual(b"".join(b[4:] for _, _, b in packets), REPORT)
        self.device.produce()
        self.assertEqual([i for _, i, _ in self.fragments(guest, 6)], list(range(6, 12)))

    def test_a_waiting_report_goes_out_at_the_start(self):
        guest = self.connect()
        self.device.report = REPORT
        self.start(guest)
        self.assertEqual(len(b"".join(b[4:] for _, _, b in self.fragments(guest, 6))), 327)

    def test_stop_ends_the_stream_and_a_restart_counts_from_0(self):
        guest = self.connect()
        self.start(guest)
        guest.send(STOP_INTERRUPT, 0, b"\x83")
        self.assertEqual(guest.recv(), (INTERRUPT_STATUS, 0, b"\x00\x83"))
        guest.expect_sync()
        self.device.produce()
        guest.expect_sync()
        self.device.report = b""
        self.start(guest)
        self.device.produce()
        self.assertEqual([i for _, i, _ in self.fragments(guest, 6)], list(range(6)))

    def test_start_errors(self):
        guest = self.connect()
        self.start(guest)
        guest.send(START_INTERRUPT, 0, b"\x83")
        self.assertEqual(guest.recv(), (INTERRUPT_STATUS, 0, b"\x02\x83"))
        guest.send(START_INTERRUPT, 0, b"\x81")
        self.assertEqual(guest.recv(), (INTERRUPT_STATUS, 0, b"\x04\x81"))

    def test_a_stall_ends_the_stream_with_status_4(self):
        guest = self.connect()
        self.start(guest)
        self.device.interrupt_reply = Reply(STALL)
        self.device.produce()
        self.assertEqual(guest.recv(), (INTERRUPT_STATUS, 0, b"\x04\x83"))
        self.device.interrupt_reply = None
        self.device.produce()
        guest.expect_sync()

    def test_fragments_are_dropped_when_the_socket_backs_up(self):
        guest = self.connect()
        self.start(guest)
        guest.expect_sync()
        connection = self.server.connection
        drained = connection.outbox
        connection.outbox = queue.Queue()
        for _ in range(900):
            connection.outbox.put(b"")
        self.device.produce()
        self.assertEqual(connection.dropped, 6)
        drained.put(None)


class BulkTest(ServerTest):
    def test_bulk_out_reply_matches_the_protocol_document(self):
        guest = self.connect()
        guest.bulk(0x1234, 0x02, 11, bytes.fromhex("0200000002000000 0034c6".replace(" ", "")))
        self.assertEqual(guest.recv(), (BULK, 0x1234, bytes.fromhex("02000b00000000000000")))
        self.assertEqual(self.device.calls[-1], ("bulk_out", 0x02, bytes.fromhex("02000000020000000034c6")))

    def test_bulk_in_waits_and_answers_in_order(self):
        guest = self.connect()
        guest.bulk(10, 0x81, 64)
        guest.bulk(11, 0x81, 64)
        guest.expect_sync()
        self.device.answer(bytes(range(12)))
        self.assertEqual(guest.recv(), (BULK, 10, bytes.fromhex("81000c00000000000000") + bytes(range(12))))
        self.device.answer(b"\xaa" * 12)
        self.assertEqual(guest.recv(), (BULK, 11, bytes.fromhex("81000c00000000000000") + b"\xaa" * 12))

    def test_a_short_bulk_in_babbles(self):
        guest = self.connect()
        self.device.answers.append(bytes(range(12)))
        guest.bulk(12, 0x81, 8)
        self.assertEqual(guest.recv(), (BULK, 12, bytes.fromhex("81060800000000000000") + bytes(range(8))))

    def test_cancel_answers_a_pending_packet_once(self):
        guest = self.connect()
        guest.bulk(0x1_0000_0013, 0x81, 64)
        guest.send(CANCEL, 0x1_0000_0013)
        # A cancelled request that is still pending ends with status 1 (docs/usb.md).
        self.assertEqual(guest.recv(), (BULK, 0x1_0000_0013, bytes.fromhex("81010000000000000000")))
        guest.send(CANCEL, 0x1_0000_0013)
        self.device.answer(bytes(12))
        guest.expect_sync()

    def test_cancel_of_a_late_control_reply(self):
        guest = self.connect()
        self.device.control_reply = Reply(OK, b"\x01", delay_ms=100)
        guest.control(14, 0xA1, 1, 0x0303, 1, 1)
        guest.send(CANCEL, 14)
        self.assertEqual(guest.recv(), (CONTROL, 14, bytes.fromhex("8001a101030301000000")))
        self.clock.advance(200)
        guest.expect_sync()

    def test_a_bulk_packet_on_the_interrupt_endpoint_is_invalid(self):
        guest = self.connect()
        guest.bulk(15, 0x83, 64)
        self.assertEqual(guest.recv(), (BULK, 15, bytes.fromhex("83020000000000000000")))


class ResetTest(ServerTest):
    def test_reset_stops_streams_cancels_pending_and_resets_once(self):
        guest = self.connect()
        guest.send(START_INTERRUPT, 0, b"\x83")
        guest.recv()
        guest.bulk(20, 0x81, 64)
        guest.send(RESET, 0)
        self.assertEqual(guest.recv(), (INTERRUPT_STATUS, 0, b"\x04\x83"))
        self.assertEqual(guest.recv(), (BULK, 20, bytes.fromhex("81010000000000000000")))
        guest.send(RESET, 0)
        guest.expect_sync()
        self.assertEqual(self.device.resets, 1)
        guest.control(21, 0x80, 6, 0x0100, 0, 18)
        guest.recv()
        guest.send(RESET, 0)
        guest.expect_sync()
        self.assertEqual(self.device.resets, 2)
        self.device.produce()
        guest.expect_sync()


class PlugTest(ServerTest):
    def test_disconnect_waits_for_the_ack_then_plugs_in_again(self):
        guest = self.connect()
        self.server.disconnect()
        # Seen with QEMU 11.1.3 and Linux 7.3.6 on 9 Dec 2026, a run with a replug.
        self.assertEqual(guest.recv(), (DEVICE_DISCONNECT, 0, b""))
        self.assertFalse(self.server.attached)
        guest.expect_sync()
        guest.control(30, 0x80, 6, 0x0100, 0, 18)
        self.assertEqual(guest.recv(), (CONTROL, 30, bytes.fromhex("80068003000100000000")))
        guest.bulk(31, 0x02, 2, b"\xc8\x64")
        self.assertEqual(guest.recv()[2][:2], b"\x02\x03")
        guest.send(DISCONNECT_ACK, 0)
        guest.plug()
        self.assertTrue(self.server.attached)

    def test_without_the_ack_cap_it_plugs_in_at_once(self):
        guest = self.connect(caps=0xF7)
        self.server.disconnect()
        self.assertEqual(guest.recv()[0], DEVICE_DISCONNECT)
        guest.plug()

    def test_power_cut_and_power_on(self):
        guest = self.connect()
        self.device.power(False)
        self.assertEqual(guest.recv()[0], DEVICE_DISCONNECT)
        guest.send(DISCONNECT_ACK, 0)
        guest.expect_sync()
        self.device.power(True)
        guest.plug()

    def test_a_dropped_write_answers_ioerror_then_unplugs(self):
        guest = self.connect()
        self.device.bulk_out_reply = Reply(DROP)
        guest.bulk(32, 0x02, 2, b"\x04\x00")
        self.assertEqual(guest.recv(), (BULK, 32, bytes.fromhex("02030000000000000000")))
        self.assertEqual(guest.recv()[0], DEVICE_DISCONNECT)

    def test_a_new_connection_replaces_the_old_one(self):
        first = self.connect()
        second = self.connect()
        self.assertEqual(first.sock.recv(1), b"")
        wait_for(lambda: len(self.device.listeners) == 1)
        second.control(33, 0x80, 6, 0x0100, 0, 18)
        self.assertEqual(second.recv()[0], CONTROL)

    def test_a_closed_connection_forgets_everything_and_a_reconnect_starts_over(self):
        first = self.connect()
        first.send(START_INTERRUPT, 0, b"\x83")
        first.recv()
        first.close()
        self.guests.remove(first)
        wait_for(lambda: self.device.listeners == [])
        self.assertFalse(self.server.attached)
        second = self.connect()
        second.send(START_INTERRUPT, 0, b"\x83")
        self.assertEqual(second.recv(), (INTERRUPT_STATUS, 0, b"\x00\x83"))

    def test_filter_reject_leaves_the_connection_idle(self):
        guest = self.connect()
        guest.send(FILTER_FILTER, 0, b"0x03:-1:-1:-1:1\0")
        guest.send(FILTER_REJECT, 0)
        guest.expect_sync()
        self.assertFalse(self.server.attached)
        self.device.power(True)
        guest.expect_sync()

    def test_packets_never_used_get_the_usbredirhost_answers(self):
        guest = self.connect()
        guest.send(START_ISO_STREAM, 40, b"\x84\x08\x03")
        self.assertEqual(guest.recv(), (ISO_STREAM_STATUS, 40, b"\x04\x84"))
        guest.send(ALLOC_BULK_STREAMS, 41, struct.pack("<II", 6, 4))
        self.assertEqual(guest.recv(), (BULK_STREAMS_STATUS, 41, struct.pack("<IIB", 6, 4, 2)))
        guest.send(INTERRUPT, 42, b"\x04\x00\x01\x00\x55")
        self.assertEqual(guest.recv(), (INTERRUPT, 42, b"\x04\x02\x00\x00"))

    def test_a_bad_packet_is_skipped_and_the_connection_goes_on(self):
        guest = self.connect()
        guest.send(DEVICE_CONNECT, 0, bytes(10))
        guest.send(RESET, 0, b"junk")
        guest.expect_sync()
        self.assertTrue(any("skipped" in line for line in self.device.events))

    def test_the_server_listens_on_loopback_only(self):
        self.assertEqual(self.server._listening.getsockname()[0], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
