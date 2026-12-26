import socket
import struct
import threading
import unittest
from collections import deque

from virtual_octo import fixture
from virtual_octo.clock import ManualClock
from virtual_octo.descriptors import BABBLE, DROP, HANG, STALL, Reply
from virtual_octo.usbip import (
    BUSID, BUSNUM, CMD_SUBMIT, CMD_UNLINK, DEVNUM, ECONNRESET, EOVERFLOW, EPIPE, OP_REP_DEVLIST,
    OP_REP_IMPORT, OP_REQ_DEVLIST, OP_REQ_IMPORT, RET_SUBMIT, RET_UNLINK, USBIP_VERSION, UsbipServer,
    recv_exact)

DEVICE_DESCRIPTOR = fixture("usb-descriptors.bin")[:18]
SETTINGS = fixture("feature-03.bin")
STATUS_REPORT = fixture("input-01.bin")
QUERY_ANSWER = bytes.fromhex("64 27 10 00 01 03 E8 03 FD 01 00 00")
GET_DEVICE = bytes.fromhex("80 06 00 01 00 00 12 00")
GET_SETTINGS = bytes.fromhex("A1 01 03 03 01 00 5F 06")
SET_SAVE = bytes.fromhex("21 09 02 03 01 00 0B 00")
SAVE_DATA = bytes.fromhex("02 00 00 00 02 00 00 00 00 34 C6")
QUERY = bytes.fromhex("C8 64")
DEVID = BUSNUM << 16 | DEVNUM
IN, OUT = 1, 0


class FakeDescriptors:
    device = DEVICE_DESCRIPTOR

    def interfaces(self):
        return [(0, 0xFF, 0, 0), (1, 0x03, 0, 0)]

    def endpoints(self):
        return [(0x81, 2, 0, 0, 64), (0x02, 2, 0, 0, 64), (0x83, 3, 5, 1, 64)]


class FakeDevice:
    def __init__(self, clock):
        self.lock = threading.RLock()
        self.clock = clock
        self.descriptors = FakeDescriptors()
        self.powered = True
        self.listeners = []
        self.report = b""
        self.answers = deque()
        self.writes = []
        self.events = []
        self.next_reply = None
        self.owner = None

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

    def control(self, setup, data=b""):
        with self.lock:
            if self.next_reply is not None:
                reply, self.next_reply = self.next_reply, None
                return reply
            length = struct.unpack_from("<H", setup, 6)[0]
            if setup[:4] == GET_DEVICE[:4]:
                return Reply(data=DEVICE_DESCRIPTOR[:length])
            if setup[:4] == GET_SETTINGS[:4]:
                return Reply(data=SETTINGS[:length])
            if setup[:2] == SET_SAVE[:2]:
                self.writes.append(data)
                return Reply(actual=len(data))
            return Reply(STALL)

    def bulk_out(self, endpoint, data):
        with self.lock:
            self.writes.append(data)
            if data == QUERY:
                self.answers.append(QUERY_ANSWER)
                self.notify(0x81)
            return Reply(actual=len(data))

    def bulk_in(self, endpoint, length):
        with self.lock:
            if not self.answers:
                return None
            answer = self.answers.popleft()
            return Reply(BABBLE, answer[:length]) if length < len(answer) else Reply(data=answer)

    def interrupt_in(self, endpoint, length):
        with self.lock:
            if not self.report:
                return None
            piece, self.report = self.report[:length], self.report[length:]
            return Reply(data=piece)

    def send_report(self, report):
        with self.lock:
            self.report = report
            self.notify(0x83)

    def notify(self, endpoint):
        for listener in list(self.listeners):
            listener.in_ready(endpoint)

    def get_configuration(self):
        return 1

    def add_listener(self, listener):
        with self.lock:
            self.listeners.append(listener)

    def remove_listener(self, listener):
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def power_cut(self):
        with self.lock:
            self.powered = False
            for listener in list(self.listeners):
                listener.power(False)

    def power_on(self):
        with self.lock:
            self.powered = True
            for listener in list(self.listeners):
                listener.power(True)

    def record(self, kind, text):
        with self.lock:
            self.events.append(f"{kind}: {text}")


def op(port, code, payload=b""):
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    sock.sendall(struct.pack(">HHI", USBIP_VERSION, code, 0) + payload)
    return sock


def devlist(port):
    sock = op(port, OP_REQ_DEVLIST)
    version, code, status, count = struct.unpack(">HHII", recv_exact(sock, 12))
    devices = []
    for _ in range(count):
        record = recv_exact(sock, 312)
        interfaces = [recv_exact(sock, 4) for _ in range(record[-1])]
        devices.append((record, interfaces))
    sock.close()
    return version, code, status, devices


class Client:
    def __init__(self, port, busid=BUSID):
        self.sock = op(port, OP_REQ_IMPORT, busid.encode().ljust(32, b"\0"))
        self.version, self.code, self.status = struct.unpack(">HHI", recv_exact(self.sock, 8))
        self.record = recv_exact(self.sock, 312) if self.status == 0 else None
        self.seqnum = 0
        self.inbound = set()

    def submit(self, ep, direction, length, setup=bytes(8), data=b""):
        self.seqnum += 1
        if direction == IN:
            self.inbound.add(self.seqnum)
        header = struct.pack(">IIIII", CMD_SUBMIT, self.seqnum, DEVID, direction, ep)
        header += struct.pack(">Iiiii", 0, length, 0, -1, 0) + setup
        self.sock.sendall(header + data)
        return self.seqnum

    def unlink(self, victim):
        self.seqnum += 1
        header = struct.pack(">IIIIII", CMD_UNLINK, self.seqnum, DEVID, 0, 0, victim) + bytes(24)
        self.sock.sendall(header)
        return self.seqnum

    def reply(self):
        header = recv_exact(self.sock, 48)
        if header is None:
            return None
        command, seqnum = struct.unpack_from(">II", header)
        status, actual = struct.unpack_from(">ii", header, 20)
        data = b""
        if command == RET_SUBMIT and seqnum in self.inbound and actual > 0:
            data = recv_exact(self.sock, actual)
        return command, seqnum, status, actual, data

    def control(self, setup, data=b""):
        length = struct.unpack_from("<H", setup, 6)[0]
        return self.submit(0, IN if setup[0] & 0x80 else OUT, length, setup, data)

    def sync(self):
        seqnum = self.control(GET_DEVICE)
        reply = self.reply()
        assert reply[1] == seqnum, reply
        return reply

    def close(self):
        self.sock.close()


class UsbipTest(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.device = FakeDevice(self.clock)
        self.server = UsbipServer(self.device, self.clock, port=0)
        self.server.start()
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        self.server.stop()

    def attach(self, busid=BUSID):
        client = Client(self.server.port, busid)
        self.clients.append(client)
        return client

    def wait_detached(self):
        for _ in range(500):
            if not self.server.attached and not self.device.listeners:
                return
            threading.Event().wait(0.01)
        self.fail("still attached")

    def test_devlist_names_the_octo_until_it_is_imported(self):
        version, code, status, devices = devlist(self.server.port)
        self.assertEqual((version, code, status, len(devices)), (USBIP_VERSION, OP_REP_DEVLIST, 0, 1))
        record, interfaces = devices[0]
        path, busid, busnum, devnum, speed, vendor, product, release, *rest = struct.unpack(
            ">256s32sIIIHHHBBBBBB", record)
        self.assertTrue(path.rstrip(b"\0").endswith(b"/usb99/99-1"))
        self.assertEqual(busid.rstrip(b"\0"), b"99-1")
        self.assertEqual((busnum, devnum, speed, vendor, product, release), (99, 1, 2, 0x0C70, 0xF011, 0x0100))
        self.assertEqual(rest, [0xEF, 0x02, 0x01, 1, 1, 2])
        self.assertEqual(interfaces, [bytes([0xFF, 0, 0, 0]), bytes([3, 0, 0, 0])])
        client = self.attach()
        client.sync()
        self.assertEqual(devlist(self.server.port)[3], [])

    def test_import_gives_the_record_once_and_refuses_others(self):
        self.assertEqual(self.attach("1-1").status, 4)
        client = self.attach()
        self.assertEqual((client.code, client.status), (OP_REP_IMPORT, 0))
        self.assertEqual(client.record[256:260], b"99-1")
        self.assertTrue(self.server.attached)
        self.assertEqual(self.attach().status, 2)

    def test_control_answers_descriptors_reports_and_stalls(self):
        client = self.attach()
        command, _, status, actual, data = client.sync()
        self.assertEqual((command, status, actual, data), (RET_SUBMIT, 0, 18, DEVICE_DESCRIPTOR))
        client.control(GET_DEVICE[:6] + b"\x08\x00")
        self.assertEqual(client.reply()[4], DEVICE_DESCRIPTOR[:8])
        client.control(GET_SETTINGS)
        self.assertEqual(client.reply()[3:], (1631, SETTINGS))
        client.control(SET_SAVE, SAVE_DATA)
        self.assertEqual(client.reply()[2:4], (0, 11))
        self.assertEqual(self.device.writes, [SAVE_DATA])
        client.control(bytes.fromhex("80 06 00 06 00 00 0A 00"))
        self.assertEqual(client.reply()[2:4], (EPIPE, 0))

    def test_interrupt_in_waits_for_a_report_and_splits_it_over_urbs(self):
        client = self.attach()
        whole = client.submit(3, IN, 327)
        client.sync()
        self.device.send_report(STATUS_REPORT)
        self.assertEqual(client.reply(), (RET_SUBMIT, whole, 0, 327, STATUS_REPORT))
        pieces = [client.submit(3, IN, 64) for _ in range(6)]
        client.sync()
        self.device.send_report(STATUS_REPORT)
        replies = [client.reply() for _ in pieces]
        self.assertEqual([r[1] for r in replies], pieces)
        self.assertEqual([r[3] for r in replies], [64, 64, 64, 64, 64, 7])
        self.assertEqual(b"".join(r[4] for r in replies), STATUS_REPORT)

    def test_bulk_query_is_answered_on_0x81_and_a_short_read_overflows(self):
        client = self.attach()
        read = client.submit(1, IN, 64)
        write = client.submit(2, OUT, 2, data=QUERY)
        self.assertEqual(client.reply()[1:4], (write, 0, 2))
        self.assertEqual(client.reply(), (RET_SUBMIT, read, 0, 12, QUERY_ANSWER))
        client.submit(2, OUT, 2, data=QUERY)
        client.reply()
        short = client.submit(1, IN, 8)
        self.assertEqual(client.reply(), (RET_SUBMIT, short, EOVERFLOW, 8, QUERY_ANSWER[:8]))
        client.submit(4, OUT, 1, data=b"\0")
        self.assertEqual(client.reply()[2:4], (EPIPE, 0))

    def test_unlink_cancels_a_waiting_urb_and_reports_whether_it_found_it(self):
        client = self.attach()
        victim = client.submit(3, IN, 327)
        unlink = client.unlink(victim)
        self.assertEqual(client.reply()[:3], (RET_UNLINK, unlink, ECONNRESET))
        self.device.send_report(STATUS_REPORT)
        unlink = client.unlink(victim)
        self.assertEqual(client.reply()[:3], (RET_UNLINK, unlink, 0))
        self.assertEqual(self.device.report, STATUS_REPORT)

    def test_a_late_reply_waits_for_the_clock_and_an_unlink_cancels_it(self):
        client = self.attach()
        self.device.next_reply = Reply(data=SETTINGS, delay_ms=1500)
        late = client.control(GET_SETTINGS)
        client.sync()
        self.clock.advance(1499)
        client.sync()
        self.clock.advance(1)
        self.assertEqual(client.reply()[1:4], (late, 0, 1631))
        self.device.next_reply = Reply(delay_ms=1500)
        late = client.control(SET_SAVE, SAVE_DATA)
        client.sync()
        unlink = client.unlink(late)
        self.assertEqual(client.reply()[:3], (RET_UNLINK, unlink, ECONNRESET))
        self.clock.advance(1500)
        client.sync()

    def test_a_hung_request_stays_unanswered_until_unlinked(self):
        client = self.attach()
        self.device.next_reply = Reply(HANG)
        hung = client.control(SET_SAVE, SAVE_DATA)
        client.sync()
        self.clock.advance(10_000)
        client.sync()
        unlink = client.unlink(hung)
        self.assertEqual(client.reply()[:3], (RET_UNLINK, unlink, ECONNRESET))

    def test_a_drop_closes_the_connection_and_the_host_may_import_again(self):
        client = self.attach()
        self.device.next_reply = Reply(DROP)
        client.control(SET_SAVE, SAVE_DATA)
        self.assertIsNone(client.reply())
        self.wait_detached()
        self.assertEqual(self.attach().status, 0)

    def test_disconnect_and_power_cut_drop_the_connection(self):
        client = self.attach()
        client.sync()
        self.server.disconnect()
        self.assertIsNone(client.reply())
        self.wait_detached()
        client = self.attach()
        client.sync()
        self.device.power_cut()
        self.assertIsNone(client.reply())
        self.wait_detached()
        self.assertEqual(devlist(self.server.port)[3], [])
        self.assertEqual(self.attach().status, 4)
        self.device.power_on()
        self.assertEqual(len(devlist(self.server.port)[3]), 1)

    def test_an_unknown_command_closes_the_connection(self):
        client = self.attach()
        client.sock.sendall(struct.pack(">IIIII", 9, 1, DEVID, 0, 0) + bytes(28))
        self.assertIsNone(client.reply())
        self.wait_detached()
        self.assertIn("refused: usbip command 9", self.device.events)


if __name__ == "__main__":
    unittest.main()
