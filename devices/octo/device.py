import json
import math
import random
import threading
from collections import deque
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol, Sequence

from . import SERIAL, fixture
from virtual_devices.clock import Clock
from virtual_devices.descriptors import BABBLE, DROP, ERROR, HANG, OK, STALL, Descriptors, Reply, Setup, UsbState
from .firmware import Firmware, Override
from .memory import Flash, Memory, Rules
from .plant import Plant, sensor1_word
from .reports import (
    LED_CONTROLLERS, STATUS_LEN, ControllerStatus, FanStatus, PacketError, Status, build_status, is_query,
    parse_overrides, parse_screen, parse_software_sensors, parse_sound, query_answer, serial_halves,
)

TICK_MS = 25
STATUS_PERIOD_MS = 1010
REPORT_MS = {"settings": 55, "write-settings": 55, "names": 35, "write-names": 35, "save": 5}
INTERRUPT_IN, BULK_IN, BULK_OUT = 0x83, 0x81, 0x02
READS = ("status", "settings", "names", "query")
WRITES = ("write-settings", "write-names", "save", "sensors", "overrides", "sound", "screen", "unknown")
TARGETS = READS + WRITES + ("usb",)
GROUPS = {"reads": READS, "writes": WRITES}
FAULTS: dict[str, tuple[str, ...]] = {
    "garbage": ("status", "settings", "names", "query"),
    "slow": ("settings", "names", "query") + WRITES,
    "checksum": ("settings", "names"),
    "stall": WRITES,
    "hang": WRITES,
    "disconnect": WRITES,
    "firmware": (),
    "silent": ("status",),
    "reject": WRITES,
    "short": ("status",),
    "long": ("status",),
    "serial": ("status",),
    "stale": ("status",),
    "old-settings": (),
    "factory-names": (),
    "eproto": ("settings", "names"),
    "halt": ("status", "query"),
    "latency": TARGETS,
    "busy": ("settings", "names"),
    "wedge": ("settings", "names", "write-settings", "write-names", "save"),
}
DEFAULT_VALUES = {"slow": 1500, "firmware": 9999, "eproto": 500, "short": 300, "long": 400,
                  "serial": "10000-00002", "latency": 50, "busy": 5, "wedge": 100}
ONCE = ("disconnect", "old-settings", "factory-names")
WEDGE_PAIRS = 2
NUMBER_LIMITS = {"slow": (0, 3_600_000), "latency": (0, 3_600_000), "eproto": (0, 3_600_000),
                 "busy": (0, 3_600_000), "wedge": (0, 3_600_000),
                 "short": (0, STATUS_LEN), "long": (STATUS_LEN, 0xFFFF), "firmware": (0, 0xFFFF)}


def checked_value(name: str, value):
    if name in NUMBER_LIMITS:
        low, high = NUMBER_LIMITS[name]
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"fault {name}: value {value!r} is not a number") from None
        if not math.isfinite(number) or not low <= number <= high:
            raise ValueError(f"fault {name}: value {value!r} is not within {low}..{high}")
        return int(number)
    if name == "serial":
        if isinstance(value, str):
            serial_halves(value)
            return value
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"fault serial: value {value!r} is neither AAAAA-BBBBB nor a number") from None
        if not math.isfinite(number) or number != int(number) or not 0 <= number <= 0xFFFF:
            raise ValueError(f"fault serial: value {value!r} is not within 0..65535")
        return int(number)
    return value
FEATURE_READS = {(3, 3): "settings", (3, 8): "names", (1, 1): "status"}
REPORT_WRITES = {(3, 3): "write-settings", (3, 8): "write-names", (2, 2): "save", (3, 2): "save"}
BULK_TARGETS = {0x04: "sensors", 0x0C: "overrides", 0x0A: "sound", 0x0B: "screen"}


class Faults:
    def __init__(self, record=None, removed=None):
        self._faults: dict[str, dict] = {}
        self._record = record or (lambda kind, text, log=True: None)
        self._removed = removed or (lambda name: None)

    def set(self, name: str, on: bool = True, targets: Sequence[str] | None = None,
            count: int | None = None, value: float | None = None) -> None:
        if name not in FAULTS:
            raise ValueError(f"no fault {name!r}; known: {', '.join(FAULTS)}")
        if not on:
            self._faults.pop(name, None)
            self._removed(name)
            return
        chosen: set[str] = set()
        for target in FAULTS[name] if targets is None else targets:
            chosen.update(GROUPS.get(target, (target,)))
        unknown = chosen - set(TARGETS)
        if unknown:
            raise ValueError(f"no target {', '.join(sorted(unknown))}; known: {', '.join(TARGETS)}")
        if name in ONCE and count is None:
            count = 1
        if count is not None:
            try:
                number = float(count)
            except (TypeError, ValueError):
                raise ValueError(f"fault {name}: count {count!r} is not a number") from None
            if not math.isfinite(number) or number != int(number) or number < 1:
                raise ValueError(f"fault {name}: count {count!r} is not a whole number from 1")
            count = int(number)
        value = checked_value(name, DEFAULT_VALUES.get(name) if value is None else value)
        self._faults[name] = {"targets": sorted(chosen), "count": count, "value": value}

    def clear(self) -> None:
        self._faults.clear()
        self._removed(None)

    def take(self, name: str, target: str | None = None) -> dict | None:
        fault = self._faults.get(name)
        if fault is None or (target is not None and target not in fault["targets"]):
            return None
        if fault["count"] is not None:
            fault["count"] -= 1
            if fault["count"] <= 0:
                del self._faults[name]
        self._record("fault", name if target is None else f"{name} on {target}", name != "latency")
        return dict(fault)

    def peek(self, name: str) -> dict | None:
        fault = self._faults.get(name)
        return None if fault is None else dict(fault)

    def active(self) -> dict:
        return {name: dict(fault, targets=list(fault["targets"])) for name, fault in self._faults.items()}


@dataclass
class Options:
    serial: str = SERIAL
    firmware: int = 1021
    hardware: int = 1000
    settings: bytes | None = None
    names: bytes | None = None
    state_path: Path | None = None
    status_period_ms: int = STATUS_PERIOD_MS
    seed: int = 0x2F6E2B1D
    rules: Rules = field(default_factory=Rules)
    refused_writes: str = "ack"
    faults: Sequence[tuple[str, float | None]] = ()
    paced: bool = True


class Listener(Protocol):
    def in_ready(self, endpoint: int) -> None: ...

    def power(self, on: bool) -> None: ...


def delay_of(fault: dict | None) -> int:
    return int(fault["value"]) if fault else 0


class Device:
    reads = FEATURE_READS
    writes = REPORT_WRITES
    status_endpoint, answer_endpoint, packet_endpoint = INTERRUPT_IN, BULK_IN, BULK_OUT

    def __init__(self, clock: Clock, options: Options | None = None):
        self.options = options or Options()
        serial_halves(self.options.serial)
        self.lock = threading.RLock()
        self.clock = clock
        self.descriptors = self._descriptors()
        self.usb = UsbState()
        self.memory = self._memory()
        self.firmware = Firmware()
        self.plant = Plant(self.options.seed)
        self.counters: dict[str, int] = {}
        self.events: deque[str] = deque(maxlen=400)
        self.faults = Faults(self.record, self._fault_removed)
        for name, value in self.options.faults:
            self.faults.set(name, value=value)
        self.random = random.Random(self.options.seed)
        self.template = fixture("input-01.bin")
        self.listeners: list[Listener] = []
        self.powered = False
        self.closed = False
        self._now = clock.now_ms()
        self._series = None
        self._generation = 0
        self._report: bytes | None = None
        self._report_at = 0
        self._report_delay = 0
        self._next_report: bytes | None = None
        self._last_report: bytes | None = None
        self._next_report_ms = 0
        self._report_timer = None
        self._answers: deque[bytes] = deque()
        self._last_bulk_ms: int | None = None
        self._settings_done_ms: int | None = None
        self._last_wedge_ms: int | None = None
        self._wedge: set[str] | None = None
        self._close_pairs = 0
        self.owner: object | None = None
        self.power_on()

    def _descriptors(self):
        return Descriptors(self.options.serial)

    def _memory(self):
        path = self.options.state_path
        if path is not None and Path(path).exists():
            flash = Flash.load(Path(path))
        else:
            flash = Flash.from_dump(self.options.settings, self.options.names)
        return Memory(flash, self.options.rules, None if path is None else Path(path))

    @property
    def now_ms(self) -> int:
        return self._now

    def record(self, kind: str, text: str, log: bool = True) -> None:
        with self.lock:
            self.counters[kind] = self.counters.get(kind, 0) + 1
            if log:
                self.events.append(f"{self._now} {kind}: {text}")

    def add_listener(self, listener: Listener) -> None:
        with self.lock:
            if listener not in self.listeners:
                self.listeners.append(listener)

    def remove_listener(self, listener: Listener) -> None:
        with self.lock:
            if listener in self.listeners:
                self.listeners.remove(listener)

    def claim(self, owner: object) -> bool:
        with self.lock:
            if self.owner is not None and self.owner is not owner:
                return False
            self.owner = owner
            return True

    def release(self, owner: object) -> None:
        with self.lock:
            if self.owner is not owner:
                return
            self.owner = None
            self._reset_timing("detach")
            for listener in list(self.listeners):
                free = getattr(listener, "device_free", None)
                if listener is not owner and free is not None:
                    free()

    def _in_ready(self, endpoint: int) -> None:
        for listener in list(self.listeners):
            listener.in_ready(endpoint)

    def _latency(self, reply: Reply, target: str) -> Reply:
        extra = delay_of(self.faults.take("latency", target))
        if self.options.paced and not reply.delay_ms:
            if target == "usb":
                extra += 4 + 2 * ((len(reply.data) + 63) // 64)
            else:
                extra += REPORT_MS.get(target, 0)
        return replace(reply, delay_ms=reply.delay_ms + extra) if extra else reply

    def _firmware_number(self, fault: dict | None = None) -> int:
        fault = fault or self.faults.peek("firmware")
        return int(fault["value"]) if fault else self.options.firmware

    def _clear_buffers(self) -> None:
        self._generation += 1
        self._report = self._next_report = None
        self._report_at = self._report_delay = 0
        self._answers.clear()


    def power_on(self) -> None:
        with self.lock:
            if self.powered or self.closed:
                return
            self._now = self.clock.now_ms()
            self.usb = UsbState(alt={n: 0 for n, *_ in self.descriptors.interfaces()})
            self._clear_buffers()
            self._last_report = None
            self._last_bulk_ms = None
            self.memory.power_on(self._now, old_settings=self.faults.take("old-settings") is not None,
                                 factory_names=self.faults.take("factory-names") is not None)
            self.firmware.power_on()
            self._sensor1_word = None
            self._last_sound = None
            self._last_screen = [None] * LED_CONTROLLERS
            self._next_report_ms = self._now + max(TICK_MS, self.options.status_period_ms)
            self._series = self.clock.every(TICK_MS, self._tick, self._now + TICK_MS)
            self.powered = True
            self._schedule_report()
            self.record("power", f"on, start {self.memory.starts()}")
            for listener in list(self.listeners):
                listener.power(True)

    def power_cut(self) -> None:
        with self.lock:
            if not self.powered:
                return
            self._cancel_timers()
            self.memory.power_cut(self._now)
            self.plant.power_cut()
            self._clear_buffers()
            self._reset_timing("power cut")
            self.powered = False
            self.record("power", "cut")
            for listener in list(self.listeners):
                listener.power(False)

    def restart(self, off_ms: int = 0) -> None:
        with self.lock:
            self.power_cut()
            if off_ms > 0:
                self.clock.call_later(off_ms, self.power_on)
            else:
                self.power_on()

    def close(self) -> None:
        with self.lock:
            self.closed = True
            self._cancel_timers()
            if self.powered:
                self.memory.power_cut(self._now)
                self.powered = False
            if self.options.state_path is not None:
                self.memory.flash.store(Path(self.options.state_path))


    def _cancel_timers(self) -> None:
        if self._series is not None:
            self._series.cancel()
            self._series = None
        if self._report_timer is not None:
            self._report_timer.cancel()
            self._report_timer = None

    def _schedule_report(self) -> None:
        if self._next_report_ms < self._now + TICK_MS:
            deadline = self._next_report_ms
            self._report_timer = self.clock.call_at(deadline, lambda: self._between_ticks(deadline))

    def _between_ticks(self, deadline: int) -> None:
        with self.lock:
            if self.powered and not self.closed and deadline == self._next_report_ms:
                self._report_timer = None
                self._next_report_ms += max(TICK_MS, self.options.status_period_ms)
                self._send_status()

    def _tick(self) -> None:
        with self.lock:
            if not self.powered:
                return
            self._now += TICK_MS
            self._advance()
            if self._now >= self._next_report_ms:
                self._next_report_ms += max(TICK_MS, self.options.status_period_ms)
                self._send_status()
            self._schedule_report()

    def _advance(self):
        readings = self.plant.readings()
        self._sensor1_word = sensor1_word(readings.temperatures[0])
        drives = self.firmware.tick(self.memory.parsed, readings, self._now)
        self.plant.step(TICK_MS, [drive.output for drive in drives], [drive.boosting for drive in drives])
        self.memory.tick(self._now)

    def status_report(self, serial: tuple[int, int] | None = None, firmware: int | None = None) -> bytes:
        with self.lock:
            now = self._now
            readings = self.plant.readings()
            sensed = self.firmware.sensed
            fans = tuple(
                FanStatus(power=drive.output, voltage=reading.voltage, current=reading.current,
                          electrical=reading.electrical, rpm=reading.rpm, torque=reading.torque, flags=flags)
                for drive, reading, flags in zip(self.firmware.drives, readings.fans, self.firmware.flags))
            status = Status(
                serial=serial or serial_halves(self.options.serial), hardware=self.options.hardware,
                firmware=self._firmware_number() if firmware is None else firmware,
                saved_checksum=self.memory.saved_checksum(now),
                uptime=self.memory.uptime(now), starts=self.memory.starts(),
                operating_seconds=self.memory.operating_seconds(now),
                temperatures=tuple(sensed.temperatures), software=tuple(sensed.software),
                sensor1_raw=self._sensor1_word,
                software_units=sensed.units,
                supply=readings.supply, total_current=sum(fan.current for fan in fans),
                total_power=sum(fan.electrical for fan in fans), flow=sensed.flow, fans=fans,
                controllers=tuple(self.firmware.controller_status()),
                alarms_now=self.firmware.alarms_now, alarms_seen=self.firmware.alarms_seen,
                current_halves=tuple(reading.current_halves for reading in readings.fans))
            return build_status(status, self.template)

    def _faulted_status(self) -> bytes:
        fault = self.faults.take("serial", "status")
        serial = None
        if fault:
            value = fault["value"]
            if isinstance(value, str):
                serial = serial_halves(value)
            else:
                serial = (int(value) & 0xFFFF, serial_halves(self.options.serial)[1])
        firmware = self.faults.take("firmware")
        report = self.status_report(serial, None if firmware is None else self._firmware_number(firmware))
        if self.faults.take("garbage", "status"):
            report = report[:1] + self._garbage(len(report) - 1)
        fault = self.faults.take("short", "status") or self.faults.take("long", "status")
        if fault:
            length = int(fault["value"])
            report = report[:length] + bytes(max(0, length - len(report)))
        return report

    def _garbage(self, length: int) -> bytes:
        return bytes(self.random.getrandbits(8) for _ in range(length))

    def _send_status(self) -> None:
        if self.faults.take("silent", "status"):
            return
        if self._last_report is not None and self.faults.take("stale", "status"):
            report = self._last_report
        else:
            report = self._faulted_status()
        self._last_report = report
        self._offer(report)

    def _offer(self, report: bytes) -> None:
        if self._report is None or self._report_at == 0:
            self._report, self._report_at = report, 0
        else:
            self._next_report = report
        self._in_ready(self.status_endpoint)


    def _endpoint_refusal(self, endpoint: int, wanted: int) -> Reply | None:
        if not self.powered:
            return Reply(ERROR)
        if endpoint != wanted or endpoint in self.usb.halted:
            return Reply(STALL)
        return None

    def interrupt_in(self, endpoint: int, length: int) -> Reply | None:
        with self.lock:
            refusal = self._endpoint_refusal(endpoint, self.status_endpoint)
            if refusal is not None:
                return refusal
            if self._report is None:
                return None
            if self.faults.take("halt", "status"):
                self.usb.halted.add(self.status_endpoint)
                return Reply(STALL)
            report, at = self._report, self._report_at
            if at == 0:
                self._report_delay = delay_of(self.faults.take("latency", "status"))
            delay = self._report_delay
            chunk = report[at:at + max(0, length)]
            self._report_at = at + len(chunk)
            if self._report_at >= len(report):
                self._report, self._report_at, self._next_report = self._next_report, 0, None
                self._report_delay = 0
            return Reply(OK, chunk, delay_ms=delay)

    def bulk_in(self, endpoint: int, length: int) -> Reply | None:
        with self.lock:
            refusal = self._endpoint_refusal(endpoint, self.answer_endpoint)
            if refusal is not None:
                return refusal
            if not self._answers:
                return None
            if self.faults.take("halt", "query"):
                self.usb.halted.add(self.answer_endpoint)
                return Reply(STALL)
            answer = self._answers.popleft()
            reply = Reply(BABBLE, answer[:length]) if length < len(answer) else Reply(OK, answer)
            return self._latency(reply, "query")

    def _add_answer(self, answer: bytes, generation: int) -> None:
        with self.lock:
            if generation != self._generation or not self.powered:
                return
            self._answers.append(answer)
            self._in_ready(self.answer_endpoint)

    def _write_fault(self, target: str) -> Reply | None:
        if self.faults.take("disconnect", target):
            self.record("disconnect", f"dropped the connection at {target}")
            return Reply(DROP)
        if self.faults.take("hang", target):
            return Reply(HANG)
        if self.faults.take("stall", target):
            return Reply(STALL)
        return None

    def bulk_out(self, endpoint: int, data: bytes) -> Reply:
        with self.lock:
            refusal = self._endpoint_refusal(endpoint, self.packet_endpoint)
            if refusal is not None:
                return refusal
            data = bytes(data)
            self._last_bulk_ms = self._now
            if is_query(data):
                self._query()
                return self._latency(Reply(OK, actual=len(data)), "query")
            target = BULK_TARGETS.get(data[0] if data else -1, "unknown")
            faulty = self._write_fault(target)
            if faulty is not None:
                return faulty
            if self.faults.take("reject", target):
                self.record("rejected", target)
            else:
                self._take_bulk(target, data)
            reply = Reply(OK, actual=len(data), delay_ms=delay_of(self.faults.take("slow", target)))
            return self._latency(reply, target)

    def _query(self) -> None:
        self.record("query", "device query")
        answer = query_answer(serial_halves(self.options.serial), self.options.hardware,
                              self._firmware_number(self.faults.take("firmware")), self.memory.profile())
        if self.faults.take("garbage", "query"):
            answer = self._garbage(len(answer))
        delay = delay_of(self.faults.take("slow", "query"))
        generation = self._generation
        if delay:
            self.clock.call_later(delay, lambda: self._add_answer(answer, generation))
        else:
            self._add_answer(answer, generation)

    def _take_bulk(self, target: str, data: bytes) -> None:
        try:
            if target == "sensors":
                packet = parse_software_sensors(data)
                self.firmware.software.supply(packet.values, self.clock.now_ms(), packet.units)
                self.record("sensors", data[1:33].hex())
            elif target == "overrides":
                overrides = parse_overrides(data)
                self.firmware.overrides = [Override(*values) for values in overrides]
                self.record("overrides", json.dumps([list(values) for values in overrides[:8]]))
            elif target == "sound":
                self._last_sound = parse_sound(data)
                self.record("sound", "sound packet", log=False)
            elif target == "screen":
                packet = parse_screen(data)
                self._last_screen[packet.controller] = packet.raw
                self.record("screen", f"LED controller {packet.controller}", log=False)
            else:
                self.record("unknown", f"bulk packet {data[:8].hex()} of {len(data)} bytes")
        except PacketError as error:
            self.record("refused", f"bulk packet {data[:8].hex()} of {len(data)} bytes: {error}")

    def control(self, setup: bytes, data: bytes = b"") -> Reply:
        with self.lock:
            if not self.powered:
                return Reply(ERROR)
            request = Setup.parse(bytes(setup))
            data = bytes(data)
            reply = self.descriptors.answer(request, data, self.usb)
            if reply is None:
                return self._report_request(request, data)
            if (request.request_type, request.request) == (0x00, 0x09) and reply.kind == OK:
                self._clear_buffers()
            if reply.kind == STALL:
                self.record("stalled", f"control {bytes(setup).hex()}")
            return self._latency(reply, "usb")

    def _eproto(self, report_type: int, report_id: int) -> bool:
        if report_type != 3 or report_id not in (3, 8) or self._last_bulk_ms is None:
            return False
        fault = self.faults.peek("eproto")
        if fault is None or self._now - self._last_bulk_ms > fault["value"]:
            return False
        return self.faults.take("eproto", "settings" if report_id == 3 else "names") is not None

    def _busy(self, target: str | None) -> bool:
        if target not in ("settings", "names") or self._settings_done_ms is None:
            return False
        fault = self.faults.peek("busy")
        if fault is None or self.clock.now_ms() - self._settings_done_ms > fault["value"]:
            return False
        return self.faults.take("busy", target) is not None

    def _wedged(self, target: str | None) -> Reply | None:
        if self._wedge is None or target not in self._wedge:
            return None
        self.record("stalled", f"wedged {target}")
        return Reply(STALL)

    def _close_write(self) -> bool:
        fault = self.faults.peek("wedge")
        last = self._last_wedge_ms
        return (fault is not None and self._wedge is None and last is not None
                and self.clock.now_ms() - last <= fault["value"])

    def _wedge_now(self, data: bytes) -> bool:
        if self._close_pairs + 1 < WEDGE_PAIRS or not self.memory.accepts_settings(data):
            return False
        fault = self.faults.take("wedge")
        self._close_pairs = 0
        self._wedge = set(fault["targets"])
        self.record("wedge", f"settings write {self.clock.now_ms() - self._last_wedge_ms} ms after the last, "
                             f"close pair {WEDGE_PAIRS}: hangs")
        return True

    def _reset_timing(self, why: str) -> None:
        self._settings_done_ms = None
        self._unwedge(why)

    def _fault_removed(self, name: str | None) -> None:
        if name in (None, "wedge"):
            with self.lock:
                self._unwedge("the fault switched off")

    def _unwedge(self, why: str) -> None:
        self._close_pairs = 0
        self._last_wedge_ms = None
        if self._wedge is not None:
            self._wedge = None
            self.record("unwedge", f"cleared by {why}")

    def _report_request(self, request: Setup, data: bytes) -> Reply:
        report_type, report_id = request.value >> 8, request.value & 0xFF
        reading = request.request_type == 0xA1
        target = (self.reads if reading else self.writes).get((report_type, report_id))
        wedged = self._wedged(target)
        if wedged is not None:
            return wedged
        if self._eproto(report_type, report_id):
            return Reply(ERROR)
        if reading:
            if self._busy(target):
                self.record("stalled", f"busy {target}")
                return Reply(STALL)
            return self._get_report(request, target)
        return self._set_report(request, data, report_type, target)

    def _get_report(self, request: Setup, target: str | None) -> Reply:
        if target is None:
            self.record("stalled", f"GET_REPORT {request.value:04x}")
            return Reply(STALL)
        if target == "status":
            report = self._faulted_status()
        else:
            report = self.memory.settings if target == "settings" else self.memory.names
            if self.faults.take("garbage", target):
                report = self._garbage(len(report))
            elif self.faults.take("checksum", target):
                report = report[:-2] + bytes([report[-2] ^ 0x5A, report[-1] ^ 0xA5])
        reply = Reply(OK, bytes(report[:request.length]), delay_ms=delay_of(self.faults.take("slow", target)))
        return self._latency(reply, target)

    def _set_report(self, request: Setup, data: bytes, report_type: int, target: str | None) -> Reply:
        if target is None or (report_type == 3 and target == "save" and not self.options.rules.feature_save):
            self.record("refused", f"SET_REPORT {request.value:04x} of {len(data)} bytes")
            return Reply(STALL)
        faulty = self._write_fault(target)
        if faulty is not None:
            return faulty
        accepted_settings = False
        close = target == "write-settings" and self._close_write()
        if self.faults.take("reject", target):
            self.record("rejected", target)
        elif close and self._wedge_now(data):
            return Reply(HANG)
        elif not self._apply_write(target, data):
            self.record("refused", f"{target} of {len(data)} bytes")
            if self.options.refused_writes == "stall":
                return Reply(STALL)
        elif target == "write-settings":
            accepted_settings = True
            if self.faults.peek("wedge") is not None:
                self._last_wedge_ms = self.clock.now_ms()
                if close:
                    self._close_pairs += 1
        reply = Reply(OK, actual=len(data), delay_ms=delay_of(self.faults.take("slow", target)))
        reply = self._latency(reply, target)
        if accepted_settings:
            self._settings_done_ms = self.clock.now_ms() + reply.delay_ms
        return reply

    def set_environment(self, changes):
        return self.plant.set_environment(changes)

    def _apply_write(self, target: str, data: bytes) -> bool:
        if target == "write-settings":
            done = self.memory.write_settings(data, self._now)
        elif target == "write-names":
            done = self.memory.write_names(data, self._now)
        else:
            done = self.memory.save(data, self._now)
        if done:
            self.record(target, f"checksum {data[-2:].hex()}" if target != "save" else
                        f"settings {(self.memory.settings or b'')[-2:].hex()}")
        return done

    def set_configuration(self, value: int) -> bool:
        setup = bytes([0x00, 0x09, value & 0xFF, 0, 0, 0, 0, 0])
        return self.control(setup).kind == OK

    def get_configuration(self) -> int:
        with self.lock:
            return self.usb.configuration

    def set_alt_setting(self, interface: int, alt: int) -> bool:
        setup = bytes([0x01, 0x0B, alt & 0xFF, 0, interface & 0xFF, 0, 0, 0])
        return self.control(setup).kind == OK

    def get_alt_setting(self, interface: int) -> int | None:
        with self.lock:
            return self.usb.alt.get(interface)

    def reset(self) -> None:
        with self.lock:
            self.usb.reset()
            self._clear_buffers()
            self.record("reset", "USB reset")
            self._reset_timing("USB reset")


    def state(self) -> dict:
        with self.lock:
            now = self._now
            readings = self.plant.readings()
            sensed = self.firmware.sensed
            return {
                "serial": self.options.serial, "firmware": self._firmware_number(),
                "settings": self.memory.settings.hex(), "names": self.memory.names.hex(),
                "saved-settings": self.memory.flash.settings.hex(), "saved-names": self.memory.flash.names.hex(),
                "overrides": [[o.input_offset, o.output_offset, o.scale] for o in self.firmware.overrides],
                "software": list(self.firmware.software.values(now)),
                "last-sound": list(self._last_sound) if self._last_sound is not None else None,
                "last-screen": [None if raw is None else raw.hex() for raw in self._last_screen],
                "drive": [{"controller": drive.controller / 100, "output": drive.output / 100,
                           "rpm": reading.rpm, "boost": drive.boosting}
                          for drive, reading in zip(self.firmware.drives, readings.fans)],
                "temperatures": [None if t is None else t / 100 for t in sensed.temperatures],
                "flow": sensed.flow / 10,
                "alarms": [self.firmware.alarms_now, self.firmware.alarms_seen],
                "faults": self.faults.active(), "counters": dict(self.counters),
                "starts": self.memory.starts(), "environment": self.plant.environment(),
                "uptime": self.memory.uptime(now) / 10, "saved-checksum": self.memory.saved_checksum(now),
                "profile": self.memory.profile(), "signal": self.firmware.signal,
                "flags": list(self.firmware.flags), "time-ms": now, "powered": self.powered,
                "wedged": self._wedge is not None,
            }
