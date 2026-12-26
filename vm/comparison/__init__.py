import hashlib
import json
import struct
from dataclasses import dataclass

from devices.octo import fixture
from virtual_devices.clock import ManualClock
from devices.octo.device import Device, Options
from devices.octo.reports import SAVE_REPORT, checksum_ok, sealed
from vm.usbpcap import packets, transfers

FIELDS = {"preset": (686, 3700), "offset": (10, -50), "correction": (8, -50)}
SETTINGS = fixture("feature-03.bin")
NAMES = fixture("feature-08.bin")
WRITE = bytes.fromhex("2109030301005f06")
SAVE = bytes.fromhex("2109020201000b00")
CONFIGURE = bytes.fromhex("0009010000000000")
IDLE = bytes.fromhex("210a000001000000")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def intended(field):
    offset, value = FIELDS[field]
    result = bytearray(SETTINGS)
    result[offset:offset + 2] = value.to_bytes(2, "big", signed=True)
    return sealed(result)


@dataclass(frozen=True)
class Edit:
    settings: bytes
    delay_ms: int
    readback_ms: tuple[int, ...]


def extract(trace):
    reads = set()
    writes = []
    readback = []
    for event in trace:
        setup = event["setup"]
        data = event["data"]
        if event["in"]:
            if not setup or setup[:2] != b"\xa1\x01":
                continue
            if setup[2:6] not in (b"\x03\x03\x01\x00", b"\x08\x03\x01\x00"):
                raise ValueError("unexpected HID read")
            expected = NAMES if setup[2] == 8 else writes[0][1] if writes else SETTINGS
            size = int.from_bytes(setup[6:], "little")
            if event["error"] or data != expected or size not in (len(expected), len(SETTINGS)):
                raise ValueError("inconsistent seed or read-back")
            if not writes:
                reads.add(setup[2])
            elif setup[2] == 3:
                readback.append(round((event["start"] - writes[0][0]) * 1000))
            continue
        if event["error"]:
            raise ValueError("failed outbound request")
        if setup in (CONFIGURE, IDLE) and not data:
            continue
        if event["xfer"] == 3 and event["ep"] == 2 and data == b"\xc8\x64":
            continue
        if reads != {3, 8}:
            raise ValueError("expected both seed reports before the edit")
        if not writes and setup == WRITE:
            if len(data) != len(SETTINGS) or data[0] != 3 or not checksum_ok(data):
                raise ValueError("invalid settings report")
        elif len(writes) != 1 or setup != SAVE or data != SAVE_REPORT:
            raise ValueError("expected one settings write and the exact save command")
        writes.append((event["start"], data))
    if len(writes) != 2 or writes[1][0] < writes[0][0]:
        raise ValueError("incomplete edit or invalid time order")
    return Edit(writes[0][1], round((writes[1][0] - writes[0][0]) * 1000), tuple(readback))


def load(path):
    pending = set()
    devices = set()
    try:
        for packet in packets(path):
            if packet.xfer == 1 and packet.ep & 128:
                continue
            if packet.xfer not in (2, 3):
                raise ValueError("unsupported USB endpoint")
            if packet.dev:
                devices.add((packet.bus, packet.dev))
            key = packet.bus, packet.dev, packet.xfer, packet.ep, packet.id
            if packet.kind == "S" and key not in pending:
                if packet.xfer == 2 and (not packet.setup or packet.ep != packet.setup[0] & 128):
                    raise ValueError("invalid control request")
                if packet.xfer == 3 and packet.setup:
                    raise ValueError("unexpected bulk setup")
                if not packet.ep & 128 and len(packet.data) != packet.length:
                    raise ValueError("incomplete outbound data")
                pending.add(key)
            elif packet.kind == "C" and key in pending:
                pending.remove(key)
            else:
                raise ValueError("ambiguous or failed transfer")
        if pending or len(devices) != 1:
            raise ValueError("require one device and complete transfers")
        return extract(transfers(path))
    except (SystemExit, struct.error) as exc:
        raise ValueError("invalid usbmon capture") from exc


def recover(edit):
    clock = ManualClock()
    model = Device(clock, Options(settings=SETTINGS, names=NAMES, firmware=1021))

    def check(settings):
        for report in (settings, NAMES):
            request = struct.pack("<BBHHH", 0xA1, 1, 0x300 | report[0], 1, len(report))
            reply = model.control(request)
            if reply.kind != "ok" or reply.data != report:
                raise ValueError("unexpected simulated read-back after restart")

    def send(setup, data):
        if model.control(setup, data).kind != "ok":
            raise ValueError("simulated device rejected the transfer")

    def connect():
        if not model.set_configuration(1):
            raise ValueError("simulation unavailable")

    try:
        connect()
        check(SETTINGS)
        send(WRITE, edit.settings)
        check(edit.settings)
        model.restart()
        connect()
        check(SETTINGS)
        send(WRITE, edit.settings)
        clock.advance(edit.delay_ms)
        send(SAVE, SAVE_REPORT)
        clock.advance(500)
        model.restart()
        connect()
        check(edit.settings)
        send(WRITE, SETTINGS)
        clock.advance(edit.delay_ms)
        send(SAVE, SAVE_REPORT)
        model.restart()
        connect()
        check(SETTINGS)
    finally:
        model.close()


def compare(field, windows, coldplate):
    intended_report = intended(field)
    data = {}
    results = {}
    issues = []
    seen = set()
    for name, paths in (("windows", windows), ("coldplate", coldplate)):
        if len(paths) != 2:
            raise ValueError("two recordings required per side")
        runs = []
        for path in paths:
            sha = digest(path.read_bytes())
            if sha in seen:
                raise ValueError("duplicate capture")
            seen.add(sha)
            edit = load(path)
            if digest(path.read_bytes()) != sha:
                raise ValueError("capture changed during analysis")
            if edit.delay_ms > 60000:
                raise ValueError("save exceeds the replay time limit")
            recover(edit)
            runs.append(dict(sha256=sha, save_ms=edit.delay_ms, readback_ms=list(edit.readback_ms)))
            if name in results and results[name] != edit.settings:
                raise ValueError(f"{name} wrote different settings on repeat")
            results[name] = edit.settings
        if name == "coldplate" and not all(
            any(0 <= delay < run["save_ms"] for delay in run["readback_ms"]) for run in runs
        ):
            issues.append("coldplate: missing read-back before save")
        limit = 4100 if name == "windows" else 4800
        if not all(3700 <= r["save_ms"] <= limit for r in runs):
            issues.append(f"{name}: save outside comparison window")
        data[name] = runs

    offset, _ = FIELDS[field]
    for name, report in results.items():
        if report[offset:offset + 2] != intended_report[offset:offset + 2]:
            issues.append(f"{name}: requested field differs")
    if results["coldplate"] != intended_report:
        issues.append("coldplate: settings differ from single edit")
    details = []
    for i, (w, c, wanted) in enumerate(zip(results["windows"][:-2], results["coldplate"][:-2],
                                           intended_report[:-2], strict=True)):
        if w != wanted or c != wanted:
            details.append(dict(offset=i, original=SETTINGS[i], windows=w, coldplate=c, intended=wanted))
    regression = dict(version=1, field=field, settings=digest(SETTINGS), names=digest(NAMES),
                      reports={name: digest(report) for name, report in results.items()},
                      differences=details, issues=issues)
    case_id = digest(json.dumps(regression, sort_keys=True).encode())
    return dict(case_id=case_id, regression=regression, captures=data,
                simulated=["unsaved restart", "retry and save", "saved restart", "restore and restart"])
