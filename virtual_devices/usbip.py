import socket
import struct
import sys
import threading
import traceback
from collections import deque
from queue import Queue

from .clock import Clock
from .descriptors import BABBLE, DROP, ERROR, HANG, STALL, Reply
from devices.octo.device import Device

BUSID, BUSNUM, DEVNUM, USBIP_VERSION = "99-1", 99, 1, 0x0111
OP_REQ_DEVLIST, OP_REP_DEVLIST = 0x8005, 0x0005
OP_REQ_IMPORT, OP_REP_IMPORT = 0x8003, 0x0003
CMD_SUBMIT, CMD_UNLINK, RET_SUBMIT, RET_UNLINK = 1, 2, 3, 4
EPIPE, ECONNRESET, EOVERFLOW, EPROTO = -32, -104, -75, -71
ST_OK, ST_DEV_BUSY, ST_NODEV = 0, 2, 4
SPEED_FULL = 2
INTERRUPT = 3
MAX_TRANSFER = 1 << 20
MAX_ISO_PACKETS = 1024

OP_HEADER = struct.Struct(">HHI")
URB_HEADER = struct.Struct(">IIIII")
SUBMIT_FIELDS = struct.Struct(">Iiiii8s")
RECORD = struct.Struct(">256s32sIIIHHHBBBBBB")
STATUS = {STALL: EPIPE, ERROR: EPROTO, BABBLE: EOVERFLOW}


def recv_exact(sock: socket.socket, count: int) -> bytes | None:
    data = bytearray()
    while len(data) < count:
        chunk = sock.recv(count - len(data))
        if not chunk:
            return None
        data += chunk
    return bytes(data)


def device_record(device: Device, busid: str = BUSID, busnum: int = BUSNUM, devnum: int = DEVNUM) -> bytes:
    descriptor = device.descriptors.device
    vendor, product, release = struct.unpack_from("<HHH", descriptor, 8)
    return RECORD.pack(f"/sys/devices/virtual_octo/usb{busnum}/{busid}".encode(), busid.encode(),
                       busnum, devnum, SPEED_FULL, vendor, product, release,
                       descriptor[4], descriptor[5], descriptor[6], device.get_configuration(),
                       descriptor[17], len(device.descriptors.interfaces()))


def interface_entries(device: Device) -> bytes:
    return b"".join(bytes([cls, sub, proto, 0]) for _, cls, sub, proto in device.descriptors.interfaces())


def ret_submit(seqnum: int, status: int, actual: int, data: bytes) -> bytes:
    return URB_HEADER.pack(RET_SUBMIT, seqnum, 0, 0, 0) + struct.pack(">iiiii", status, actual, 0, 0, 0) + bytes(8) + data


def ret_unlink(seqnum: int, status: int) -> bytes:
    return URB_HEADER.pack(RET_UNLINK, seqnum, 0, 0, 0) + struct.pack(">i", status) + bytes(24)


class Connection:
    def __init__(self, server: "UsbipServer", sock: socket.socket):
        self.server = server
        self.device = server.device
        self.sock = sock
        self.outbox: Queue[bytes | None] = Queue()
        self.routes = {address: kind for address, kind, *_ in self.device.descriptors.endpoints()}
        self.waiting = {address: deque() for address in self.routes if address & 0x80}
        self.held = {}
        self.not_before: dict[int, int] = {}
        self.gating: set[int] = set()
        self.signalled: set[int] = set()
        self.submitting = False
        self.alive = True
        self.reader: threading.Thread | None = None

    def in_ready(self, endpoint: int) -> None:
        if self.submitting:
            self.signalled.add(endpoint)
        elif self.alive and endpoint in self.waiting:
            self.drain(endpoint)

    def power(self, on: bool) -> None:
        if not on:
            self.close()

    def send(self, packet: bytes) -> None:
        if self.alive:
            self.outbox.put(packet)

    def close(self) -> None:
        if not self.alive:
            return
        self.alive = False
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.outbox.put(None)

    def write_loop(self) -> None:
        while (packet := self.outbox.get()) is not None:
            try:
                self.sock.sendall(packet)
            except OSError:
                with self.device.lock:
                    self.close()
                return

    def serve(self) -> None:
        self.reader = threading.current_thread()
        writer = threading.Thread(target=self.write_loop, name="usbip writer", daemon=True)
        writer.start()
        try:
            self.read_loop()
        except OSError:
            pass
        finally:
            self.finish(writer)

    def read_loop(self) -> None:
        while self.alive:
            header = recv_exact(self.sock, 48)
            if header is None:
                return
            command, seqnum, _, direction, ep = URB_HEADER.unpack_from(header)
            if command == CMD_SUBMIT:
                _, length, _, packets, _, setup = SUBMIT_FIELDS.unpack_from(header, 20)
                if not 0 <= length <= MAX_TRANSFER or packets > MAX_ISO_PACKETS:
                    self.device.record("refused", f"usbip submit of {length} bytes, {packets} packets")
                    return
                data = recv_exact(self.sock, length) if direction == 0 else b""
                if data is None or packets > 0 and recv_exact(self.sock, 16 * packets) is None:
                    return
                with self.device.lock:
                    try:
                        self.submit(seqnum, direction, ep, length, setup, data)
                    except Exception:
                        traceback.print_exc(file=sys.stderr)
                        self.fail(seqnum)
            elif command == CMD_UNLINK:
                with self.device.lock:
                    self.unlink(seqnum, struct.unpack_from(">I", header, 20)[0])
            else:
                self.device.record("refused", f"usbip command {command}")
                return

    def finish(self, writer: threading.Thread) -> None:
        with self.device.lock:
            self.close()
            self.device.remove_listener(self)
            for timer in self.held.values():
                if timer is not None:
                    timer.cancel()
            self.held.clear()
            for urbs in self.waiting.values():
                urbs.clear()
            if self.server._connection is self:
                self.server._connection = None
            self.device.release(self)
            self.device.record("detach", "usbip connection closed")
        writer.join(2)
        self.sock.close()

    def submit(self, seqnum: int, direction: int, ep: int, length: int, setup: bytes, data: bytes) -> None:
        address = ep | (0x80 if direction else 0)
        self.submitting = True
        self.signalled = set()
        try:
            if ep == 0:
                reply = self.device.control(setup, data)
            elif address in self.waiting:
                self.waiting[address].append((seqnum, length))
                reply = None
            elif address in self.routes:
                reply = self.device.bulk_out(address, data)
            else:
                reply = Reply(STALL)
            if reply is not None:
                self.answer(seqnum, direction, length, len(data), reply, ep and address)
                if ep != 0 and not direction and self.held.get(seqnum) is not None and self.signalled:
                    self.gating.add(seqnum)
        finally:
            self.submitting = False
        for endpoint in self.waiting:
            self.drain(endpoint)

    def drain(self, endpoint: int) -> None:
        interrupt = self.routes[endpoint] == INTERRUPT
        pull = self.device.interrupt_in if interrupt else self.device.bulk_in
        urbs = self.waiting[endpoint]
        while self.alive and urbs and (interrupt or not self.gating):
            seqnum, length = urbs[0]
            reply = pull(endpoint, length)
            if reply is None:
                return
            urbs.popleft()
            self.answer(seqnum, 1, length, 0, reply, endpoint)

    def answer(self, seqnum: int, direction: int, length: int, sent: int, reply: Reply, pipe: int = 0) -> None:
        if reply.kind == DROP:
            self.close()
            return
        if reply.kind == HANG:
            self.held[seqnum] = None
            return
        status = STATUS.get(reply.kind, 0)
        data = reply.data[:length] if direction else b""
        if direction:
            actual = len(data)
        else:
            actual = 0 if status else reply.actual or sent
        packet = ret_submit(seqnum, status, actual, data)
        now = self.server.clock.now_ms()
        at = now + reply.delay_ms
        if pipe:
            at = max(at, self.not_before.get(pipe, now))
        if at > now:
            if pipe:
                self.not_before[pipe] = at
            self.held[seqnum] = self.server.clock.call_at(at, lambda: self.release(seqnum, packet))
        else:
            self.send(packet)

    def release(self, seqnum: int, packet: bytes) -> None:
        with self.device.lock:
            if self.held.pop(seqnum, False) is not False:
                self.send(packet)
            self.ungate(seqnum)

    def ungate(self, seqnum: int) -> None:
        if seqnum in self.gating:
            self.gating.discard(seqnum)
            for endpoint in self.waiting:
                self.drain(endpoint)

    def fail(self, seqnum: int) -> None:
        timer = self.held.pop(seqnum, None)
        if timer is not None:
            timer.cancel()
        for urbs in self.waiting.values():
            for urb in list(urbs):
                if urb[0] == seqnum:
                    urbs.remove(urb)
        self.send(ret_submit(seqnum, EPROTO, 0, b""))
        self.ungate(seqnum)

    def unlink(self, seqnum: int, victim: int) -> None:
        found = victim in self.held
        if found:
            timer = self.held.pop(victim)
            if timer is not None:
                timer.cancel()
            self.ungate(victim)
        for urbs in self.waiting.values():
            for urb in urbs:
                if urb[0] == victim:
                    urbs.remove(urb)
                    found = True
                    break
        self.send(ret_unlink(seqnum, ECONNRESET if found else 0))


class UsbipServer:
    name = "usbip"

    def __init__(self, device: Device, clock: Clock, port: int = 3241,
                 busid: str = BUSID, busnum: int = BUSNUM, devnum: int = DEVNUM):
        self.device = device
        self.clock = clock
        self.port = port
        self.busid = busid
        self.busnum = busnum
        self.devnum = devnum
        self._connection: Connection | None = None
        self._listener: socket.socket | None = None
        self._acceptor: threading.Thread | None = None
        self._stopping = threading.Event()

    @property
    def attached(self) -> bool:
        connection = self._connection
        return connection is not None and connection.alive

    def start(self) -> None:
        self._stopping.clear()
        self._listener = socket.create_server(("127.0.0.1", self.port))
        self._listener.settimeout(0.5)
        self.port = self._listener.getsockname()[1]
        self._acceptor = threading.Thread(target=self._accept_loop, name="usbip accept", daemon=True)
        self._acceptor.start()

    def stop(self) -> None:
        self._stopping.set()
        if self._listener is not None:
            try:
                self._listener.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._listener.close()
        with self.device.lock:
            connection = self._connection
            if connection is not None:
                connection.close()
        for thread in (self._acceptor, connection and connection.reader):
            if thread is not None and thread is not threading.current_thread():
                thread.join(2)
        self._listener = self._acceptor = None

    def disconnect(self) -> None:
        with self.device.lock:
            if self._connection is not None:
                self._connection.close()

    def _accept_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                sock, _ = self._listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            sock.settimeout(None)
            threading.Thread(target=self._handle, args=(sock,), name="usbip reader", daemon=True).start()

    def _handle(self, sock: socket.socket) -> None:
        connection = None
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            header = recv_exact(sock, OP_HEADER.size)
            code = OP_HEADER.unpack(header)[1] if header else None
            if code == OP_REQ_DEVLIST:
                sock.sendall(self._devlist())
            elif code == OP_REQ_IMPORT:
                wanted = recv_exact(sock, 32)
                if wanted is not None:
                    connection, reply = self._import(wanted.split(b"\0", 1)[0].decode(errors="replace"), sock)
                    sock.sendall(reply)
        except OSError:
            pass
        if connection is not None:
            connection.serve()
        else:
            sock.close()

    def _devlist(self) -> bytes:
        with self.device.lock:
            if not self.device.powered or self.attached or self.device.owner is not None:
                return OP_HEADER.pack(USBIP_VERSION, OP_REP_DEVLIST, ST_OK) + struct.pack(">I", 0)
            return (OP_HEADER.pack(USBIP_VERSION, OP_REP_DEVLIST, ST_OK) + struct.pack(">I", 1)
                    + device_record(self.device, self.busid, self.busnum, self.devnum)
                    + interface_entries(self.device))

    def _import(self, wanted: str, sock: socket.socket) -> tuple[Connection | None, bytes]:
        with self.device.lock:
            if wanted != self.busid or not self.device.powered:
                return None, OP_HEADER.pack(USBIP_VERSION, OP_REP_IMPORT, ST_NODEV)
            connection = Connection(self, sock)
            if self.attached or not self.device.claim(connection):
                return None, OP_HEADER.pack(USBIP_VERSION, OP_REP_IMPORT, ST_DEV_BUSY)
            self._connection = connection
            self.device.add_listener(connection)
            self.device.record("attach", f"usbip import of {wanted}")
            return connection, (OP_HEADER.pack(USBIP_VERSION, OP_REP_IMPORT, ST_OK)
                                + device_record(self.device, self.busid, self.busnum, self.devnum))
