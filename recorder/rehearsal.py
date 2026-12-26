"""A virtual device in the place of a real one, to try the recorder without hardware."""

import queue
import struct

from virtual_devices.clock import RealClock
from virtual_devices.descriptors import OK, STALL
from virtual_devices.models import create


class VirtualUsb:
    """Answers like `usbfs.Usb`, from a model of this repository. Notes every write it is asked for."""

    def __init__(self, key="octo", number=1, firmware=None):
        self.clock = RealClock()
        self.model = create(self.clock, key, number, firmware)
        self.device, self.configuration = self.model.descriptors.device, self.model.descriptors.configuration
        self.written = []
        self.ready = queue.Queue()
        self.model.add_listener(self)
        self.clock.start()

    def in_ready(self, endpoint):
        self.ready.put(endpoint)

    def device_free(self):
        pass

    def power(self, on):
        pass

    def read(self, request_type, request, value, index, length, timeout_ms=2000):
        if not request_type & 0x80:
            self.written.append((request_type, request, value, index))
        reply = self.model.control(struct.pack("<BBHHH", request_type, request, value, index, length))
        if reply.kind != OK:
            raise OSError(32 if reply.kind == STALL else 5, reply.kind)
        return reply.data

    def receive(self, endpoint, length, timeout_ms=2500):
        try:
            while self.ready.get(timeout=timeout_ms / 1000) != endpoint:
                pass
        except queue.Empty:
            return None
        data = b""
        while len(data) < length:
            reply = self.model.interrupt_in(endpoint, 64)
            if reply is None or not reply.data:
                break
            data += reply.data
            if len(reply.data) < 64:
                break
        return data

    def close(self):
        self.clock.stop()
        self.model.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
