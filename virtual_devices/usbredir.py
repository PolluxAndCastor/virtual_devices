import queue
import socket
import struct
import sys
import threading
import traceback
from collections import deque
from dataclasses import dataclass

from .clock import Clock, Timer
from .descriptors import BABBLE, DROP, ERROR, HANG, OK, STALL, Reply
from devices.octo.device import Device

CAP_BULK_STREAMS = 1 << 0
CAP_CONNECT_DEVICE_VERSION = 1 << 1
CAP_FILTER = 1 << 2
CAP_DEVICE_DISCONNECT_ACK = 1 << 3
CAP_EP_INFO_MAX_PACKET_SIZE = 1 << 4
CAP_64BITS_IDS = 1 << 5
CAP_32BITS_BULK_LENGTH = 1 << 6
CAP_BULK_RECEIVING = 1 << 7
OUR_CAPS = 0xFE
VERSION = b"virtual_OCTO"

(HELLO, DEVICE_CONNECT, DEVICE_DISCONNECT, RESET, INTERFACE_INFO, EP_INFO,
 SET_CONFIGURATION, GET_CONFIGURATION, CONFIGURATION_STATUS,
 SET_ALT_SETTING, GET_ALT_SETTING, ALT_SETTING_STATUS,
 START_ISO_STREAM, STOP_ISO_STREAM, ISO_STREAM_STATUS,
 START_INTERRUPT_RECEIVING, STOP_INTERRUPT_RECEIVING, INTERRUPT_RECEIVING_STATUS,
 ALLOC_BULK_STREAMS, FREE_BULK_STREAMS, BULK_STREAMS_STATUS,
 CANCEL_DATA_PACKET, FILTER_REJECT, FILTER_FILTER, DEVICE_DISCONNECT_ACK,
 START_BULK_RECEIVING, STOP_BULK_RECEIVING, BULK_RECEIVING_STATUS) = range(28)
CONTROL_PACKET, BULK_PACKET, ISO_PACKET, INTERRUPT_PACKET, BUFFERED_BULK_PACKET = range(100, 105)

SUCCESS, CANCELLED, INVAL, IOERROR, STALLED, TIMEOUT, BABBLED = range(7)
STATUS_OF = {OK: SUCCESS, STALL: STALLED, ERROR: IOERROR, BABBLE: BABBLED}

SPEED_FULL = 1
MAX_LENGTH = 1024 + 128 * 1024 * 1024
CONTROL_TIMEOUT_MS = 5000
QUEUE_LIMIT = 800

HEADER32 = struct.Struct("<III")
HEADER64 = struct.Struct("<IIQ")
CONTROL = struct.Struct("<BBBBHHH")
SETUP = struct.Struct("<BBHHH")
BULK8 = struct.Struct("<BBHI")
BULK10 = struct.Struct("<BBHIH")
SHORT = struct.Struct("<BBH")

FIXED_HEADER_LEN = {
    HELLO: 64, DEVICE_DISCONNECT: 0, RESET: 0, INTERFACE_INFO: 132,
    SET_CONFIGURATION: 1, GET_CONFIGURATION: 0, CONFIGURATION_STATUS: 2,
    SET_ALT_SETTING: 2, GET_ALT_SETTING: 1, ALT_SETTING_STATUS: 3,
    START_ISO_STREAM: 3, STOP_ISO_STREAM: 1, ISO_STREAM_STATUS: 2,
    START_INTERRUPT_RECEIVING: 1, STOP_INTERRUPT_RECEIVING: 1, INTERRUPT_RECEIVING_STATUS: 2,
    ALLOC_BULK_STREAMS: 8, FREE_BULK_STREAMS: 4, BULK_STREAMS_STATUS: 9,
    CANCEL_DATA_PACKET: 0, FILTER_REJECT: 0, FILTER_FILTER: 0, DEVICE_DISCONNECT_ACK: 0,
    START_BULK_RECEIVING: 10, STOP_BULK_RECEIVING: 5, BULK_RECEIVING_STATUS: 6,
    CONTROL_PACKET: 10, ISO_PACKET: 4, INTERRUPT_PACKET: 4, BUFFERED_BULK_PACKET: 10,
}
FROM_HOST = {DEVICE_CONNECT, DEVICE_DISCONNECT, INTERFACE_INFO, EP_INFO, CONFIGURATION_STATUS,
             ALT_SETTING_STATUS, ISO_STREAM_STATUS, INTERRUPT_RECEIVING_STATUS,
             BULK_STREAMS_STATUS, BULK_RECEIVING_STATUS, BUFFERED_BULK_PACKET}
FROM_GUEST = {RESET, SET_CONFIGURATION, GET_CONFIGURATION, SET_ALT_SETTING, GET_ALT_SETTING,
              START_ISO_STREAM, STOP_ISO_STREAM, START_INTERRUPT_RECEIVING,
              STOP_INTERRUPT_RECEIVING, ALLOC_BULK_STREAMS, FREE_BULK_STREAMS,
              CANCEL_DATA_PACKET, FILTER_REJECT, DEVICE_DISCONNECT_ACK,
              START_BULK_RECEIVING, STOP_BULK_RECEIVING}
EITHER_WAY = {HELLO, FILTER_FILTER, CONTROL_PACKET, BULK_PACKET, ISO_PACKET, INTERRUPT_PACKET}
DATA_PACKETS = {CONTROL_PACKET, BULK_PACKET, ISO_PACKET, INTERRUPT_PACKET, BUFFERED_BULK_PACKET}
NEEDS_CAP = {FILTER_REJECT: CAP_FILTER, FILTER_FILTER: CAP_FILTER,
             DEVICE_DISCONNECT_ACK: CAP_DEVICE_DISCONNECT_ACK,
             START_BULK_RECEIVING: CAP_BULK_RECEIVING, STOP_BULK_RECEIVING: CAP_BULK_RECEIVING,
             BULK_RECEIVING_STATUS: CAP_BULK_RECEIVING, BUFFERED_BULK_PACKET: CAP_BULK_RECEIVING}
IN_ENDPOINT_AT = {START_INTERRUPT_RECEIVING: 0, STOP_INTERRUPT_RECEIVING: 0,
                  START_BULK_RECEIVING: 8, STOP_BULK_RECEIVING: 4}


def encode(type_: int, id_: int, body: bytes, ids64: bool) -> bytes:
    header = HEADER64 if ids64 else HEADER32
    return header.pack(type_, len(body), id_) + body


def shared_caps(ours: int, peer: int) -> int:
    caps = ours & peer
    return caps if caps & CAP_EP_INFO_MAX_PACKET_SIZE else caps & ~CAP_BULK_STREAMS


def type_header_len(type_: int, caps: int) -> int:
    if type_ == DEVICE_CONNECT:
        return 10 if caps & CAP_CONNECT_DEVICE_VERSION else 8
    if type_ == EP_INFO:
        if caps & CAP_BULK_STREAMS:
            return 288
        return 160 if caps & CAP_EP_INFO_MAX_PACKET_SIZE else 96
    if type_ == BULK_PACKET:
        return 10 if caps & CAP_32BITS_BULK_LENGTH else 8
    return FIXED_HEADER_LEN.get(type_, -1)


def data_length(type_: int, header: bytes) -> tuple[int, int]:
    if type_ == CONTROL_PACKET:
        return header[0], struct.unpack_from("<H", header, 8)[0]
    if type_ == BUFFERED_BULK_PACKET:
        return header[8], struct.unpack_from("<I", header, 4)[0]
    endpoint, _, length = SHORT.unpack_from(header)
    if type_ == BULK_PACKET and len(header) == 10:
        length |= struct.unpack_from("<H", header, 8)[0] << 16
    return endpoint, length


class Reader:
    def __init__(self, our_caps: int = OUR_CAPS, from_guest: bool = True):
        self.our_caps = our_caps
        self.from_guest = from_guest
        self.peer_caps: int | None = None
        self.errors: list[str] = []
        self._buffer = bytearray()
        self._skip = 0

    @property
    def caps(self) -> int:
        return 0 if self.peer_caps is None else shared_caps(self.our_caps, self.peer_caps)

    @property
    def ids64(self) -> bool:
        return bool(self.caps & CAP_64BITS_IDS)

    def feed(self, data: bytes) -> list[tuple[int, int, bytes]]:
        self._buffer += data
        packets = []
        while True:
            if self._skip:
                taken = min(self._skip, len(self._buffer))
                del self._buffer[:taken]
                self._skip -= taken
                if self._skip:
                    return packets
            header = HEADER64 if self.ids64 else HEADER32
            if len(self._buffer) < header.size:
                return packets
            type_, length, id_ = header.unpack_from(self._buffer)
            if length > MAX_LENGTH:
                self.errors.append(f"type {type_} id {id_:#x}: length {length} too long")
                del self._buffer[:header.size]
                self._skip = length
                continue
            if len(self._buffer) < header.size + length:
                return packets
            body = bytes(self._buffer[header.size:header.size + length])
            del self._buffer[:header.size + length]
            problem = self._problem(type_, body)
            if problem:
                self.errors.append(f"type {type_} id {id_:#x} length {length}: {problem}")
            elif type_ == HELLO:
                self.peer_caps = int.from_bytes(body[64:68], "little") if len(body) >= 68 else 0
                packets.append((type_, id_, body))
            else:
                packets.append((type_, id_, body))

    def _problem(self, type_: int, body: bytes) -> str | None:
        if type_ not in EITHER_WAY and type_ not in (FROM_GUEST if self.from_guest else FROM_HOST):
            return "unknown type or wrong direction"
        if type_ == HELLO and self.peer_caps is not None:
            return "second hello, ignored"
        if type_ != HELLO and self.peer_caps is None:
            return "before the hello"
        if type_ in NEEDS_CAP and not self.caps & NEEDS_CAP[type_]:
            return "without its capability"
        header_len = type_header_len(type_, self.caps)
        if len(body) < header_len:
            return "shorter than its type header"
        extra = body[header_len:]
        if type_ in DATA_PACKETS:
            endpoint, length = data_length(type_, body[:header_len])
            data_from_host = bool(endpoint & 0x80)
            if data_from_host == (not self.from_guest):
                return None if len(extra) == length else "data size differs from its length"
            return "data in the wrong direction" if extra else None
        if extra and type_ not in (HELLO, FILTER_FILTER):
            return "data after a type header that takes none"
        if type_ in IN_ENDPOINT_AT and not body[IN_ENDPOINT_AT[type_]] & 0x80:
            return "stream on an OUT endpoint"
        if type_ == INTERFACE_INFO and int.from_bytes(body[:4], "little") > 32:
            return "more than 32 interfaces"
        return None


@dataclass(eq=False)
class Pending:
    type_: int
    id_: int
    header: bytes
    endpoint: int
    length: int
    is_in: bool
    timer: Timer | None = None
    then: tuple[int, ...] = ()


class Connection:
    def __init__(self, server: "UsbredirServer", sock: socket.socket):
        self.server = server
        self.device: Device = server.device
        self.clock: Clock = server.clock
        self.sock = sock
        self.reader = Reader()
        self.outbox: queue.Queue = queue.Queue()
        self.closed = False
        self.plugged = False
        self.want_plug = True
        self.awaiting_ack = False
        self.rejected = False
        self.filter_rules: str | None = None
        self.receiving: dict[int, int] = {}
        self.streams: dict[int, object] = {}
        self.not_before: dict[int, int] = {}
        self.pending: dict[int, Pending] = {}
        self.bulk_waiting: dict[int, deque] = {}
        self.holding: set[int] | None = None
        self.gate = 0
        self.transferred_since_reset = True
        self.dropped = 0
        self.threads = [threading.Thread(target=self._read_loop, name="usbredir reader", daemon=True),
                        threading.Thread(target=self._write_loop, name="usbredir writer", daemon=True)]

    def open(self) -> None:
        self.device.add_listener(self)
        self._send(HELLO, 0, VERSION.ljust(64, b"\0") + struct.pack("<I", OUR_CAPS))
        for thread in self.threads:
            thread.start()

    def close(self) -> None:
        with self.device.lock:
            if self.closed:
                return
            self.closed = True
            self.plugged = False
            self._forget_transfers()
            self.device.remove_listener(self)
            self.device.release(self)
        self.outbox.put(None)
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()
        self.device.record("usbredir", "connection closed")

    def join(self) -> None:
        for thread in self.threads:
            if thread is not threading.current_thread() and thread.ident is not None:
                thread.join(5)

    def _read_loop(self) -> None:
        try:
            while data := self.sock.recv(65536):
                packets = self.reader.feed(data)
                for problem in self.reader.errors:
                    self.device.record("usbredir", f"skipped: {problem}")
                self.reader.errors.clear()
                with self.device.lock:
                    for packet in packets:
                        if self.closed:
                            return
                        try:
                            self._handle(*packet)
                        except Exception:
                            traceback.print_exc(file=sys.stderr)
                            self._fail(*packet)
        except OSError:
            pass
        finally:
            self.close()

    def _write_loop(self) -> None:
        while (packet := self.outbox.get()) is not None:
            try:
                self.sock.sendall(packet)
            except OSError:
                break
        self.close()

    def _send(self, type_: int, id_: int, body: bytes, droppable: bool = False) -> None:
        if self.closed:
            return
        if droppable and self.outbox.qsize() > QUEUE_LIMIT:
            self.dropped += 1
            return
        self.outbox.put(encode(type_, id_, body, self.reader.ids64 and type_ != HELLO))

    def in_ready(self, endpoint: int) -> None:
        if self.closed:
            return
        if endpoint in self.receiving:
            self._pump(endpoint)
        if self.holding is not None:
            self.holding.add(endpoint)
        elif endpoint in self.bulk_waiting:
            self._serve_bulk(endpoint)

    def device_free(self) -> None:
        if not self.closed:
            self._plug_in_if_due()

    def power(self, on: bool) -> None:
        if self.closed:
            return
        self.want_plug = on
        if on:
            self._plug_in_if_due()
        else:
            self._unplug()

    def bounce(self) -> None:
        if self.plugged:
            self._unplug()
            self._plug_in_if_due()

    def _plug_in_if_due(self) -> None:
        if (self.closed or self.reader.peer_caps is None or self.plugged or self.awaiting_ack
                or self.rejected or not self.want_plug or not self.device.powered
                or not self.device.claim(self)):
            return
        self._send_info()
        descriptor = self.device.descriptors.device
        body = struct.pack("<BBBBHH", SPEED_FULL, descriptor[4], descriptor[5], descriptor[6],
                           *struct.unpack_from("<HH", descriptor, 8))
        if self.reader.caps & CAP_CONNECT_DEVICE_VERSION:
            body += descriptor[12:14]
        self._send(DEVICE_CONNECT, 0, body)
        self.plugged = True
        self.transferred_since_reset = True
        self.device.record("usbredir", "device_connect")

    def _unplug(self) -> None:
        if not self.plugged:
            return
        self._send(DEVICE_DISCONNECT, 0, b"")
        self.plugged = False
        self.awaiting_ack = bool(self.reader.caps & CAP_DEVICE_DISCONNECT_ACK)
        self._forget_transfers()
        self.device.record("usbredir", "device_disconnect")
        self.device.release(self)

    def _forget_transfers(self) -> None:
        for pending in self.pending.values():
            if pending.timer is not None:
                pending.timer.cancel()
        self.pending.clear()
        self.bulk_waiting.clear()
        self.receiving.clear()
        self.streams.clear()
        self.not_before.clear()
        self.gate = 0

    def _endpoints(self) -> dict[int, tuple[int, int, int, int]]:
        if not self.device.get_configuration():
            return {}
        return {address: (type_, interval, interface, max_packet)
                for address, type_, interval, interface, max_packet in self.device.descriptors.endpoints()}

    def _send_info(self) -> None:
        interfaces = self.device.descriptors.interfaces() if self.device.get_configuration() else []
        columns = [bytearray(32) for _ in range(4)]
        for slot, interface in enumerate(interfaces):
            for column, value in zip(columns, interface):
                column[slot] = value
        self._send(INTERFACE_INFO, 0, struct.pack("<I", len(interfaces)) + b"".join(columns))
        types, intervals, numbers, max_packets = bytearray(b"\xff" * 32), bytearray(32), bytearray(32), [0] * 32
        types[0] = types[16] = 0
        for address, (type_, interval, interface, max_packet) in self._endpoints().items():
            index = ((address & 0x80) >> 3) | (address & 0x0F)
            types[index], intervals[index], numbers[index] = type_, interval, interface
            max_packets[index] = max_packet & 0x7FF
        body = bytes(types) + bytes(intervals) + bytes(numbers)
        if self.reader.caps & CAP_EP_INFO_MAX_PACKET_SIZE:
            body += struct.pack("<32H", *max_packets)
        if self.reader.caps & CAP_BULK_STREAMS:
            body += bytes(128)
        self._send(EP_INFO, 0, body)

    def _handle(self, type_: int, id_: int, body: bytes) -> None:
        if type_ == HELLO:
            self.device.record("usbredir", f"hello, caps {self.reader.peer_caps:#x}")
            self._plug_in_if_due()
        elif type_ == FILTER_FILTER:
            self.filter_rules = body.split(b"\0")[0].decode("ascii", "replace")
            self.device.record("usbredir", f"filter {self.filter_rules}")
        elif type_ == FILTER_REJECT:
            self.rejected = True
            self.plugged = False
            self._forget_transfers()
            self.device.record("usbredir", "the guest rejected the device")
            self.device.release(self)
        elif type_ == DEVICE_DISCONNECT_ACK:
            self.awaiting_ack = False
            self._plug_in_if_due()
        elif type_ == RESET:
            self._reset()
        elif type_ == SET_CONFIGURATION:
            self._set_configuration(id_, body[0])
        elif type_ == GET_CONFIGURATION:
            self._send(CONFIGURATION_STATUS, id_, bytes(
                [SUCCESS if self.plugged else IOERROR, self.device.get_configuration()]))
        elif type_ == SET_ALT_SETTING:
            self._set_alt_setting(id_, body[0], body[1])
        elif type_ == GET_ALT_SETTING:
            self._get_alt_setting(id_, body[0])
        elif type_ == START_INTERRUPT_RECEIVING:
            self._start_interrupt(id_, body[0])
        elif type_ == STOP_INTERRUPT_RECEIVING:
            if self.plugged:
                self.receiving.pop(body[0], None)
                self.streams.pop(body[0], None)
                self._send(INTERRUPT_RECEIVING_STATUS, id_, bytes([SUCCESS, body[0]]))
        elif type_ in (START_ISO_STREAM, STOP_ISO_STREAM):
            self._send(ISO_STREAM_STATUS, id_, bytes([STALLED, body[0]]))
        elif type_ in (ALLOC_BULK_STREAMS, FREE_BULK_STREAMS):
            endpoints, streams = struct.unpack("<II", body.ljust(8, b"\0"))
            self._send(BULK_STREAMS_STATUS, id_, struct.pack("<IIB", endpoints, streams, INVAL))
        elif type_ in (START_BULK_RECEIVING, STOP_BULK_RECEIVING):
            endpoint = body[IN_ENDPOINT_AT[type_]]
            self._send(BULK_RECEIVING_STATUS, id_, struct.pack("<IBB", int.from_bytes(body[:4], "little"),
                                                               endpoint, STALLED))
        elif type_ == CANCEL_DATA_PACKET:
            self._cancel(id_)
        elif type_ == CONTROL_PACKET:
            self._control(id_, body)
        elif type_ == BULK_PACKET:
            self._bulk(id_, body)
        elif type_ in (INTERRUPT_PACKET, ISO_PACKET):
            self._send(type_, id_, SHORT.pack(body[0], INVAL if self.plugged else IOERROR, 0))

    def _reset(self) -> None:
        if not self.plugged or not self.transferred_since_reset:
            return
        self.transferred_since_reset = False
        for endpoint in sorted(self.receiving):
            self._send(INTERRUPT_RECEIVING_STATUS, 0, bytes([STALLED, endpoint]))
        self.receiving.clear()
        self.streams.clear()
        for pending in list(self.pending.values()):
            self._cancel(pending.id_)
        self.device.reset()

    def _set_configuration(self, id_: int, value: int) -> None:
        current = self.device.get_configuration()
        if not self.plugged:
            status, value = IOERROR, current
        elif value == current:
            status = SUCCESS
        elif self.device.set_configuration(value):
            self.receiving.clear()
            self.streams.clear()
            self.transferred_since_reset = True
            self._send_info()
            status = SUCCESS
        else:
            status, value = IOERROR, current
        self._send(CONFIGURATION_STATUS, id_, bytes([status, value]))

    def _set_alt_setting(self, id_: int, interface: int, alt: int) -> None:
        current = self.device.get_alt_setting(interface) if self.plugged else None
        if not self.plugged:
            status, alt = IOERROR, 0xFF
        elif current is None:
            status, alt = INVAL, 0xFF
        elif self.device.set_alt_setting(interface, alt):
            self.transferred_since_reset = True
            self._send_info()
            status = SUCCESS
        else:
            status, alt = IOERROR, current
        self._send(ALT_SETTING_STATUS, id_, bytes([status, interface, alt]))

    def _get_alt_setting(self, id_: int, interface: int) -> None:
        alt = self.device.get_alt_setting(interface) if self.plugged else None
        status = SUCCESS if alt is not None else INVAL if self.plugged else IOERROR
        self._send(ALT_SETTING_STATUS, id_, bytes([status, interface, 0xFF if alt is None else alt]))

    def _start_interrupt(self, id_: int, endpoint: int) -> None:
        info = self._endpoints().get(endpoint)
        if not self.plugged:
            status = IOERROR
        elif info is None or info[0] != 3 or not info[3]:
            status = STALLED
        elif endpoint in self.receiving:
            status = INVAL
        else:
            status = SUCCESS
        self._send(INTERRUPT_RECEIVING_STATUS, id_, bytes([status, endpoint]))
        if status == SUCCESS:
            self.receiving[endpoint] = 0
            self.streams[endpoint] = object()
            self.not_before.pop(endpoint, None)
            self.transferred_since_reset = True
            self._pump(endpoint)

    def _pump(self, endpoint: int) -> None:
        max_packet = self._endpoints().get(endpoint, (3, 0, 0, 64))[3] or 64
        while endpoint in self.receiving:
            reply = self.device.interrupt_in(endpoint, max_packet)
            if reply is None or reply.kind == HANG:
                return
            if reply.kind == DROP:
                self.bounce()
                return
            if reply.kind != OK:
                del self.receiving[endpoint]
                self.streams.pop(endpoint, None)
                self._send(INTERRUPT_RECEIVING_STATUS, 0, bytes([STATUS_OF.get(reply.kind, IOERROR), endpoint]))
                return
            now = self.clock.now_ms()
            at = max(now + reply.delay_ms, self.not_before.get(endpoint, now))
            if at > now:
                self.not_before[endpoint] = at
                stream = self.streams.get(endpoint)
                self.clock.call_at(at, lambda data=reply.data: self._later_fragment(endpoint, data, stream))
            else:
                self._send_fragment(endpoint, reply.data)
            if not reply.data:
                return

    def _later_fragment(self, endpoint: int, data: bytes, stream: object) -> None:
        with self.device.lock:
            if self.streams.get(endpoint) is stream:
                self._send_fragment(endpoint, data)

    def _send_fragment(self, endpoint: int, data: bytes) -> None:
        if self.closed or endpoint not in self.receiving:
            return
        id_ = self.receiving[endpoint]
        self.receiving[endpoint] = id_ + 1
        self._send(INTERRUPT_PACKET, id_, SHORT.pack(endpoint, SUCCESS, len(data)) + data, droppable=True)

    def _control(self, id_: int, body: bytes) -> None:
        header, data = body[:10], body[10:]
        endpoint, request, request_type, _, value, index, length = CONTROL.unpack(header)
        pending = Pending(CONTROL_PACKET, id_, header, endpoint, length, bool(request_type & 0x80))
        if not self.plugged:
            self._answer(pending, IOERROR)
        elif endpoint not in (0x00, 0x80):
            self._answer(pending, INVAL)
        else:
            self.transferred_since_reset = True
            self._settle(pending, self.device.control(SETUP.pack(request_type, request, value, index, length), data))

    def _bulk(self, id_: int, body: bytes) -> None:
        header_len = type_header_len(BULK_PACKET, self.reader.caps)
        header, data = body[:header_len], body[header_len:]
        endpoint, length = data_length(BULK_PACKET, header)
        pending = Pending(BULK_PACKET, id_, header, endpoint, length, bool(endpoint & 0x80))
        info = self._endpoints().get(endpoint)
        if not self.plugged:
            self._answer(pending, IOERROR)
        elif info is None or info[0] != 2:
            self._answer(pending, INVAL)
        elif pending.is_in:
            self.transferred_since_reset = True
            self.pending[id_] = pending
            self.bulk_waiting.setdefault(endpoint, deque()).append(pending)
            self._serve_bulk(endpoint)
        else:
            self.transferred_since_reset = True
            self.holding = set()
            try:
                reply = self.device.bulk_out(endpoint, data)
            finally:
                held, self.holding = self.holding, None
            if held:
                pending.then = tuple(sorted(held))
                self.gate += 1
            self._settle(pending, reply)

    def _serve_bulk(self, endpoint: int) -> None:
        waiting = self.bulk_waiting.get(endpoint)
        while waiting and not self.gate:
            pending = waiting[0]
            reply = self.device.bulk_in(endpoint, pending.length)
            if reply is None:
                return
            waiting.popleft()
            self._settle(pending, reply)

    def _settle(self, pending: Pending, reply: Reply) -> None:
        self.pending[pending.id_] = pending
        if reply.kind == HANG:
            if pending.type_ == CONTROL_PACKET:
                pending.timer = self.clock.call_later(
                    CONTROL_TIMEOUT_MS, lambda: self._later(pending, lambda: self._time_out(pending)))
        elif reply.delay_ms > 0:
            pending.timer = self.clock.call_later(
                reply.delay_ms, lambda: self._later(pending, lambda: self._complete(pending, reply)))
        else:
            self._complete(pending, reply)

    def _later(self, pending: Pending, finish) -> None:
        with self.device.lock:
            if not self.closed and self.pending.get(pending.id_) is pending:
                finish()

    def _time_out(self, pending: Pending) -> None:
        del self.pending[pending.id_]
        self._answer(pending, TIMEOUT)

    def _complete(self, pending: Pending, reply: Reply) -> None:
        del self.pending[pending.id_]
        if reply.kind == DROP:
            self._answer(pending, IOERROR)
            self.bounce()
            return
        status = STATUS_OF.get(reply.kind, IOERROR)
        if status not in (SUCCESS, BABBLED):
            self._answer(pending, status)
        elif pending.is_in:
            data = reply.data if status == BABBLED else reply.data[:pending.length]
            self._answer(pending, status, data, len(data))
        else:
            self._answer(pending, status, b"", reply.actual or pending.length)

    def _cancel(self, id_: int) -> None:
        pending = self.pending.pop(id_, None)
        if pending is None:
            return
        if pending.timer is not None:
            pending.timer.cancel()
        waiting = self.bulk_waiting.get(pending.endpoint)
        if waiting and pending in waiting:
            waiting.remove(pending)
        self._answer(pending, CANCELLED)

    def _answer(self, pending: Pending, status: int, data: bytes = b"", length: int = 0) -> None:
        if pending.type_ == CONTROL_PACKET:
            endpoint, request, request_type, _, value, index, _ = CONTROL.unpack(pending.header)
            header = CONTROL.pack(endpoint, request, request_type, status, value, index, length)
        elif len(pending.header) == 10:
            header = BULK10.pack(pending.endpoint, status, length & 0xFFFF, 0, length >> 16)
        else:
            header = BULK8.pack(pending.endpoint, status, length & 0xFFFF, 0)
        self._send(pending.type_, pending.id_, header + data)
        if pending.then:
            then, pending.then = pending.then, ()
            self.gate = max(0, self.gate - 1)
            for endpoint in sorted(set(then) | set(self.bulk_waiting)):
                if endpoint in self.bulk_waiting:
                    self._serve_bulk(endpoint)

    def _fail(self, type_: int, id_: int, body: bytes) -> None:
        if type_ not in (CONTROL_PACKET, BULK_PACKET) or self.closed:
            return
        pending = self.pending.pop(id_, None)
        if pending is not None:
            if pending.timer is not None:
                pending.timer.cancel()
            waiting = self.bulk_waiting.get(pending.endpoint)
            if waiting and pending in waiting:
                waiting.remove(pending)
        elif type_ == CONTROL_PACKET:
            header = body[:10]
            endpoint, _, request_type, _, _, _, length = CONTROL.unpack(header)
            pending = Pending(type_, id_, header, endpoint, length, bool(request_type & 0x80))
        else:
            header = body[:type_header_len(BULK_PACKET, self.reader.caps)]
            endpoint, length = data_length(BULK_PACKET, header)
            pending = Pending(type_, id_, header, endpoint, length, bool(endpoint & 0x80))
        self._answer(pending, IOERROR)


class UsbredirServer:
    name = "usbredir"

    def __init__(self, device: Device, clock: Clock, port: int = 47011):
        self.device = device
        self.clock = clock
        self.port = port
        self.connection: Connection | None = None
        self._listening: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None

    @property
    def attached(self) -> bool:
        connection = self.connection
        return connection is not None and not connection.closed and connection.plugged

    def start(self) -> None:
        listening = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listening.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listening.bind(("127.0.0.1", self.port))
        listening.listen(4)
        self.port = listening.getsockname()[1]
        self._listening = listening
        self._accept_thread = threading.Thread(target=self._accept_loop, name="usbredir accept", daemon=True)
        self._accept_thread.start()

    def stop(self) -> None:
        listening, self._listening = self._listening, None
        if listening is not None:
            try:
                listening.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            listening.close()
        if self._accept_thread is not None:
            self._accept_thread.join(5)
            self._accept_thread = None
        self._replace(None)

    def disconnect(self) -> None:
        with self.device.lock:
            if self.connection is not None:
                self.connection.bounce()

    def _accept_loop(self) -> None:
        while (listening := self._listening) is not None:
            try:
                sock, address = listening.accept()
            except OSError:
                return
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self.device.record("usbredir", f"connection from {address[0]}:{address[1]}")
            self._replace(Connection(self, sock))

    def _replace(self, connection: Connection | None) -> None:
        with self.device.lock:
            old, self.connection = self.connection, connection
            if connection is not None:
                connection.open()
        if old is not None:
            old.close()
            old.join()
