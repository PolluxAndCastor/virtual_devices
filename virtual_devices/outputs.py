"""The outputs of an OCTO, QUADRO or D5 NEXT: where their reports hold them, and a model of them.

The model is the OCTO as it was measured (`devices/octo/firmware.py`, `virtual_fan`, `virtual_d5` and `readout.py`)
with the numbers `fit` found in a recording. On a QUADRO and a D5 NEXT the same rules are **assumed** until a recording
with a control test says otherwise.
"""

import math
from dataclasses import asdict, dataclass, replace

from devices.octo.device import TICK_MS
from devices.octo.firmware import FANS, FOLLOW_FIRST, FOLLOW_LAST, SOFTWARE_SENSORS, Firmware, Override
from devices.octo.plant import Attached, FanReading, Readings
from devices.octo.reports import Channel, FanSetup, Settings, _channel, _fan_setup, i16, parse_overrides, put16, u16
from devices.virtual_d5 import Pump, VirtualD5
from devices.virtual_fan import Fan, Motion, VirtualFan
from .families import MISSING, row

SENSORS, OVERRIDES = 4, 12
UNUSED = FanSetup(0, 0, 10_000, 10_000, 0, False, False), Channel(0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0, ((0, 0),) * 16)


def word(data, at):
    return None if data[at:at + 2] == MISSING else i16(data, at)


@dataclass(frozen=True)
class Reading:
    """What one status report says about the sensors and outputs. Without a `controller` the report has no such field."""

    temperatures: tuple
    software: tuple
    flow: int
    powers: tuple
    rpm: tuple
    halves: tuple
    flags: tuple
    controllers: tuple


@dataclass(frozen=True)
class Layout:
    """Offsets from the report ID: the setup and control record of each output in the settings, the rest in the status."""

    setups: tuple
    controls: tuple
    outputs: tuple
    temperatures: tuple
    software: tuple
    units: int | None
    flow: int
    supply: int
    echoes: tuple = ()
    halves: tuple = ()
    totals: tuple = ()
    flags: bool = False
    software_source: int = 5

    def settings(self, report):
        """The settings as the measured OCTO has them. Offsets and litres are left at 0, as the status is after them."""
        fans = [_fan_setup(report, at) for at in self.setups]
        channels = [_channel(report, at + 1) for at in self.controls]
        moved = 5 - self.software_source
        channels = [replace(c, source=c.source + moved) if c.source >= self.software_source else c for c in channels]
        spare = FANS - len(fans)
        return Settings(bytes(report), 0, 10, 0, (0,) * 4, tuple(fans + [UNUSED[0]] * spare),
                        tuple(channels + [UNUSED[1]] * spare), 0, 0, 0, 0, (0,) * 4, 0, 0, 0)

    def reading(self, data):
        halves = self.halves or [at + 4 for at in self.outputs]
        software = [word(data, at) for at in self.software]
        temperatures = [word(data, at) for at in self.temperatures]
        echoes = self.echoes if self.echoes and self.echoes[-1] + 8 <= len(data) else ()
        return Reading(tuple(temperatures + [None] * (4 - len(temperatures))),
                       tuple(software + [None] * (SOFTWARE_SENSORS - len(software))), u16(data, self.flow),
                       tuple(u16(data, at) for at in self.outputs), tuple(u16(data, at + 8) for at in self.outputs),
                       tuple(u16(data, at) * (1 if self.halves else 2) for at in halves),
                       tuple(data[at + 12] if self.flags else 0 for at in self.outputs),
                       tuple(u16(data, at + 6) for at in echoes))


def outputs(first, count):
    return tuple(range(first, first + 13 * count, 13))


LAYOUTS = {
    "octo": Layout(tuple(range(0x12, 0x12 + 72, 9)), tuple(range(0x5A, 0x5A + 680, 85)), outputs(0x7D, 8), row(0x3D, 4),
                   row(0x45, 16), 0x65, 0x7B, 0x75, tuple(range(0xE5, 0xE5 + 64, 8)), row(0x21, 8), (0x77, 0x79), True),
    "quadro": Layout(tuple(range(0x12, 0x12 + 36, 9)), tuple(range(0x36, 0x36 + 340, 85)), outputs(0x70, 4), row(0x34, 4),
                     row(0x3C, 16), 0x5C, 0x6E, 0x6C, tuple(range(0xA4, 0xA4 + 32, 8))),
    "d5next": Layout((0x2F, 0x38), (0x41, 0x96), (0x5F, 0x6C), (0x57,), row(0x3F, 8), None, 0x59, 0x37, software_source=1),
}


def follows(mode):
    return FOLLOW_FIRST <= mode <= FOLLOW_LAST


def stored(part):
    """The numbers of a fan or pump as `fit.json` keeps them, None for an output with nothing on it."""
    return part and {"kind": "fan" if isinstance(part, Fan) else "pump", **asdict(part)}


def loaded(entry):
    """The fan or pump `stored` wrote. Raises ValueError if they cannot be right."""
    if entry is None:
        return None
    entry = {key: tuple(value) if isinstance(value, list) else value for key, value in entry.items()}
    kind = entry.pop("kind")
    if kind == "fan":
        part = Fan(**entry | {"motion": Motion(**entry["motion"])})
        times = part.motion.up_s, part.motion.down_s, part.motion.rpm_per_s, part.motion.current_s
        fine = 0 <= part.stops < part.starts <= 10_000
    elif kind == "pump":
        part = Pump(**entry)
        times, fine = (part.settles_s, part.rpm_per_s), part.unpowered >= 0
    else:
        raise ValueError(f"no output has a {kind!r}")
    tables = [part.rpm, part.half_ma] if part.half_ma or kind == "fan" else [part.rpm]
    if not (fine and min(times) > 0 and part.powers and list(part.powers) == sorted(set(part.powers))
            and 0 < part.powers[0] and part.powers[-1] <= 10_000
            and all(len(table) == len(part.powers) and min(table) >= 0 for table in tables)):
        raise ValueError(f"the numbers of a {kind} cannot be right")
    return part


def attached(part, share):
    return part and Attached(VirtualFan(fan=part) if isinstance(part, Fan) else VirtualD5(part), share)


class Modelled:
    """The measured OCTO with the fans and pumps of a recording, on the settings, sensors and overrides in force."""

    def __init__(self, layout, parts, share, settings, report, now):
        self.layout, self.now, self.firmware = layout, now, Firmware()
        self.settings = layout.settings(settings)
        self.parts = [attached(part, share) for part in parts]
        reading = layout.reading(report)
        for part, rpm in zip(self.parts, reading.rpm):
            if part:
                part.begin(rpm)
        self.supply = u16(report, layout.supply)
        self.sense(reading)
        self.firmware.tick(self.settings, self.readings(), now)

    def sense(self, reading):
        """Take the sensors as a status report shows them."""
        self.temperatures, self.flow = reading.temperatures, reading.flow
        self.firmware.software.kept = list(reading.software)

    def write(self, kind, data):
        """Take settings, software sensors or overrides."""
        if kind == "feature":
            self.settings = self.layout.settings(data)
        elif data[0] == SENSORS:
            values = [word(data, 1 + 2 * n) for n in range(SOFTWARE_SENSORS)]
            self.firmware.software.kept = [new if new is not None else old
                                           for new, old in zip(values, self.firmware.software.kept)]
        elif data[0] == OVERRIDES:
            self.firmware.overrides = [Override(*words) for words in parse_overrides(data)]

    def readings(self):
        fans = []
        for part, drive in zip(self.parts, self.firmware.drives):
            volts = self.supply if drive.output else 0
            if part is None:
                fans.append(FanReading(0, volts, 0, 0, 0, False, 0, False))
                continue
            current = part.halves // 2
            watts, rpm = volts * current // 1000, part.reading
            torque = int(watts / (rpm * 2 * math.pi / 60) * 100) if rpm > 1 else 0
            fans.append(FanReading(rpm, volts, current, watts, torque, part.signal(), part.halves, part.boost_over()))
        nothing = FanReading(0, 0, 0, 0, 0, False)
        return Readings(self.temperatures, self.flow, self.supply, tuple(fans + [nothing] * (FANS - len(fans))))

    def advance(self, now):
        while self.now + TICK_MS <= now:
            self.now += TICK_MS
            self.firmware.software.at = [self.now] * SOFTWARE_SENSORS
            drives = self.firmware.tick(self.settings, self.readings(), self.now)
            for part, drive in zip(self.parts, drives):
                if part:
                    part.step(TICK_MS, drive.output, 0.0)

    def patched(self, report):
        """The status report with these outputs in it."""
        report, readings, layout = bytearray(report), self.readings().fans, self.layout
        for n, at in enumerate(layout.outputs):
            drive, fan = self.firmware.drives[n], readings[n]
            for k, value in enumerate((drive.output, fan.voltage, fan.current, fan.electrical, fan.rpm, fan.torque)):
                put16(report, at + 2 * k, value)
            if layout.flags:
                report[at + 12] = self.firmware.flags[n]
            if layout.halves:
                put16(report, layout.halves[n], fan.current_halves)
            if layout.echoes and layout.echoes[-1] + 8 <= len(report):
                over = self.firmware.overrides[n]
                words = drive.controller, *((over.scale, over.output_offset, over.input_offset) if layout.flags else ())
                for k, value in enumerate(words):
                    put16(report, layout.echoes[n] + 6 - 2 * k, value)
        for at, name in zip(layout.totals, ("current", "electrical")):
            put16(report, at, sum(getattr(fan, name) for fan in readings))
        return bytes(report)
