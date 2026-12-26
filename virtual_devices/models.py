import json
from importlib import import_module

from devices._reports import start
from devices.octo.device import BULK_OUT, Device, Options
from devices.octo.reports import checksum_ok, crc16_usb, is_query, serial_halves
from . import recorded
from .descriptors import OK, STALL, Descriptors, Reply, string_descriptor


CATALOG = (
    "octo", "quadro", "d5next", "aquastream", "aquastream_xt",
    "aquaero5", "aquaero6", "highflow", "highflow_usb", "mps",
    "farbwerk360", "farbwerk_usb", "ampinel", "leakshield", "poweradjust3",
    "aquaero4", "aquaduct_ii_iii", "aquaduct_iv_v", "tubemeter", "vision",
)


def profile(key, firmware=None, setup=None, unit=None, fitted=False):
    if key not in CATALOG:
        raise ValueError(f"unknown model {key!r}, see list")
    if firmware is not None and not 0 <= firmware <= 65535:
        raise ValueError("firmware must fit in two bytes")
    folder = recorded.find(key, firmware, unit) if firmware is not None else None
    if folder:
        return recorded.build(folder, fitted)
    if unit not in (None, 1):
        raise ValueError(f"there is no recording of unit {unit} of {key} {firmware}")
    module = import_module(f"devices.{key}")
    model = dict(module.build(firmware), key=key, update=getattr(module, "update", None))
    if setup and hasattr(module, "configure"):
        module.configure(model, setup)
        model["status"] = bytearray(model["status"])
        start(model, model["update"])
    return model


def create(clock, key, number=1, firmware=None, path=None, setup=None, unit=None, fitted=False):
    model = profile(key, firmware, setup, unit, fitted)
    serial = f"{9999 + number:05}-00000" if model.get("serial_size") == 2 else f"10000-{number:05}"
    options = Options(firmware=model["firmware"], serial=serial)
    if "folder" in model:
        from .playback import RecordedDevice
        if path is not None:
            path = path.with_stem(path.stem.removesuffix(key) + recorded.folder_name(key, firmware, model["unit"]))
        return RecordedDevice(clock, options, model, path)
    if key == "octo":
        options.state_path = path
        return Device(clock, options)
    return ReportDevice(clock, options, model, path)


def report_map(model):
    reads, writes = {}, {}
    if model["status"]:
        kind = 3 if model.get("status_feature") else 1
        reads[kind, model["status"][0]] = "status"
    for name in ("settings", "names"):
        if model.get(name):
            key = 3, model[name][0]
            reads[key] = name
            writes[key] = "write-" + name
    if model.get("save"):
        for kind in model.get("save_kinds") or [model["save_kind"]]:
            writes[3 if kind == "feature" else 2, model["save"][0]] = "save"
    return reads, {} if model.get("snapshot") else writes


def hid_report(model):
    reads, writes = report_map(model)
    lengths = {key: len(model[name]) for key, name in reads.items()}
    lengths.update({key: len(model["save"]) for key, name in writes.items() if name == "save"})
    for code, length in model.get("outputs", {}).items():
        lengths[2, code] = length
    lengths = model.get("inventory", lengths)
    if not lengths:
        lengths[1, 1] = 2
    data = bytearray.fromhex("06 00 ff 09 01 a1 01 15 00 26 ff 00 75 08")
    if model.get("interface") == 2:
        data.extend(bytes.fromhex("09 01 a1 00"))
    for (kind, code), length in sorted(lengths.items()):
        data.extend((0x85, code, 0x96))
        data.extend((length - 1).to_bytes(2, "little"))
        data.extend((0x09, 1, {1: 0x81, 2: 0x91, 3: 0xb1}[kind], 2))
    if model.get("interface") == 2:
        data.append(0xc0)
    return bytes(data) + b"\xc0"


class ModelDescriptors(Descriptors):
    def __init__(self, serial, model):
        super().__init__(serial)
        self.device = self.device[:10] + model["pid"].to_bytes(2, "little") + self.device[12:]
        self.strings[2] = string_descriptor(model["name"])
        self.report = hid_report(model)
        self.hid_interface = model.get("interface", 1)
        self.hid = self.hid[:-2] + len(self.report).to_bytes(2, "little")
        self.passive = set()
        header, association, bulk, bulk_in, bulk_out, hid, _, interrupt = self._walk()
        parts = [bytearray(header)]
        if self.hid_interface == 1:
            parts.extend((association, bulk, bulk_in, bulk_out))
        else:
            self.device = self.device[:2] + bytes.fromhex("00 02 00 00 00") + self.device[7:]
            self.bos = None
            self.strings.pop(0xEE)
            self.vendor.clear()
        auxiliary = model.get("auxiliary", {})
        first = 1 if self.hid_interface == 1 else 0
        for number in range(first, max([self.hid_interface, *auxiliary]) + 1):
            if number == self.hid_interface:
                parts.extend((hid[:2] + bytes([number]) + hid[3:], self.hid, interrupt))
            else:
                sizes = auxiliary.get(number)
                parts.append(bytes([9, 4, number, 0, 1, 3 if sizes else 255, 0, 0, 0]))
                if sizes:
                    report = bytearray.fromhex("05 01 09 00 a1 01 75 08")
                    for code, length in enumerate(sizes, 1):
                        report.extend((0x85, code, 0x95, length - 1, 0x81, 3))
                    report.append(0xc0)
                    desc = self.hid[:-2] + len(report).to_bytes(2, "little")
                    self.auxiliary[number] = {0x21: desc, 0x22: bytes(report)}
                    parts.append(desc)
                self.passive.add(0x84 + number)
                parts.append(bytes([7, 5, 0x84 + number, 3, 64, 0, 5]))
        parts[0][4] = sum(part[1] == 4 for part in parts)
        parts[0][2:4] = sum(map(len, parts)).to_bytes(2, "little")
        self.configuration = b"".join(parts)


class ReportMemory:
    def __init__(self, model, serial, path):
        self.model, self.path = model, path
        self.identity = [model["key"], serial, model["firmware"]]
        self.boots = 0
        self.saved = {name: model[name] for name in ("settings", "names") if model.get(name)}
        if path and path.exists():
            data = json.loads(path.read_text())
            if not isinstance(data, dict) or data.get("identity") != self.identity:
                raise ValueError(f"wrong device or version in {path}")
            raw = data.get("reports")
            if not isinstance(raw, dict) or raw.keys() != self.saved.keys():
                raise ValueError(f"wrong reports in {path}")
            for name, value in raw.items():
                if not isinstance(value, str) or not self.valid(name, bytes.fromhex(value)):
                    raise ValueError(f"bad {name} in {path}")
                self.saved[name] = bytes.fromhex(value)

    def power_on(self, now, old_settings=False, factory_names=False):
        self.boots += 1
        self.since = now
        self.settings = self.model.get("settings") if old_settings else self.saved.get("settings")
        self.names = self.model.get("names") if factory_names else self.saved.get("names")
        self.sensors = None

    def power_cut(self, now):
        self.sensors = None

    def starts(self):
        return self.boots

    def profile(self):
        return 1

    def valid(self, name, data):
        template = self.model.get(name)
        return bool(template and len(data) == len(template) and data[:3] == template[:3]
                    and (self.model["checksum"] == "none" or checksum_ok(data) or not checksum_ok(template)))

    def accepts_settings(self, data):
        return self.valid("settings", data)

    def write_settings(self, data, now):
        if not self.accepts_settings(data):
            return False
        self.settings = data
        return True

    def write_names(self, data, now):
        if not self.valid("names", data):
            return False
        self.names = data
        return True

    def save(self, data, now):
        if data != self.model.get("save"):
            return False
        saved = {name: getattr(self, name) for name in self.saved}
        if self.path:
            state = {"identity": self.identity, "reports": {k: v.hex() for k, v in saved.items()}}
            temp = self.path.with_suffix(".tmp")
            temp.write_text(json.dumps(state))
            temp.replace(self.path)
        self.saved = saved
        return True


class ReportDevice(Device):
    def __init__(self, clock, options, model, path):
        self.model, self.path = model, path
        self.reads, self.writes = report_map(model)
        options.refused_writes = "stall"
        super().__init__(clock, options)

    def _descriptors(self):
        return self.model.get("descriptors", ModelDescriptors)(self.options.serial, self.model)

    def _memory(self):
        return ReportMemory(self.model, self.options.serial, self.path)

    def _advance(self):
        pass

    def _send_status(self):
        if self.model["status"] and not self.model.get("status_feature"):
            super()._send_status()

    def _read(self, report):
        if self.model["update"]:
            frames = (self.memory.settings, self.memory.names, self.memory.sensors)
            self.model["update"](report, {f[0]: f for f in frames if f}, self.now_ms - self.memory.since)

    def status_report(self, serial=None, firmware=None):
        with self.lock:
            m = self.model
            buf = bytearray(m["status"])
            self._read(buf)
            if "boot_offset" in m:
                offset, size = m["boot_offset"], m["boot_size"]
                buf[offset:offset + size] = self.memory.starts().to_bytes(size, m["byteorder"])
            offset = m["serial_offset"]
            if offset is not None:
                words = serial or serial_halves(self.options.serial)
                for word in words[:m.get("serial_size", 4) // 2]:
                    buf[offset:offset + 2] = word.to_bytes(2, m["byteorder"])
                    offset += 2
            offset = m["firmware_offset"]
            if offset is not None:
                version = self._firmware_number() if firmware is None else firmware
                buf[offset:offset + 2] = version.to_bytes(2, m["byteorder"])
            return bytes(buf)

    def _report_request(self, request, data):
        if self.model.get("identification_only") or (not request.device_to_host and request.length != len(data)):
            return Reply(STALL)
        extra = self.model.get("features", {}).get(request.value & 0xFF) if request.value >> 8 == 3 else None
        if extra and request.device_to_host:
            return Reply(OK, extra[:request.length])
        return super()._report_request(request, data)

    def interrupt_in(self, endpoint, length):
        if endpoint in self.descriptors.passive:
            return None
        return super().interrupt_in(endpoint, length)

    def bulk_out(self, endpoint, data):
        with self.lock:
            if self.descriptors.hid_interface != 1:
                return Reply(STALL)
            if is_query(data) and not self.model.get("identification_only"):
                return super().bulk_out(endpoint, data)
            refusal = self._endpoint_refusal(endpoint, BULK_OUT)
            if refusal is not None:
                return refusal
            if self.model.get("snapshot") or not data or data[0] != 4 or len(data) != self.model["sensor_len"]:
                return Reply(STALL)
            start = 0 if self.model["key"] == "leakshield" else 1
            if crc16_usb(data[start:-2]) != int.from_bytes(data[-2:], "big"):
                return Reply(STALL)
            fault = self._write_fault("sensors")
            if fault is not None:
                return fault
            if not self.faults.take("reject", "sensors"):
                self.memory.sensors = bytes(data)
                self.record("sensors", "software readings")
            return self._latency(Reply(OK, actual=len(data)), "sensors")

    def set_environment(self, changes):
        raise ValueError("the physical environment model is specific to OCTO")

    def state(self):
        with self.lock:
            return {"model": self.model["key"], "serial": self.options.serial, "powered": self.powered,
                    "firmware": self._firmware_number(), "starts": self.memory.starts(),
                    "faults": self.faults.active(), "counters": dict(self.counters),
                    "unsaved": [k for k, v in self.memory.saved.items() if getattr(self.memory, k) != v],
                    "status": self.status_report().hex() if self.powered else ""}
