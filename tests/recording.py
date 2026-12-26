"""Records a virtual device on a clock the test holds, in the form the collector writes."""

import json
import struct

from devices.octo.reports import checksum_ok, sealed
from recorder.usbfs import reports as listed
from recorder.walk import dump_json
from virtual_devices import reactions, recorded
from virtual_devices.descriptors import HANG, HID, INTERFACE, OK
from virtual_devices.families import FEATURE, OUTPUT, family

DAY = "2026-12-23"


def edited(settings, *edits):
    """A settings report with these words or bytes (offset, value) in it, sealed again."""
    data = bytearray(settings)
    for offset, value in edits:
        value = bytes(value) if isinstance(value, (bytes, tuple, list)) else (value & 0xFFFF).to_bytes(2, "big")
        data[offset:offset + len(value)] = value
    return sealed(data) if checksum_ok(settings) else bytes(data)


class Recording:
    """Listens to a device like a USB server, sends writes and keeps what follows."""

    def __init__(self, device, clock, key):
        self.device, self.clock, self.key = device, clock, key
        self.interface, self.steps, self.heard = device.descriptors.hid_interface, [], []
        self.polled = family(key).status[0] == FEATURE
        device.add_listener(self)
        self.features = {id_: self.read(id_) for id_ in (family(key).settings, family(key).names) if id_ and self.read(id_)}

    def power(self, on):
        pass

    def in_ready(self, endpoint):
        while endpoint == self.device.status_endpoint and (reply := self.device.interrupt_in(endpoint, 4096)):
            self.heard.append((self.clock.now_ms(), reply.data))

    def ask(self, type_, request, value, index, data=b""):
        return self.device.control(struct.pack("<BBHHH", type_, request, value, index, len(data) or 4096), data)

    def read(self, id_):
        return self.ask(0xA1, 1, FEATURE << 8 | id_, self.interface).data

    def wait(self, ms):
        """Let time pass. A device that only answers is asked for its status once a second."""
        for left in range(ms, 0, -1000) if self.polled else ():
            self.clock.advance(min(left, 1000))
            self.heard.append((self.clock.now_ms(), self.read(family(self.key).status[1])))
        self.clock.advance(0 if self.polled else ms)

    def listen(self, ms):
        """The recorded stream, before any write."""
        self.wait(ms)
        self.stream, self.heard = self.heard, []
        self.began = self.clock.now_ms()

    def write(self, test, data, ms, kind="feature", took=None, again=None):
        """Send one write, then listen for `ms`. `took` replaces the time to the answer. Like the collector, repeat a
        packet every `again` ms without a line of its own."""
        at = self.clock.now_ms()
        self.heard = []
        if kind == "bulk":
            reply = self.device.bulk_out(self.device.packet_endpoint, data)
        else:
            reply = self.ask(0x21, 9, (FEATURE if kind == "feature" else OUTPUT) << 8 | data[0], self.interface, data)
        answer = {OK: "ok", HANG: "none"}.get(reply.kind, "refused")
        back = self.read(data[0]) if kind == "feature" and data[0] in self.features else None
        while again and ms > again:
            self.wait(again)
            ms -= again
            self.device.bulk_out(self.device.packet_endpoint, data)
        self.wait(ms)
        number = 1 + sum(step.test == test for step in self.steps)
        self.steps.append(reactions.Step(test, number, at - self.began, kind, data, answer, reply.delay_ms if took is None else took,
                                         back, [(now - at, report) for now, report in self.heard]))

    def save(self, root, unit=1, **about):
        """Write the folder `<model>-<firmware>[-<unit>]` under `root`."""
        firmware = self.device.options.firmware
        folder = root / recorded.folder_name(self.key, firmware, unit)
        folder.mkdir()
        descriptors = self.device.descriptors
        (folder / "usb-descriptors.bin").write_bytes(descriptors.device + descriptors.configuration)
        for number, data in descriptors.strings.items():
            (folder / f"string{number}.bin").write_bytes(data)
        inside, reports = None, {}
        for part in descriptors._walk():
            inside = part[2] if part[1] == INTERFACE else inside
            if part[1] == HID:
                data = self.ask(0x81, 6, 0x2200, inside).data
                (folder / f"hid-report-descriptor-{inside}.bin").write_bytes(data)
                reports[str(inside)] = [[*report, size] for report, size in sorted(listed(data).items())]
        for id_, data in self.features.items():
            (folder / f"feature-{id_:02x}.bin").write_bytes(data)
        known = family(self.key)
        first, last, lines = self.stream[0][0], b"", []
        for at, data in self.stream:
            what = [[n, new] for n, _, new in reactions.differences(last, data)] if last else data.hex()
            lines.append(json.dumps([at - first, what]) + "\n")
            last = data
        (folder / "status.jsonl").write_text("".join(lines))
        device = {
            "format": 2, "name": descriptors.strings[2][2:].decode("utf-16-le"),
            "product": int.from_bytes(descriptors.device[10:12], "little"), "firmware": firmware, "model": self.key, "unit": unit,
            "interface": self.interface, "reports": reports, "firmware_offset": known.firmware,
            "serial_offset": known.serial, "save_kind": "feature" if known.save and known.save[0] == FEATURE else "output",
            "software": "", "recorded": DAY, "statuses": len(self.stream), "made_with": "a test", **about}
        (folder / "device.json").write_text(dump_json(recorded.completed(device, self.stream, self.features)))
        if self.steps:
            reactions.write(folder, self.steps, "0.6.0", DAY)
        return folder
