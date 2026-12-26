"""Read public recordings only. Field sources and limits are in docs/models.md and fixtures/README.md."""

import json
from dataclasses import dataclass

from devices.octo.reports import FAN_BASES, STATUS_HARDWARE, STATUS_TEMPERATURES, i16, u16
from . import reactions, recorded
from .families import DISPLAY, FEATURE, family
from .models import CATALOG

# Why a recording blanks bytes or leaves out a whole report.
PRIVATE = ("name", "picture", "serial", "key")


@dataclass(frozen=True)
class Field:
    label: str
    offset: int
    unit: str
    divisor: int
    tolerance: int  # Assumed review threshold in raw counts.

    def read(self, data):
        value = u16(data, self.offset)
        if value == 0x7fff or (value == 0x8000 and self.unit in ("°C", "mbar")):
            return None
        return i16(data, self.offset) if self.unit in ("°C", "mbar") else value

    def show(self, samples):
        values = samples - {None}
        if not values:
            return "absent"
        low, high = min(values), max(values)
        span = f"{low / self.divisor:g}"
        if high != low:
            span += f"–{high / self.divisor:g}"
        return f"{span} {self.unit}" + (" (intermittent)" if None in samples else "")


def outputs(start, bases):
    return ([Field(f"Temperature {i + 1}", start + 2 * i, "°C", 100, 50) for i in range(4)] +
            [Field(f"Output {i + 1}", base + 8, "rpm", 1, 100) for i, base in enumerate(bases)])


# Only apply a layout to the report lengths documented for it.
FIELDS = {
    "highflow": ({164}, [Field("Flow", 0x51, "l/h", 10, 50), Field("Water", 0x55, "°C", 100, 50),
                         Field("External probe", 0x57, "°C", 100, 50), Field("Quality", 0x59, "%", 100, 100)]),
    "octo": ({327}, outputs(STATUS_TEMPERATURES, FAN_BASES)),
    "quadro": ({188, 220}, outputs(0x34, range(0x70, 0x70 + 4 * 13, 13))),
    "d5next": ({158, 162}, [Field("Water", 0x57, "°C", 100, 50), Field("Flow", 0x59, "l/h", 10, 50),
                            Field("Fan", 0x67, "rpm", 1, 100), Field("Pump", 0x74, "rpm", 1, 100)]),
    "leakshield": ({820, 837}, [Field("Pump feed", 101, "rpm", 1, 100), Field("Flow feed", 111, "l/h", 10, 50),
                                Field("Gauge pressure", 285, "mbar", 10, 50), Field("Target", 293, "mbar", 10, 50),
                                Field("Filled", 311, "ml", 1, 10), Field("Capacity", 313, "ml", 1, 10)]),
}


def configuration(model, data):
    """Only fixed labels and decoded numbers may leave the reader."""
    if not data:
        return {}
    if model == "highflow" and len(data) == 682:
        return {"Water offset": f"{i16(data, 43) / 100:.2f} °C", "Probe offset": f"{i16(data, 45) / 100:.2f} °C"}
    if model == "d5next" and len(data) == 809:
        channels = [("Fan", 0x2f, 0x41), ("Pump", 0x38, 0x96)]
    elif (model, len(data)) in (("octo", 1631), ("quadro", 961)):
        start, count = (0x5a, 8) if model == "octo" else (0x36, 4)
        channels = [(f"Output {i + 1}", 0x12 + 9 * i, start + 85 * i) for i in range(count)]
    else:
        return {}
    result = {}
    for label, setup, controller in channels:
        mode = data[controller]
        modes = {0: "preset", 1: "target", 2: "curve"}
        if model in ("octo", "quadro"):
            modes.update({3 + i: f"follow {i + 1}" for i in range(len(channels))})
        if label == "Pump":
            modes[3] = "flow"
        low, high = (u16(data, setup + offset) / 100 for offset in (1, 3))
        result[label] = f"{modes.get(mode, 'other')}, limits {low:g}–{high:g}%"
    return result


def feature_body(device, data):
    """Exclude marked private bytes and dependent checksums from coverage comparisons."""
    body = bytearray(reactions.body(data))
    for change in device["changed"]:
        if change["report"] == [FEATURE, data[0]] and change["why"] in PRIVATE:
            start = change["offset"]
            stop = min(len(body), start + change["length"])
            body[start:stop] = bytes(max(0, stop - start))
    return bytes(body)


def outcomes(folder, device):
    """Group comparable writes without exporting payloads, names or timestamps."""
    found = {}
    for step in reactions.read(folder)[1]:
        sent, read = step.data, step.read
        if step.kind == "feature":
            if sent[0] in (DISPLAY, family(device["model"]).names):
                continue
            sent = feature_body(device, sent)
            if read:
                read = feature_body(device, read)
        key = step.test, step.step, step.kind, sent
        found.setdefault(key, set()).add((step.answer, read))
    return found


class Recording:
    def __init__(self, folder):
        self.folder = folder
        self.device = d = recorded.described(folder)
        self.model, self.firmware, self.unit = recorded.identity(d)
        self.period = d["status"]["period_ms"]
        if (self.model not in CATALOG or type(self.unit) is not int or type(self.period) is not int
                or (self.firmware is not None and type(self.firmware) is not int)
                or folder.name != recorded.folder_name(self.model, self.firmware, self.unit)):
            raise ValueError("invalid recording identity or period")
        self.files = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.name != "README.md"}
        serial = self.files["usb-descriptors.bin"][16]
        self.descriptors = {k: v for k, v in self.files.items() if k.endswith(".bin")
                            and not k.startswith("feature-") and not (serial and k == f"string{serial}.bin")}
        reports = sorted((int(n), *row) for n, rows in d["reports"].items() for row in rows)
        self.layout = d["interface"], reports, d["status"]["kind"], d["status"]["id"]
        features = recorded.features(folder)
        self.settings = features.get(d["settings"])
        self.config = configuration(self.model, self.settings)
        self.body = feature_body(d, self.settings) if self.settings else None
        self.hidden = set()
        for change in d["changed"]:
            if change["report"] == [FEATURE, d["settings"]] and change["why"] in PRIVATE:
                start = change["offset"]
                self.hidden.update(range(start, min(len(self.body or b""), start + change["length"])))
        if self.hidden:
            self.config = {}
        self.features = {i: feature_body(d, data) for i, data in features.items()
                         if i not in (DISPLAY, family(self.model).names)}
        # A status that is asked for is in status.jsonl, and a save command is never read.
        elsewhere = {DISPLAY, family(self.model).names}
        if d["status"]["kind"] == "feature":
            elsewhere.add(d["status"]["id"])
        if d["save"] and d["save"]["kind"] == "feature":
            elsewhere.add(bytes.fromhex(d["save"]["data"])[0])
        # A private report was read and left out on purpose. Nobody should be asked for it.
        elsewhere |= {int(gap["what"].removeprefix("feature "), 16) for gap in d["missing"]
                      if gap["what"].startswith("feature ") and gap["why"] in PRIVATE}
        self.missing = {i for n, kind, i, size in reports if n == d["interface"] and kind == FEATURE
                        and i not in features and i not in elsewhere}
        stream = list(recorded.inputs(folder))
        self.input_ids = {data[0] for _, _, data in stream}
        frames = [data for _, key, data in stream if key is None]
        times = [at for at, key, _ in stream if key is None]
        self.intervals = [b - a for a, b in zip(times, times[1:])]
        self.count = len(frames)
        lengths, fields = FIELDS.get(self.model, (set(), ()))
        self.samples = {}
        self.hardware = None
        if frames and all(len(frame) in lengths for frame in frames):
            self.samples = {field: {field.read(data) for data in frames} for field in fields}
            if self.model == "octo":
                self.hardware = u16(frames[0], STATUS_HARDWARE)
        if frames and self.model in ("aquaero5", "aquaero6") and len(frames[0]) in (871, 903):
            self.hardware = u16(frames[0], 15)
        # A zero speed is a stopped output. Physical wiring stays open.
        self.states = {field: frozenset("absent" if v is None else "stopped" if v == 0 and field.unit == "rpm"
                                        else "active" for v in values) for field, values in self.samples.items()}
        self.pages = sum(isinstance(row, dict) and "page" in row for row in self.rows("pages.jsonl"))
        controls = list(self.rows("settings.jsonl"))
        self.controls = len(controls)
        self.writes = sum(any(s.get("bytes") for s in row.get("steps", ())) for row in controls)
        self.outcomes = outcomes(folder, d) if "reactions.jsonl" in self.files else {}

    def rows(self, name):
        return map(json.loads, self.files.get(name, b"").splitlines())

    def same_settings(self, old):
        if self.body is None or old.body is None:
            return self.body == old.body
        hidden = self.hidden | old.hidden
        return len(self.body) == len(old.body) and all(
            i in hidden or a == b for i, (a, b) in enumerate(zip(self.body, old.body)))

    def duplicate(self, old):
        return self.layout == old.layout and self.count and all(
            self.files.get(k) == old.files.get(k) for k in self.files.keys() | old.files.keys() if k != "device.json")


def catalogue(root):
    if not root.is_dir():
        raise ValueError(f"missing fixtures directory {root}")
    return {p.parent.name: Recording(p.parent) for p in sorted(root.glob("*/device.json"))}
