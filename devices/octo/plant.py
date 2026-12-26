import math
from dataclasses import dataclass
from typing import Sequence

from devices.virtual_d5 import FULL, VirtualD5
from devices.virtual_fan import VirtualFan

from .readout import READING_HELD_MS, Readout

KINDS = ("fan", "pump", "empty", "spare", "virtual_fan", "virtual_d5")
ATTACHED = ("virtual_fan", "virtual_d5")
EMPTY_RPM = 1500
STARTS, STOPS = 1000, 500
SIGNAL_AFTER_START_MS = BOOST_AFTER_READING_MS = 2000
STALLED_MA = 7
SPEED_KEPT_PER_S = 0.7
WATER_START, WATER_PULL, WATER_NOISE = 33.5, 0.01, 0.06
WATER_LIMITS = (20.0, 45.0)
SUPPLY = 1216
METER_PULSES = 169
TEMPERATURE_LIMITS = (-327.67, 327.66)
SENSOR1_WORDS = ((3196, 38148), (3213, 38056), (3226, 37984), (3264, 37765), (3274, 37705),
                 (3310, 37491), (3335, 37347), (3377, 37093), (3387, 37039))
SPARE_CURVE = ((500, 0, 0), (1000, 160, 2), (1500, 230, 3), (2500, 405, 7), (4000, 655, 12),
               (6000, 910, 27), (8000, 1190, 49), (10000, 1390, 81))


def spare_target(power: int) -> tuple[float, float]:
    if power <= STOPS:
        return 0, 0
    for (lo, a, x), (hi, b, y) in zip(SPARE_CURVE, SPARE_CURVE[1:]):
        if power <= hi:
            fraction = (power - lo) / (hi - lo)
            return a + (b - a) * fraction, x + (y - x) * fraction
    raise ValueError("power exceeds 100%")


def sensor1_word(temperature: int | None) -> int | None:
    if temperature is not None:
        for (lo, a), (hi, b) in zip(SENSOR1_WORDS, SENSOR1_WORDS[1:]):
            if lo <= temperature <= hi:
                return round(a + (b - a) * (temperature - lo) / (hi - lo))
    return None


@dataclass
class Header:
    kind: str = "fan"
    full_rpm: int = 1500
    full_ma: int = 20
    number: int = 0

    def __str__(self) -> str:
        if self.kind == "virtual_d5":
            return self.kind
        return f"{self.kind}:{self.number or self.full_rpm}"


@dataclass(frozen=True)
class FanReading:
    rpm: int
    voltage: int
    current: int
    electrical: int
    torque: int
    speed_signal: bool
    current_halves: int = 0
    boost_over: bool | None = None


@dataclass(frozen=True)
class Readings:
    temperatures: tuple[int | None, ...]
    flow_pulses_per_hour: int | None
    supply: int
    fans: tuple[FanReading, ...]


class Noise:
    def __init__(self, seed: int):
        self.state = seed & 0xFFFFFFFF or 1

    def next(self) -> float:
        x = self.state
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        self.state = x
        return (x >> 8) / 16777216 - 0.5


class Spin:
    def __init__(self):
        self.stop()

    def stop(self) -> None:
        self.turns = False
        self.since_ms = READING_HELD_MS + 1
        self.speed = 0.0
        self.reading = 0
        self.current = 0.0
        self.boost_lag_ms = 0

    def spare_step(self, dt_ms: int, power: int, boosting: bool) -> None:
        self.boost_lag_ms = 1150 if boosting else max(0, self.boost_lag_ms - dt_ms)
        if not self.turns:
            self.speed = self.current = 0.0
            self.boost_lag_ms = 0
            if self.since_ms >= (2000 if power == 0 else 3000):
                self.reading = 0
            return
        rpm, ma = spare_target(power)
        if self.since_ms <= 500:
            self.current = 46
            return
        if self.since_ms <= 2500 and power == 10000:
            self.current = ma + 40 - (self.since_ms - 1000) * 0.018
        else:
            self.current = ma
        if self.boost_lag_ms:
            if self.since_ms < 2100:
                return
            if not boosting and self.boost_lag_ms > 500:
                self.current = (self.current + SPARE_CURVE[-1][2]) / 2
            rpm = SPARE_CURVE[-1][1]
        elif self.since_ms < 1750 and power < 10000:
            return
        gap = rpm - self.speed
        if abs(gap) > 55:
            rate = max(120, rpm * 0.28) if gap > 0 else 300
            if self.boost_lag_ms:
                rate = 450
            self.speed += max(-rate, min(rate, gap)) * dt_ms / 1000
        else:
            self.speed += max(-2, min(2, gap)) * dt_ms / 1000
        self.reading = round(self.speed)

    def signal(self) -> bool:
        return self.since_ms >= SIGNAL_AFTER_START_MS if self.turns else self.reading > 0


class Attached:
    """A measured fan or pump, seen through the OCTO's speed readout."""

    def __init__(self, model: VirtualFan | VirtualD5, share: int = Readout.SHARE):
        self.model = model
        self.readout = Readout(share)
        self.halves = 0

    @property
    def reading(self) -> int:
        return self.readout.shown

    def stop(self) -> None:
        self.model.stop()
        self.readout.stop()
        self.halves = 0

    def begin(self, rpm: int, due_ms: int = Readout.FIRST_MS) -> None:
        """Go on from a speed that has been shown for a while. The next reading is due in `due_ms`."""
        self.stop()
        self.readout.due_ms = due_ms
        if rpm:
            self.model.turns = True
            self.model.speed = self.readout.value = self.readout.measured = float(rpm)
            self.readout.shown, self.readout.shown_ms, self.readout.silent_ms = rpm, BOOST_AFTER_READING_MS, 0

    def step(self, dt_ms: int, power: int, noise: float) -> None:
        self.model.step(dt_ms, power)
        self.readout.step(dt_ms, self.model.speed)
        halves = self.model.current_halves
        self.halves = max(0, round(halves + noise)) if halves else 0

    def signal(self) -> bool:
        return self.reading > 0

    def boost_over(self) -> bool:
        return self.readout.shown_ms >= BOOST_AFTER_READING_MS


def default_headers() -> list[Header]:
    return [attached("virtual_fan", n + 1) for n in range(6)] + [attached("virtual_d5"), Header("empty", EMPTY_RPM)]


def attached(kind: str, number: int = 0) -> Header:
    if kind == "virtual_d5":
        return Header(kind, FULL, 0)
    fan = VirtualFan(number).fan
    return Header(kind, fan.rpm[-1], round(fan.half_ma[-1] / 2), number)


def parse_header(text: str, keep: Header) -> Header:
    kind, _, rpm = str(text).partition(":")
    if kind not in KINDS:
        raise ValueError(f"header kind {kind!r} is not one of {', '.join(KINDS)}")
    if kind == "virtual_d5":
        if rpm:
            raise ValueError("virtual_d5 takes no speed")
        return attached(kind)
    if kind == "virtual_fan":
        return attached(kind, int(rpm or 1))
    if kind == "spare":
        if rpm and rpm != str(SPARE_CURVE[-1][1]):
            raise ValueError("the spare fan has a fixed speed curve")
        return Header(kind, *SPARE_CURVE[-1][1:])
    if keep.kind in ("spare", *ATTACHED):
        keep = Header()
    full_ma = (keep.full_ma or Header().full_ma) if kind == "fan" else keep.full_ma
    return Header(kind, int(rpm) if rpm else keep.full_rpm, full_ma)


def spin_for(header: Header) -> "Spin | Attached":
    if header.kind not in ATTACHED:
        return Spin()
    return Attached(VirtualFan(header.number) if header.kind == "virtual_fan" else VirtualD5())


class Plant:
    def __init__(self, seed: int = 0x2F6E2B1D, headers: Sequence[Header] | None = None):
        self.noise = Noise(seed)
        self.headers = list(headers) if headers is not None else default_headers()
        if len(self.headers) != 8:
            raise ValueError("the OCTO has 8 fan headers")
        self.spins = [spin_for(header) for header in self.headers]
        self.water = WATER_START
        self.water_ms = 0
        self.drift = True
        self.fixed_water: float | None = None
        self.sensors: dict[int, float | None] = {}
        self.flow: float | None = None
        self.meter_pulses = METER_PULSES
        self.supply = SUPPLY
        self.powers = [0] * 8
        self._readings = self._read()

    def step(self, dt_ms: int, powers: Sequence[int], boosts: Sequence[bool] = ()) -> None:
        self.powers = [max(0, min(10000, int(p))) for p in powers]
        self.water_ms += dt_ms
        while self.water_ms >= 1000:
            self.water_ms -= 1000
            if self.drift:
                self.water += self.noise.next() * WATER_NOISE + (WATER_START - self.water) * WATER_PULL
                self.water = min(max(self.water, WATER_LIMITS[0]), WATER_LIMITS[1])
        kept = SPEED_KEPT_PER_S ** (dt_ms / 1000)
        for n, (header, spin, power) in enumerate(zip(self.headers, self.spins, self.powers)):
            if header.kind == "empty":
                spin.stop()
                continue
            if header.kind in ATTACHED:
                spin.step(dt_ms, power, self.noise.next())
                continue
            if spin.turns and power <= STOPS:
                spin.turns, spin.since_ms = False, 0
            elif not spin.turns and power >= STARTS:
                spin.turns, spin.since_ms = True, 0
            spin.since_ms += dt_ms
            if header.kind == "spare":
                spin.spare_step(dt_ms, power, bool(boosts) and boosts[n])
                continue
            target = header.full_rpm * power / 10000 if spin.turns else 0.0
            spin.speed = target + (spin.speed - target) * kept
            if spin.turns:
                spin.reading = max(0, int(spin.speed + self.noise.next() * 6))
            elif spin.since_ms > READING_HELD_MS:
                spin.reading = 0
        self._readings = self._read()

    def _fan(self, header: Header, spin: Spin, power: int) -> FanReading:
        voltage = self.supply if power > 0 else 0
        signal = spin.signal()
        if header.kind in ATTACHED:
            halves = spin.halves
        elif header.kind == "spare":
            halves = round(2 * spin.current) if power else 0
            if spin.boost_lag_ms and spin.since_ms < 4000:
                signal = False
        elif power <= 0 or header.kind != "fan":
            halves = 0
        elif spin.turns:
            halves = int(2 * header.full_ma * (power / 10000) ** 1.6)
        else:
            halves = 2 * STALLED_MA
        current = halves // 2
        electrical = voltage * current // 1000
        rpm = spin.reading
        torque = int(electrical / (rpm * 2 * math.pi / 60) * 100) if rpm > 1 else 0
        boost_over = spin.boost_over() if header.kind in ATTACHED else signal
        return FanReading(rpm, voltage, current, electrical, torque, signal, halves, boost_over)

    def _temperature(self, n: int) -> int | None:
        if n in self.sensors:
            value = self.sensors[n]
        elif n == 0:
            value = self.fixed_water if self.fixed_water is not None else self.water
        else:
            value = None
        return None if value is None else round(value * 100)

    def _read(self) -> Readings:
        return Readings(
            tuple(self._temperature(n) for n in range(4)),
            None if self.flow is None else round(self.flow * self.meter_pulses),
            self.supply,
            tuple(self._fan(h, s, p) for h, s, p in zip(self.headers, self.spins, self.powers)),
        )

    def readings(self) -> Readings:
        return self._readings

    def power_cut(self) -> None:
        for spin in self.spins:
            spin.stop()
        self.powers = [0] * 8
        self._readings = self._read()

    def environment(self) -> dict:
        return {
            "water": self.fixed_water,
            "drift": self.drift,
            "flow": self.flow,
            "sensors": {str(n + 1): "none" if v is None else v for n, v in sorted(self.sensors.items())},
            "headers": {str(n + 1): str(h) for n, h in enumerate(self.headers)},
            "supply": self.supply / 100,
            "pulses": self.meter_pulses,
        }

    def set_environment(self, changes: dict) -> dict:
        unknown = set(changes) - {"water", "drift", "flow", "sensors", "headers", "supply", "pulses"}
        if unknown:
            raise ValueError(f"unknown environment keys: {', '.join(sorted(unknown))}")
        fixed_water, drift, flow = self.fixed_water, self.drift, self.flow
        pulses, supply = self.meter_pulses, self.supply
        sensors, headers = dict(self.sensors), list(self.headers)
        if "water" in changes:
            fixed_water = None if changes["water"] is None else temperature("water", changes["water"])
        if "drift" in changes:
            drift = bool(changes["drift"])
        if "flow" in changes:
            flow = None if changes["flow"] is None else max(0.0, finite("flow", changes["flow"]))
        if "pulses" in changes:
            pulses = int(finite("pulses", changes["pulses"]))
            if not 0 < pulses <= 0xFFFF:
                raise ValueError("pulses per litre must be within 1..65535")
        if "supply" in changes:
            supply = round(finite("supply", changes["supply"]) * 100)
            if not 0 <= supply <= 0xFFFF:
                raise ValueError("supply must be within 0..655.35 V")
        for key, value in dict(changes.get("sensors") or {}).items():
            n = index("sensor", key, 4)
            if value is None or value == "drop":
                sensors.pop(n, None)
            else:
                sensors[n] = None if value == "none" else temperature(f"sensor{key}", value)
        for key, value in dict(changes.get("headers") or {}).items():
            n = index("header", key, 8)
            headers[n] = parse_header(value, headers[n])
        self.fixed_water, self.drift, self.flow = fixed_water, drift, flow
        self.meter_pulses, self.supply, self.sensors = pulses, supply, sensors
        for n, header in enumerate(headers):
            if header != self.headers[n] and {header.kind, self.headers[n].kind} & set(ATTACHED):
                self.spins[n] = spin_for(header)
            elif header != self.headers[n] and (header.kind in ("empty", "spare") or self.headers[n].kind == "spare"):
                self.spins[n].stop()
        self.headers = headers
        self._readings = self._read()
        return self.environment()


def finite(name: str, value) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name}: {value!r} is not a number") from None
    if not math.isfinite(number):
        raise ValueError(f"{name}: {value!r} is not a finite number")
    return number


def temperature(name: str, value) -> float:
    number = finite(name, value)
    if not TEMPERATURE_LIMITS[0] <= number <= TEMPERATURE_LIMITS[1]:
        raise ValueError(f"{name}: {number} °C is outside {TEMPERATURE_LIMITS[0]}..{TEMPERATURE_LIMITS[1]}")
    return number


def index(name: str, key, count: int) -> int:
    try:
        n = int(key) - 1
    except (TypeError, ValueError):
        raise ValueError(f"{name} {key!r} is not a number") from None
    if not 0 <= n < count:
        raise ValueError(f"{name} {key} is not 1..{count}")
    return n
