from dataclasses import dataclass
from typing import Sequence

from .plant import Readings
from .reports import ControllerStatus, Settings

FANS, CONTROLLERS, SOFTWARE_SENSORS = 8, 10, 16
FULL = 10_000
PRESET, TARGET, CURVE = 0, 1, 2
FOLLOW_FIRST, FOLLOW_LAST = 3, 10
FLOW_SOURCE, SOFTWARE_FIRST = 4, 5
BOOSTING, NO_SPEED = 0x04, 0x08
NO_SPEED_AFTER_MS = 5_000
LIMIT_ALARM_AFTER_MS = 2_000
SIGNAL_PULSE_MS = 1_000
FLOW_ALARM_BIT = 12
STRIP_LIT = 10_000


def wrap32(value: int) -> int:
    return ((value + 0x8000_0000) & 0xFFFF_FFFF) - 0x8000_0000


@dataclass(frozen=True)
class Override:
    input_offset: int = 0
    output_offset: int = 0
    scale: int = 1000


NEUTRAL = Override()


@dataclass(frozen=True)
class Gains:
    p: int
    i: int
    d: int
    reset: int
    hysteresis: int


@dataclass
class Drive:
    controller: int = 0
    output: int = 0
    boosting: bool = False


class TargetController:
    LOOPS_PER_SECOND = 40
    INTEGRAL_FULL = 10_000 * 131_072

    def __init__(self):
        self.memory = self.integral = self.loops = self.held = 0

    def run_loop(self, error: int, gains: Gains) -> None:
        self.integral = max(0, min(self.INTEGRAL_FULL, wrap32(self.integral + wrap32(gains.i * error))))
        if self.loops % max(gains.reset, 1) == 0:
            self.memory = wrap32(error - self.memory)
        self.loops = (self.loops + 1) & 0xFFFF_FFFF
        if abs(error) >= gains.hysteresis:
            self.held = self.worked_out(error, gains)

    def worked_out(self, error: int, gains: Gains) -> int:
        pd = wrap32(wrap32(16 * gains.p * error) + wrap32(gains.d * self.memory))
        return max(0, min(FULL, (pd >> 12) + self.integral // 131_072))

    def output(self, error: int, gains: Gains) -> int:
        return self.held if abs(error) < gains.hysteresis else self.worked_out(error, gains)


class SoftwareSensors:
    KEPT_MS = 15_000

    def __init__(self):
        self.clear()

    def supply(self, values: Sequence[int | None], now_ms: int, units: Sequence[int] = ()) -> None:
        for n, value in enumerate(values[:SOFTWARE_SENSORS]):
            if value is not None:
                self.kept[n], self.at[n] = value, now_ms
                self.units[n] = units[n] if n < len(units) else 0

    def values(self, now_ms: int) -> tuple[int | None, ...]:
        return tuple(
            None if value is None or now_ms - at >= self.KEPT_MS else value
            for value, at in zip(self.kept, self.at)
        )

    def clear(self) -> None:
        self.units = [0] * SOFTWARE_SENSORS
        self.kept: list[int | None] = [None] * SOFTWARE_SENSORS
        self.at = [0] * SOFTWARE_SENSORS


@dataclass(frozen=True)
class Sensed:
    temperatures: tuple[int | None, ...]
    flow: int
    flow_valid: bool
    software: tuple[int | None, ...]
    units: tuple[int, ...] = (0,) * SOFTWARE_SENSORS


NOTHING_SENSED = Sensed((None,) * 4, 0, False, (None,) * SOFTWARE_SENSORS)


def on_curve(points: Sequence[tuple[int, int]], at: int) -> int:
    if not points:
        return 0
    x0, y0 = points[0]
    if at <= x0:
        return y0
    for x1, y1 in points[1:]:
        x1 = max(x1, x0 + 1)
        if at <= x1:
            step = abs(y1 - y0) * (at - x0) // (x1 - x0)
            return y0 + (step if y1 >= y0 else -step)
        x0, y0 = x1, y1
    return points[-1][1]


def fitted(controller: int, minimum: int, maximum: int) -> int:
    step = abs(controller * (maximum - minimum)) // FULL
    return minimum + (step if maximum >= minimum else -step)


def laid_over(controller: int, over: Override) -> int:
    return max(0, min(FULL, (controller + over.output_offset) * over.scale // 1000))


def flow_of(pulses_per_hour: int | None, settings: Settings) -> tuple[int, bool]:
    if pulses_per_hour is None or settings.pulses <= 0:
        return 0, False
    flow = pulses_per_hour * 10 * (10_000 + settings.flow_correction) // (settings.pulses * 10_000)
    return max(0, min(0xFFFF, flow)), True


class Firmware:
    software: SoftwareSensors
    overrides: list[Override]
    drives: list[Drive]
    sensed: Sensed
    flags: list[int]
    alarms_now: int
    alarms_seen: int
    signal: bool

    def __init__(self):
        self.software = SoftwareSensors()
        self.power_on()

    def power_on(self) -> None:
        self.software.clear()
        self.overrides = [NEUTRAL] * CONTROLLERS
        self.targets = [TargetController() for _ in range(FANS)]
        self.running = [True] * FANS
        self.kept = [Drive() for _ in range(FANS)]
        self.drives = [Drive() for _ in range(FANS)]
        self.sensed = NOTHING_SENSED
        self.flags = [0] * FANS
        self.no_speed_since: list[int | None] = [None] * FANS
        self.limit_since: dict[int, int] = {}
        self.alarms_now = self.alarms_seen = 0
        self.pulse_until = -1
        self.signal = False

    def tick(self, settings: Settings, readings: Readings, now_ms: int) -> list[Drive]:
        software = self.software.values(now_ms)
        offsets = settings.sensor_offsets
        temperatures = tuple(None if t is None else t + o for t, o in zip(readings.temperatures, offsets))
        flow, flow_valid = flow_of(readings.flow_pulses_per_hour, settings)
        units = tuple(unit if value is not None else 0 for value, unit in zip(software, self.software.units))
        self.sensed = Sensed(temperatures, flow, flow_valid, software, units)
        turning = [fan.speed_signal for fan in readings.fans]
        boosted = [fan.speed_signal if fan.boost_over is None else fan.boost_over for fan in readings.fans]
        self.drives = self._drive(settings, boosted)
        self._flag(turning, now_ms)
        self._alarm(settings, now_ms)
        self._signal(settings.signal_output, now_ms)
        return self.drives

    def source(self, number: int) -> int | None:
        if 0 <= number < 4:
            return self.sensed.temperatures[number]
        if number == FLOW_SOURCE:
            return self.sensed.flow if self.sensed.flow_valid else None
        if SOFTWARE_FIRST <= number < SOFTWARE_FIRST + SOFTWARE_SENSORS:
            return self.sensed.software[number - SOFTWARE_FIRST]
        return None

    def _drive(self, settings: Settings, boosted: list[bool]) -> list[Drive]:
        modes = [channel.mode for channel in settings.channels]
        own = [self._own(f, settings) if modes[f] in (PRESET, TARGET, CURVE) else None for f in range(FANS)]
        result = []
        for f in range(FANS):
            leader, found = f, own[f]
            for _ in range(FANS):
                if found is not None or not FOLLOW_FIRST <= modes[leader] <= FOLLOW_LAST:
                    break
                leader = modes[leader] - FOLLOW_FIRST
                found = own[leader]
            kept = found if found is not None else self.kept[f]
            self.kept[f] = Drive(kept.controller, kept.output)
            self.running[f] = kept.controller > 0
            boosting = settings.fans[f].start_boost and kept.output > 0 and not boosted[f]
            result.append(Drive(kept.controller, FULL if boosting else kept.output, boosting))
        return result

    def _own(self, f: int, settings: Settings) -> Drive:
        channel, setup, over = settings.channels[f], settings.fans[f], self.overrides[f]
        if channel.mode == PRESET:
            controller = laid_over(channel.preset + over.input_offset, over)
            return Drive(controller, controller)
        measured = self.source(channel.source)
        if measured is None:
            return Drive(setup.fallback, setup.fallback)
        measured += over.input_offset
        if channel.mode == TARGET:
            gains = Gains(channel.p, channel.i, channel.d, channel.reset, channel.hysteresis)
            error = wrap32(measured - channel.target)
            self.targets[f].run_loop(error, gains)
            controller = self.targets[f].output(error, gains)
        else:
            asked = on_curve(channel.curve, measured)
            starts = self.running[f] or measured >= channel.startup
            controller = asked if asked > 0 and starts else 0
        controller = laid_over(controller, over)
        if controller > 0:
            output = fitted(controller, setup.minimum, setup.maximum)
        else:
            output = setup.minimum if setup.hold_minimum else 0
        return Drive(controller, output)

    def _flag(self, turning: list[bool], now_ms: int) -> None:
        for f, drive in enumerate(self.drives):
            if drive.output > 0 and not turning[f]:
                if self.no_speed_since[f] is None:
                    self.no_speed_since[f] = now_ms
            else:
                self.no_speed_since[f] = None
            since = self.no_speed_since[f]
            no_speed = since is not None and now_ms - since >= NO_SPEED_AFTER_MS
            self.flags[f] = (BOOSTING if drive.boosting else 0) | (NO_SPEED if no_speed else 0)

    def _alarm(self, settings: Settings, now_ms: int) -> None:
        switched = settings.alarm_switches
        conditions = {}
        for n, (value, limit) in enumerate(zip(self.sensed.temperatures, settings.temperature_limits)):
            conditions[8 + n] = value is None or value > limit
        conditions[FLOW_ALARM_BIT] = self.sensed.flow < settings.flow_limit
        now = 0
        for f in range(FANS):
            if switched >> f & 1 and self.flags[f] & NO_SPEED:
                now |= 1 << f
        for bit, holds in conditions.items():
            if not (switched >> bit & 1 and holds):
                self.limit_since.pop(bit, None)
                continue
            since = self.limit_since.setdefault(bit, now_ms)
            if now_ms - since >= LIMIT_ALARM_AFTER_MS:
                now |= 1 << bit
        if now & ~self.alarms_now:
            self.pulse_until = now_ms + SIGNAL_PULSE_MS
        self.alarms_now = now
        self.alarms_seen = (self.alarms_seen | now) & switched

    def _signal(self, mode: int, now_ms: int) -> None:
        raised = self.alarms_now != 0
        self.signal = {0: not raised, 1: now_ms < self.pulse_until, 2: raised, 3: not raised}.get(mode, False)

    def controller_status(self) -> list[ControllerStatus]:
        outputs = [drive.controller for drive in self.drives] + [STRIP_LIT, STRIP_LIT]
        return [
            ControllerStatus(over.input_offset, over.output_offset, over.scale, output)
            for over, output in zip(self.overrides, outputs)
        ]
