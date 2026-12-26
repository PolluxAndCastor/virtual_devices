"""Reads a recording: a folder `fixtures/<model>-<firmware>/`, or `-<unit>` behind it from the second unit on.

`python3 -m recorder` writes it. `fixtures/README.md` lists the files and keys.
"""

import json
import re
from dataclasses import replace
from pathlib import Path
from statistics import median

from devices.octo.reports import checksum_ok
from .descriptors import DEVICE_LEN, GET_DESCRIPTOR, HID, HID_REPORT, INTERFACE, Descriptors, string_descriptor
from .families import FEATURE, counters, family, model_of

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
CAPABILITY_20 = bytes.fromhex("df60ddd8 8945 c74c 9cd2 659d9e648a9f")


def about(folder):
    return json.loads((folder / "device.json").read_text())


def identity(device):
    """Model, firmware and unit as device.json gives them. Format 1 names the product only and holds one unit."""
    return device.get("model") or model_of(device["product"], device["name"]), device["firmware"], device.get("unit", 1)


def recordings(root=FIXTURES):
    """Every recorded unit: {(model, firmware, unit): folder}."""
    return {identity(about(path.parent)): path.parent for path in sorted(root.glob("*/device.json"))}


def find(key, firmware, unit=None, root=FIXTURES):
    """The folder of one unit. Without a number the one with the lowest, which is the only one of most models."""
    found = recordings(root)
    if unit is None:
        unit = min((number for *which, number in found if which == [key, firmware]), default=1)
    return found.get((key, firmware, unit))


def patch(data, runs, side):
    """Apply the changes [offset, old, new] to a report. `side` 1 takes the old bytes, 2 the new ones."""
    data = bytearray(data)
    for run in runs:
        new = bytes.fromhex(run[side])
        data[run[0]:run[0] + len(new)] = new
    return bytes(data)


def patched(last, what):
    """A whole report as hex, or the runs [offset, new] that changed in the last one."""
    return bytes.fromhex(what) if isinstance(what, str) else patch(last, what, 1)


def inputs(folder):
    """Every recorded report with its time, as (ms, ID, report). The ID is None for the status report."""
    last, path = {}, folder / "status.jsonl"
    for line in path.read_text().splitlines() if path.is_file() else ():
        at, what, *other = json.loads(line)
        id_ = other[0] if other else None
        last[id_] = patched(last.get(id_, b""), what)
        yield at, id_, last[id_]


def statuses(folder):
    """The status reports with their times."""
    return [(at, data) for at, id_, data in inputs(folder) if id_ is None]


def features(folder):
    return {int(path.stem[-2:], 16): path.read_bytes() for path in folder.glob("feature-*.bin")}


def completed(device, stream, reports):
    """Add what a device.json of format 1 does not say. It follows from the model and from the recorded reports."""
    key, firmware, unit = identity(device)
    known = family(key)
    settings, names = (id_ if id_ in reports else None for id_ in (known.settings, known.names))
    found = {
        "model": key, "unit": unit, "byteorder": known.byteorder, "serial_size": known.serial_size,
        "status": {"kind": "feature" if known.status[0] == FEATURE else "input", "id": known.status[1],
                   "period_ms": pace(stream)},
        "settings": settings, "names": names,
        "save": {"kind": device["save_kind"], "data": known.save[1].hex()} if known.save else None,
        "checksum": "crc16_usb" if settings is not None and checksum_ok(reports[settings]) else "none",
        "counters": counters(key, stream), "packets": packets(key),
        "changed": [], "missing": [],
    }
    return device | {name: value for name, value in found.items() if name not in device}


def packets(key):
    known = family(key)
    return [{"kind": kind, "id": id_, "length": length}
            for kind, found in (("bulk", known.packets), ("output", known.outputs)) for id_, length in found.items()]


def pace(stream):
    gaps = [after[0] - before[0] for before, after in zip(stream, stream[1:])]
    return max(1, round(median(gaps))) if gaps else 1000


def described(folder):
    """What the player goes by. The counters always follow from the reports: a copy may list only some of them."""
    device, stream = about(folder), statuses(folder)
    if device.get("format", 1) == 1:
        return completed(device, stream, features(folder))
    return {"packets": packets(device["model"])} | device | {"counters": counters(device["model"], stream)}


class RecordedDescriptors(Descriptors):
    def __init__(self, serial, model):
        folder = model["folder"]
        raw = (folder / "usb-descriptors.bin").read_bytes()
        self.device, self.configuration = raw[:DEVICE_LEN], raw[DEVICE_LEN:]
        self.hid_interface = model["interface"]
        self.passive = {addr for addr, kind, _, iface, _ in self.endpoints()
                        if kind == 3 and addr & 0x80 and iface != self.hid_interface}
        self.hids, number = {}, None
        for part in self._walk():
            number = part[2] if part[1] == INTERFACE else number
            if part[1] == HID:
                path = folder / f"hid-report-descriptor-{number}.bin"
                # Windows keeps those of keyboards and mice to itself. Without one the request stalls.
                absent = number != self.hid_interface and not path.is_file()
                self.hids[number] = part, None if absent else path.read_bytes()
        self.hid, self.report = self.hids[self.hid_interface]
        self.bos, self.msos20 = (path.read_bytes() if path.is_file() else None
                                 for path in (folder / "bos.bin", folder / "msos20.bin"))
        self.strings = {int(p.stem[6:]): p.read_bytes() for p in folder.glob("string*.bin")}
        if raw[16]:
            short = "-" not in self.strings.get(raw[16], b"").decode("utf-16-le", "replace")
            self.strings[raw[16]] = string_descriptor(serial.partition("-")[0] if short and model["serial_size"] == 2 else serial)
        self.vendor = {7: self.msos20}

    def endpoint(self, kind, into):
        """The first endpoint of a kind, into or out of the computer. Of the interrupt ones only the status interface's."""
        return next((addr for addr, kind_, _, iface, _ in self.endpoints() if kind_ == kind and bool(addr & 0x80) == into
                     and (kind != 3 or iface == self.hid_interface)), None)

    def _vendor(self, setup):
        at = (self.bos or b"").find(CAPABILITY_20)
        code = self.bos[at + 22] if at >= 0 else None
        return self.vendor.get(setup.index) if setup.request_type in (0xC0, 0xC1) and setup.request == code else None

    def _get_class_descriptor(self, setup, usb):
        hid, report = self.hids.get(setup.index, (None, None))
        return None if setup.value & 0xFF else {HID: hid, HID_REPORT: report}.get(setup.value >> 8)

    standard_handlers = Descriptors.standard_handlers | {(0x81, GET_DESCRIPTOR): _get_class_descriptor}


def build(folder, fitted=False):
    """The model description `playback.RecordedDevice` plays. `fitted` adds the numbers of `fit.json`, if there are any."""
    from . import reactions
    device = described(folder)
    key, reports, stream, others = device["model"], features(folder), [], {}
    known = family(key)
    for at, id_, data in inputs(folder):
        if id_ is None:
            stream.append(data)
            last = at
        elif stream:
            others.setdefault(len(stream) - 1, []).append((at - last, data))
    roles = {name: device[name] for name in ("settings", "names") if device[name] is not None}
    status, save = device["status"], device["save"]
    kinds = {save["kind"], "feature" if known.save and known.save[0] == FEATURE else save["kind"]} if save else ()
    model = {
        "key": key, "name": device["name"], "pid": device["product"], "firmware": device["firmware"], "unit": device["unit"],
        "folder": folder, "interface": device["interface"], "descriptors": RecordedDescriptors,
        "firmware_offset": device["firmware_offset"], "serial_offset": device["serial_offset"],
        "serial_size": device["serial_size"], "byteorder": device["byteorder"], "checksum": device["checksum"],
        "status": stream[0] if stream else b"", "status_feature": status["kind"] == "feature", "period_ms": status["period_ms"],
        "stream": stream, "others": others, "counters": device["counters"], "saved": known.saved,
        "packets": {(p["kind"], p["id"]): p["length"] for p in device["packets"]}, "feeds": known.feeds,
        "save": bytes.fromhex(save["data"]) if save else b"", "save_kinds": sorted(kinds),
        "features": {id_: data for id_, data in reports.items() if id_ not in roles.values()},
    }
    model.update({name: reports[id_] for name, id_ in roles.items()})
    steps = reactions.read(folder)[1] if (folder / "reactions.jsonl").is_file() else []
    model.update(own=reports, reactions=steps, befores=reactions.befores(steps, reports, model["save"]), fit=None)
    if fitted:
        from .fit import load
        model["fit"] = load(folder)
    if model["fit"]:
        model["feeds"] = {id_: replace(feed, kept_ms=model["fit"]["sensor_kept_ms"]) for id_, feed in known.feeds.items()}
    return model


def folder_name(key, firmware, unit=1):
    return f"{key}-{firmware}" + (f"-{unit}" if unit > 1 else "")


def is_placeholder(text):
    """Whether a serial number is one that stands for a real one: 10000-0000n, or one word from 10000 on."""
    return re.fullmatch(r"10000-000\d\d|100\d\d(-00000)?", text) is not None
