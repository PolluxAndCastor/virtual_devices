"""Checks a recording: its form, its serial placeholder, and that a virtual device answers exactly what the files hold.

`python3 -m virtual_devices check <folder>...` prints what it checked. The unit tests run it for every folder in
`fixtures/` and every file in `setups/`.
"""

import json
import re
import struct
from collections import Counter, deque
from contextlib import contextmanager

from devices.octo.device import Options
from devices.octo.reports import checksum_ok
from . import fit, reactions, recorded
from .clock import ManualClock
from .descriptors import BOS, CONFIGURATION, DEVICE, GET_DESCRIPTOR, HID_GET_REPORT, HID_REPORT, HID_SET_REPORT, INTERFACE, OK, STRING
from .families import FEATURE, INPUT, OUTPUT
from .models import CATALOG
from .playback import ANSWERS, RecordedDevice

FILES = re.compile(r"(usb-descriptors|string\d+|bos|msos20|hid-report-descriptor-\d+|feature-[0-9a-f]{2})\.bin"
                   r"|(status|pages|settings|reactions)\.jsonl|(device|session|fit)\.json|README\.md")
FIRST_KEYS = {"name", "product", "firmware", "interface", "reports", "firmware_offset", "serial_offset", "save_kind",
              "software", "recorded", "statuses"}
KEYS = FIRST_KEYS | {"format", "model", "unit", "byteorder", "serial_size", "status", "settings", "names", "save", "checksum",
                     "changed", "missing", "made_with"}
MAY = {"counters", "packets"}
WHY = {"serial", "key", "name", "picture", "unexplained"}
DAY = re.compile(r"\d{4}-\d\d-\d\d")
OUTPUTS = {"fan", "pump", "shared", "empty", "unsure"}
SAID = {"alarms", "display", "light", "sensors", "flow", "strips", "signal"}


class Findings:
    """Counts what was looked at and collects what is wrong."""

    def __init__(self):
        self.done, self.problems = Counter(), []

    def of(self, what, fine, problem):
        self.done[what] += 1
        if not fine:
            self.problems.append(problem)
        return fine


def check(folder):
    """Returns how much of what was checked. Raises ValueError with everything that is wrong."""
    found = Findings()
    try:
        device = form(folder, found)
        if not found.problems:
            play(folder, device, found)
        if (folder / fit.FILE).is_file():
            found.done["fitted outputs"] = sum(part is not None for part in fit.load(folder)["parts"])
    except (KeyError, TypeError, IndexError, StopIteration, UnicodeDecodeError, OSError, ValueError) as error:
        found.problems.append(f"{type(error).__name__}: {error}")
    if found.problems:
        raise ValueError("\n".join(dict.fromkeys(found.problems)))
    return dict(found.done)


def form(folder, found):
    for path in sorted(folder.iterdir()):
        found.of("files", path.is_file() and FILES.fullmatch(path.name), f"{path.name} does not belong in a recording")
        if path.suffix == ".jsonl":
            for line in path.read_text().splitlines():
                json.loads(line)
    given, device = recorded.about(folder), recorded.described(folder)
    known, may = (KEYS, MAY) if "format" in given else (FIRST_KEYS, set())
    listed = {(kind, id_): size for kind, id_, size in device["reports"][str(device["interface"])]}
    size = {(FEATURE, id_): len(data) for id_, data in recorded.features(folder).items()}
    status = device["status"]
    status_key = FEATURE if status["kind"] == "feature" else INPUT, status["id"]
    for fine, problem in (
        (given.get("format", 1) in (1, 2), "device.json has an unknown format"),
        (given.keys() - may == known, f"device.json: missing or unknown keys {', '.join(sorted((given.keys() - may) ^ known))}"),
        (device["model"] in CATALOG, f"no model is called {device['model']!r}"),
        (folder.name == recorded.folder_name(*recorded.identity(device)), "the folder is not named after its model, firmware and unit"),
        (DAY.fullmatch(device["recorded"]), "the date is not written as 2026-12-23"),
        (device["byteorder"] in ("big", "little") and device["serial_size"] in (2, 4), "device.json: byte order or serial size"),
        (status["kind"] in ("input", "feature") and status["period_ms"] > 0, "device.json: status"),
        (device["checksum"] in ("crc16_usb", "none"), "device.json: checksum"),
        (all(device[name] is None or (FEATURE, device[name]) in size for name in ("settings", "names")),
         "settings or names have no file"),
        (all(listed.get(key) == length for key, length in size.items()), "a feature report has another length than listed"),
        (all(p["kind"] in ("bulk", "output") and p["length"] > 0 for p in device["packets"]), "device.json: packets"),
        (all(place["why"] in WHY and place["length"] > 0 for place in device["changed"]), "device.json: changed"),
        (all(gap.keys() == {"what", "why"} for gap in device["missing"]), "device.json: missing"),
    ):
        found.of("format", fine, problem)
    if device["checksum"] == "crc16_usb" and device["settings"] is not None:
        found.of("format", checksum_ok(recorded.features(folder)[device["settings"]]), "the settings carry no valid checksum")
    for place in device["changed"]:
        kind, id_ = place["report"]
        length = listed.get((kind, id_), 0)
        found.of("replaced places", place["offset"] + place["length"] <= length, f"a replaced place lies outside report {id_}")
    stream = recorded.statuses(folder)
    found.of("format", len(stream) == device["statuses"], "device.json counts other status reports than status.jsonl holds")
    found.of("format", stream or device["missing"], "there are no status reports, and device.json does not say why")
    found.of("format", all(len(data) == listed.get(status_key) and data[0] == status["id"] for _, data in stream),
             "a status report has another ID or length than listed")
    found.of("format", all(before[0] <= after[0] for before, after in zip(stream, stream[1:])), "the status times go back")
    serials(folder, device, stream, found)
    if (folder / "reactions.jsonl").is_file():
        steps, count, length = reactions.read(folder)[1], Counter(), listed.get(status_key)
        for step in steps:
            count[step.test] += 1
            where, times = f"reaction {step.test} {step.step}", [at for at, _ in step.status]
            for fine, problem in (
                (step.step == count[step.test], "is not numbered from 1 on within its test"),
                (times == sorted(times) and min(times, default=0) >= 0, "has status reports that go back in time"),
                (all(len(data) == length and data[0] == status["id"] for _, data in step.status), "has a status of another length or ID"),
                (all(placeholder(device, data) is not None for _, data in step.status), "shows another serial number"),
                (step.kind == "feature" or step.read is None, "reads back a packet"),
            ):
                found.of("format", fine, f"{where} {problem}")
        for step, after in zip(steps, steps[1:]):
            found.of("format", step.at + max((at for at, _ in step.status), default=0) <= after.at,
                     f"reaction {step.test} {step.step} has a status report from after the next write")
    return device


def serials(folder, device, stream, found):
    index = (folder / "usb-descriptors.bin").read_bytes()[16]
    text = (folder / f"string{index}.bin").read_bytes()[2:].decode("utf-16-le") if index else None
    found.of("serial numbers", text is None or recorded.is_placeholder(text), "the USB serial number is not a placeholder")
    if device["serial_offset"] is not None:
        first = placeholder(device, stream[0][1]) if stream else None
        for _, data in stream:
            words = placeholder(device, data)
            found.of("serial numbers", words and words == first and (
                text is None or text.startswith("-".join(f"{word:05}" for word in words))),
                "a status report shows another serial number than the placeholder")


def placeholder(device, data):
    """The words where the status carries the serial number, or None if they are not a placeholder."""
    if device["serial_offset"] is None:
        return ()
    if len(data) < device["serial_offset"] + device["serial_size"]:
        return None
    words = struct.unpack_from((">" if device["byteorder"] == "big" else "<") + "H" * (device["serial_size"] // 2),
                               data, device["serial_offset"])
    if len(words) == 1:
        return words if 10000 <= words[0] < 10100 else None
    return words if words[0] == 10000 and 1 <= words[1] < 100 else None


def play(folder, device, found):
    """Ask a virtual device for everything the files hold. Two rounds of the status, so the start over is seen too.
    Another one gets the recorded writes."""
    with virtual_device(folder) as (virtual, clock):
        descriptors(folder, virtual, found)
        features(folder, virtual, found)
        status(folder, device, virtual, clock, found)
        writes(folder, device, virtual, found)
    if (folder / "reactions.jsonl").is_file():
        with virtual_device(folder) as (virtual, clock):
            Reacting(folder, device, virtual, clock, found).play()


@contextmanager
def virtual_device(folder):
    model = recorded.build(folder)
    index = (folder / "usb-descriptors.bin").read_bytes()[16]
    serial = (folder / f"string{index}.bin").read_bytes()[2:].decode("utf-16-le") if index else "10000-00001"
    clock = ManualClock()
    virtual = RecordedDevice(clock, Options(firmware=model["firmware"], serial=serial if "-" in serial else f"{serial}-00000"), model)
    try:
        yield virtual, clock
    finally:
        virtual.close()


def ask(virtual, type_, request, value, index, length, data=b""):
    return virtual.control(struct.pack("<BBHHH", type_, request, value, index, length), data)


def report(virtual, kind, id_, length, data=None):
    reading = data is None
    return ask(virtual, 0xA1 if reading else 0x21, HID_GET_REPORT if reading else HID_SET_REPORT, kind << 8 | id_,
               virtual.model["interface"], length, data or b"")


def descriptors(folder, virtual, found):
    raw = (folder / "usb-descriptors.bin").read_bytes()
    wanted = [(0x80, DEVICE << 8, 0, raw[:18]), (0x80, CONFIGURATION << 8, 0, raw[18:])]
    for path in folder.glob("string*.bin"):
        number = int(path.stem[6:])
        wanted.append((0x80, STRING << 8 | number, 0x0409 if number else 0, path.read_bytes()))
    for path in folder.glob("hid-report-descriptor-*.bin"):
        wanted.append((0x81, HID_REPORT << 8, int(path.stem.rpartition("-")[2]), path.read_bytes()))
    if (folder / "bos.bin").is_file():
        wanted.append((0x80, BOS << 8, 0, (folder / "bos.bin").read_bytes()))
    for type_, value, index, data in wanted:
        got = ask(virtual, type_, GET_DESCRIPTOR, value, index, max(255, len(data)))
        found.of("descriptors", got.data == data, f"the virtual device gives another descriptor {value:04x}")
    if (folder / "msos20.bin").is_file():
        bos, data = (folder / "bos.bin").read_bytes(), (folder / "msos20.bin").read_bytes()
        code = bos[bos.index(recorded.CAPABILITY_20) + 22]
        found.of("descriptors", ask(virtual, 0xC0, code, 0, 7, len(data)).data == data, "the virtual device gives another Microsoft descriptor")
    gaps = {gap["what"] for gap in recorded.described(folder)["missing"]}
    for number, (_, data) in virtual.descriptors.hids.items():
        name = f"hid-report-descriptor-{number}.bin"
        found.of("descriptors", data is not None or name in gaps, f"{name} is not there, and device.json does not say why")
    walk = list(virtual.descriptors._walk())
    found.of("descriptors", sum(part[1] == INTERFACE for part in walk) == raw[18 + 4], "the USB descriptors are not whole")


def features(folder, virtual, found):
    for id_, data in recorded.features(folder).items():
        found.of("feature reports", report(virtual, FEATURE, id_, len(data)).data == data,
                 f"the virtual device gives another feature report {id_}")


def status(folder, device, virtual, clock, found):
    stream = recorded.statuses(folder)
    if not stream:
        return
    polled, period = device["status"]["kind"] == "feature", device["status"]["period_ms"]
    found.of("format", polled or virtual.status_endpoint, "the interface has no endpoint for status reports")
    last = {}
    clock.advance(0 if polled else period)
    for number in range(2 * len(stream)):
        want, got = stream[number % len(stream)][1], b""
        if polled:
            got = report(virtual, FEATURE, want[0], len(want)).data
        else:
            while (reply := virtual.interrupt_in(virtual.status_endpoint, 4096)) and reply.kind == OK:
                got = reply.data if reply.data[0] == want[0] else got
        want = counting(device, got, want, last, 2 * period, found, f"status report {number + 1}")
        if not found.of("status reports", got == want, f"the virtual device sends another status report {number + 1}"):
            return
        clock.advance(period)


def counting(device, got, want, last, ms, found, where):
    """What is wanted with the counters that came. They may go on by `ms` since the ones in `last`, never back."""
    want = bytearray(want)
    for counter in device["counters"]:
        place = slice(counter["offset"], counter["offset"] + counter["size"])
        value = int.from_bytes(got[place], device["byteorder"])
        ahead = value - last.get(counter["offset"], value)
        found.of("counters", ahead % (1 << 8 * counter["size"]) <= ms / counter["step_ms"] + 1,
                 f"the counter at {counter['offset']} jumps in {where}")
        last[counter["offset"]] = value
        want[place] = got[place]
    return want


class Reacting:
    """Sends every recorded write in the recorded order at its recorded time. The answer, the read back and the status
    reports have to be the recorded ones, and with the folder's own settings back the recorded stream has to go on."""

    def __init__(self, folder, device, virtual, clock, found):
        self.steps, self.own = reactions.read(folder)[1], recorded.features(folder).get(device["settings"])
        self.stream = [data for _, data in recorded.statuses(folder)]
        self.device, self.virtual, self.clock, self.found = device, virtual, clock, found
        self.period, self.polled = device["status"]["period_ms"], device["status"]["kind"] == "feature"
        self.counters, self.heard, self.last, self.sent = {}, clock.now_ms(), None, deque()
        virtual.add_listener(self)

    def power(self, on):
        pass

    def in_ready(self, endpoint):
        """Take each report at once, as a USB server does. Two may come in the same millisecond."""
        while not self.polled and (reply := self.virtual.interrupt_in(self.virtual.status_endpoint, 4096)):
            self.sent.append(reply.data)

    def play(self):
        self.clock.advance(self.period)
        self.drain()
        start = self.clock.now_ms() - self.steps[0].at if self.steps else 0
        for step in self.steps:
            self.where = f"reaction {step.test} {step.step}"
            self.clock.run_until(start + step.at)
            self.drain()
            self.send(step)
            if not step.status:
                self.last = None
            for ms, want in step.status:
                self.status(start + step.at + ms, want)
        self.back()

    def send(self, step):
        kind = {"feature": FEATURE, "output": OUTPUT}.get(step.kind)
        if kind:
            got = report(self.virtual, kind, step.data[0], len(step.data), step.data)
        else:
            got = self.virtual.bulk_out(self.virtual.packet_endpoint, step.data)
        fine = got.kind == ANSWERS[step.answer] and got.delay_ms == step.took
        self.found.of("reactions", fine, f"{self.where}: the virtual device answers {got.kind} after {got.delay_ms} ms")
        if step.read is not None:
            got = report(self.virtual, FEATURE, step.read[0], len(step.read)).data
            self.found.of("read backs", got == step.read, f"{self.where}: the virtual device gives something else back")

    def receive(self):
        if self.polled:
            return report(self.virtual, FEATURE, self.device["status"]["id"], 4096).data
        return self.sent.popleft() if self.sent else None

    def status(self, at, want):
        if at > self.clock.now_ms():
            self.clock.run_until(at - 1)
            self.drain()
        self.clock.run_until(at)
        got = self.receive()
        if got:
            self.compare(got, want)
        else:
            self.found.of("reaction reports", False, f"{self.where}: a status report does not come at its time")

    def compare(self, got, want):
        ms, self.heard, self.last = self.clock.now_ms() - self.heard, self.clock.now_ms(), want
        want = counting(self.device, got, want, self.counters, ms + self.period, self.found, self.where)
        self.found.of("reaction reports", got == want, f"{self.where}: the virtual device sends another status report")

    def drain(self):
        """Between the recorded reports the last one may come again. After the folder's settings the stream goes on."""
        while not self.polled and (got := self.receive()):
            if self.last and self.virtual.memory.settings != self.own:
                self.compare(got, self.last)

    def back(self):
        self.where = "after the last reaction"
        if self.own and self.virtual.memory.settings != self.own:
            report(self.virtual, FEATURE, self.own[0], len(self.own), self.own)
            if self.virtual.memory.settings != self.own and any(
                    step.data == self.own and step.stored() != self.own for step in self.steps):
                return  # The recorded device did not take them back either.
        self.clock.advance(max((step.status[-1][0] for step in self.steps if step.status), default=0) + self.period)
        self.drain()
        for _ in range(2 if self.stream else 0):
            self.clock.advance(self.period)
            self.compare(self.receive() or b"", self.expected(self.virtual.number % len(self.stream)))

    def expected(self, number):
        """A report of the stream. If the last save stored other settings than the folder's, as after a run added to an
        earlier recording, the status shows their checksum instead of the recorded one."""
        want, at = bytearray(self.stream[number]), self.virtual.model["saved"]
        if self.virtual.shown:
            want[at:at + 2] = self.virtual.shown
        return want


def writes(folder, device, virtual, found):
    """What the Windows software changed in the recorder, then the save command and one packet of each known kind. A write
    that is in `reactions.jsonl` has its recorded answer, which `Reacting` checks."""
    own = recorded.features(folder)
    steps = reactions.read(folder)[1] if (folder / "reactions.jsonl").is_file() else []
    reacted = {(step.kind, step.data) for step in steps}
    path = folder / "settings.jsonl"
    for line in path.read_text().splitlines() if path.is_file() else ():
        for step in json.loads(line).get("steps", []):
            for id_, runs in step.get("bytes", {}).items():
                data = reactions.changed(own[int(id_)], [[at, own[int(id_)][at:at + len(new) // 2].hex(), new] for at, _, new in runs])
                if ("feature", data) in reacted:
                    continue
                took = report(virtual, FEATURE, int(id_), len(data), data).kind == OK
                found.of("writes", took and report(virtual, FEATURE, int(id_), len(data)).data == data,
                         f"the virtual device refuses a recorded write to report {id_}")
    save = device["save"] and (device["save"]["kind"], bytes.fromhex(device["save"]["data"]))
    if save and save not in reacted:
        kind, data = FEATURE if save[0] == "feature" else OUTPUT, save[1]
        found.of("writes", report(virtual, kind, data[0], len(data), data).kind == OK, "the virtual device refuses the save command")
    for packet in device["packets"]:
        data = bytes([packet["id"]]).ljust(packet["length"], b"\0")
        took = virtual.bulk_out(virtual.packet_endpoint, data) if packet["kind"] == "bulk" else report(virtual, OUTPUT, data[0], len(data), data)
        found.of("writes", took.kind == OK, f"the virtual device refuses packet {packet['id']}")


def check_setup(path):
    """The same for `setups/<name>.json`: its form, and that its devices exist."""
    found = Findings()
    try:
        setup = json.loads(path.read_text())
        folders = [device["folder"] for device in setup["devices"]]
        links = setup.get("aquabus", [])
        for fine, problem in (
            (setup["format"] == 1 and setup.keys() <= {"format", "recorded", "collector", "system", "devices", "aquabus"},
             "unknown format or key"),
            (DAY.fullmatch(setup["recorded"]), "the date is not written as 2026-12-23"),
            (setup["system"] in ("linux", "windows"), "the system is linux or windows"),
            (folders and re.fullmatch(re.escape("+".join(folders)) + r"(-\d+)?", path.stem), "the file is not named after its folders"),
            (all(device.keys() <= {"folder", "outputs", "said"} for device in setup["devices"]), "unknown key of a device"),
            (all(set(device.get("outputs", ())) <= OUTPUTS for device in setup["devices"]), "an output is fan, pump, shared, empty or unsure"),
            (all(device.get("said", {}).keys() <= SAID for device in setup["devices"]), "unknown question"),
            (all(link.keys() == {"from", "to", "said"} and {link["from"], link["to"]} <= set(range(len(folders))) for link in links),
             "an aquabus line names a device that is not there"),
        ):
            found.of("format", fine, problem)
        for folder in folders:
            place = recorded.FIXTURES / folder
            found.of("devices", place.parent == recorded.FIXTURES and (place / "device.json").is_file(), f"there is no recording {folder}")
    except (KeyError, TypeError, OSError, ValueError) as error:
        found.problems.append(f"{type(error).__name__}: {error}")
    if found.problems:
        raise ValueError("\n".join(found.problems))
    return dict(found.done)
