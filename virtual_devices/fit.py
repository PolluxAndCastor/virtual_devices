"""Fits the measured OCTO to a recording with reactions of an OCTO, QUADRO or D5 NEXT.

`python3 -m virtual_devices fit <folder>` finds each output's speeds, start and stop, run-up and run-down and current
in the steps, holds and boost tests, and a pump's speed at 0 % in the pump-stop test. The jumps test is only predicted, so
its error says how well the numbers serve.
Every write of the recording also shows whether the OCTO's control rules hold for this device.
"""

import json
import math
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from statistics import mean, median

from devices.octo.device import TICK_MS
from devices.octo.firmware import CURVE, FOLLOW_FIRST, FULL, NEUTRAL, PRESET, TARGET, Firmware, Override, fitted
from devices.octo.plant import BOOST_AFTER_READING_MS, FanReading, Readings
from devices.octo.readout import Readout
from devices.octo.reports import parse_overrides
from devices.virtual_d5 import D5, Pump
from devices.virtual_fan import OTHERS, STARTS, Fan
from . import reactions, recorded
from .families import family
from .outputs import LAYOUTS, OVERRIDES, SENSORS, Modelled, attached, follows, loaded, stored, word

FILE = "fit.json"
KEYS = {"fit", "model", "reading_share", "sensor_kept_ms", "outputs", "fitted_error", "jumps_error", "rules", "assumed"}
FITTED, PREDICTED, STOPPED = ("steps", "holds", "boost"), "jumps", "pump-stop"
RULES = ("preset", "curve", "target mode", "follow", "fallback", "sensor expiry", "minimum and maximum", "start boost",
         "overrides")
HOLDS, FAILS, OPEN, UNTESTED = "holds", "does not hold", "open", "not tested"
SHARES = 1, 2, 4, 8, 16, 24, 32, 48, 64
GAP_MS, LONG_MS, WARM_MS = 5_000, 16_000, 90_000
NEAR, NEAR_TARGET, SLACK_MS, OLD_MS = 5, 100, 100, 500
OWN_SUPPLY = 20
SETTLES_AFTER_MS, STEADY_AFTER_MS = 5_000, 8_000


class Recording:
    """The steps of a recording: when each report came, what it says and what the OCTO's rules expect of it."""

    def __init__(self, folder):
        self.device = recorded.described(folder)
        if self.device["model"] not in LAYOUTS:
            raise ValueError(f"the model has outputs of an OCTO, QUADRO or D5 NEXT, not of {self.device['name']}")
        if not (folder / "reactions.jsonl").is_file():
            raise ValueError("there is no reactions.jsonl, so nothing shows how the device reacts")
        self.layout, self.steps = LAYOUTS[self.device["model"]], reactions.read(folder)[1]
        self.own = recorded.features(folder)[self.device["settings"]]
        self.reports = [[(step.at + ms, self.layout.reading(data)) for ms, data in step.status] for step in self.steps]
        self.settings, now = [], self.layout.settings(self.own)
        for step in self.steps:
            if step.kind == "feature" and step.data[0] == self.own[0] and step.stored():
                now = self.layout.settings(step.stored())
            self.settings.append(now)
        self.count = len(self.layout.outputs)
        self.expect()

    def expect(self):
        """Run the OCTO's rules on the recorded writes and sensors. Keeps the demand of every output for every report."""
        firmware, self.expected, self.overrides = Firmware(), [], []
        turning = (FanReading(0, 0, 0, 0, 0, True, 0, True),) * 8
        before, last, entered = self.layout.settings(self.own), None, [None] * self.count
        for step, settings, reports in zip(self.steps, self.settings, self.reports):
            found, over = [], firmware.overrides
            if step.kind == "bulk" and step.data[0] == OVERRIDES and step.answer == "ok":
                over = [Override(*words) for words in parse_overrides(step.data)]
            for ms, reading in reports:
                aims = [n for n in range(self.count) if TARGET in (settings.channels[n].mode, before.channels[n].mode)]
                now = max(last[0], ms - GAP_MS) if last and aims else ms - TICK_MS
                while now + TICK_MS <= ms:
                    now += TICK_MS
                    old = now < step.at and last
                    sensed = last[1] if old else reading
                    firmware.overrides = firmware.overrides if old else over
                    firmware.software.kept = list(sensed.software)
                    firmware.software.at = [now] * 16
                    drives = firmware.tick(before if old else settings, Readings(sensed.temperatures, sensed.flow, 0, turning), now)
                for n in aims:
                    channel, shown = settings.channels[n], reading.controllers or reading.powers
                    if channel.mode != TARGET:
                        entered[n] = None
                        continue
                    entered[n] = step.at if entered[n] is None else entered[n]
                    if ms - entered[n] >= OLD_MS and channel.i and 0 < shown[n] < FULL:
                        # Nobody saw the integral before. It goes on from the first value the device shows in this mode.
                        firmware.targets[n].integral += (shown[n] - drives[n].controller) * 131_072
                        drives[n] = replace(drives[n], controller=shown[n])
                        entered[n] = math.inf
                found.append(drives)
                last, before = (ms, reading), settings
            firmware.overrides = over
            self.expected.append(found)
            self.overrides.append(over)

    def boosting(self, step, report, n):
        """Whether output `n` runs at full power only because of its start boost."""
        return (self.settings[step].fans[n].start_boost and self.reports[step][report][1].powers[n] == FULL
                and 0 < self.expected[step][report][n].output < FULL)

    def stretches(self, n):
        """The time cut where the power of output `n` changes. A start boost counts with the power it starts for."""
        found, last = [], None
        for i, (step, reports) in enumerate(zip(self.steps, self.reports)):
            boost, written = self.settings[i].fans[n].start_boost, step.at
            for k, (ms, reading) in enumerate(reports):
                power = self.expected[i][k][n].output if self.boosting(i, k, n) else reading.powers[n]
                new = last is None or ms - last > GAP_MS
                if new or (power, boost) != (found[-1].power, found[-1].boost):
                    at = written if written is not None and (new or written > last) else ms if new else (last + ms) // 2
                    found.append(Stretch(at, power, boost, new))
                found[-1].reports.append(Shown(ms, step.test, reading.rpm[n], reading.halves[n]))
                last, written = ms, None
        return found


@dataclass(frozen=True)
class Shown:
    ms: int
    test: str
    rpm: int
    halves: int


@dataclass
class Stretch:
    """One output at one power. `new` says that the reports before it are missing."""

    at: int
    power: int
    boost: bool
    new: bool
    reports: list = field(default_factory=list)

    @property
    def test(self):
        return self.reports[0].test


def settled(stretch, share):
    """The speed that the readings of a stretch run to, its weight, and the squares left over.

    The device only goes a share of the way each second, so after a step of 15 seconds a reading is not there yet."""
    late = [shown for shown in stretch.reports if shown.ms - stretch.at > SETTLES_AFTER_MS]
    late = [shown for shown in late if abs(shown.rpm - late[-1].rpm) < Readout.JUMP_RPM]
    if len(late) < 4:
        return None
    way = [(1 - 1 / share) ** ((shown.ms - late[0].ms) / 1000) for shown in late]
    middle, average = mean(way), mean(shown.rpm for shown in late)
    spread = sum((x - middle) ** 2 for x in way)
    slope = sum((x - middle) * (shown.rpm - average) for x, shown in zip(way, late)) / spread if spread > 1e-9 else 0
    speed = average - slope * middle
    left = sum((shown.rpm - speed - slope * x) ** 2 for x, shown in zip(way, late))
    return speed, spread / (spread / len(way) + middle ** 2) if spread > 1e-9 else len(way), left


def lag(outputs):
    """The share of the way to the measured speed that a reading goes each second, the one that leaves least over."""
    usable = [stretch for stretches in outputs for stretch in stretches if stretch.test in FITTED and stretch.reports[-1].rpm]
    if not any(settled(stretch, Readout.SHARE) for stretch in usable):
        return None
    return min(SHARES, key=lambda share: sum(found[2] for stretch in usable if (found := settled(stretch, share))))


def measured(stretches, share):
    """The fan or pump on an output before its run-up is searched, and what the tests did not show of it."""
    speeds, halves, stopped, started, turning, stood = {}, {}, {0}, set(), None, False
    for stretch in stretches:
        power, turns = stretch.power, stretch.reports[-1].rpm > 0
        if stretch.test not in FITTED:
            turning = None if stretch.test == PREDICTED else turns
            if stretch.test == STOPPED and not power and (found := settled(stretch, share) if turns else (0, 1)):
                speeds.setdefault(0, []).append(found[:2])
            continue
        long = stretch.reports[-1].ms - stretch.at > SETTLES_AFTER_MS
        if long and not stretch.boost:
            stood |= not turns
            if turning and not turns:
                stopped.add(power)
            if turning is False and turns:
                started.add(power)
        turning = turns if long or not stretch.new else None
        if turns and not stretch.boost and (found := settled(stretch, share)):
            speeds.setdefault(power, []).append(found[:2])
        for shown in stretch.reports:
            if shown.ms - stretch.at > STEADY_AFTER_MS and bool(shown.rpm) == turns:
                halves.setdefault((power, turns), []).append(shown.halves)
    stops = max(stopped)
    unpowered = speeds.pop(0, None)
    powers = tuple(power for power in sorted(speeds) if power > stops)
    if not powers:
        return None, []
    rpm = tuple(round(sum(v * w for v, w in speeds[power]) / sum(w for _, w in speeds[power]), 1) for power in powers)
    current = tuple(float(median(halves.get((power, True), [0]))) for power in powers)
    if stood:
        still = [half for (power, turns), found in halves.items() if power and not turns for half in found]
        starts = max(min(started, default=STARTS), stops + 1)
        unseen = [] if started else [f"the power it starts at was not seen, {starts / 100:g} % is taken"]
        return Fan(powers, rpm, current, float(median(still or [0])), OTHERS, starts, stops), unseen
    own = max(current) < OWN_SUPPLY
    full = round(unpowered[0][0]) if unpowered else round(rpm[-1]) if own else 0
    unseen = [] if unpowered else [f"its speed at 0 % was not seen, {full} rpm is taken"]
    return Pump(powers, rpm, full, D5.settles_s, D5.rpm_per_s, () if own else current), unseen


def spans(stretches, wanted):
    """What to simulate: [(speed at the start, [(ticks, power, boost, what was shown or None)])]. Long stretches are cut
    off, as nothing moves at their end."""
    found, before = [], None
    for stretch in stretches:
        if stretch.test not in wanted:
            before = None
            continue
        if stretch.new or before is None or before.reports[-1].ms - before.at > LONG_MS:
            known = before and not stretch.new
            now, start = (before.reports[-1].ms, before.reports[-1].rpm) if known else (stretch.at, stretch.reports[0].rpm)
            found.append((start, []))
        if stretch.at > now:
            ticks = (stretch.at - now) // TICK_MS
            now += ticks * TICK_MS
            found[-1][1].append((ticks, before.power, before.boost, None))
        for shown in stretch.reports:
            if shown.ms - stretch.at <= LONG_MS:
                ticks = (shown.ms - now) // TICK_MS
                now += ticks * TICK_MS
                found[-1][1].append((ticks, stretch.power, stretch.boost, shown))
        before = stretch
    return found


def errors(part, share, span, due_ms):
    """How far the speeds a fan or pump would show are from those of a span. Its first reading is due in `due_ms`."""
    start, pieces = span
    machine, found = attached(part, share), []
    step, over = machine.step, machine.boost_over
    machine.begin(start, due_ms)
    for ticks, power, boost, shown in pieces:
        for _ in range(ticks):
            step(TICK_MS, FULL if boost and power and not over() else power, 0.0)
        if shown:
            found.append(abs(machine.reading - shown.rpm))
    return found


def off(part, share, spans, due):
    return mean(error for span, due_ms in zip(spans, due) for error in errors(part, share, span, due_ms))


def due(part, share, spans):
    """When the device measured the speed next at the start of each span: the quarter second that fits best."""
    return [min(range(250, 1001, 250), key=lambda ms: sum(errors(part, share, span, ms))) for span in spans]


MOTIONS = {Fan: ("up_s", "down_s", "rpm_per_s"), Pump: ("settles_s", "rpm_per_s")}


def moving(part):
    """The numbers of its run-up and run-down."""
    return [getattr(part.motion if isinstance(part, Fan) else part, name) for name in MOTIONS[type(part)]]


def moved(part, numbers):
    """The same fan or pump with other numbers there."""
    numbers = dict(zip(MOTIONS[type(part)], numbers))
    return replace(part, motion=replace(part.motion, **numbers)) if isinstance(part, Fan) else replace(part, **numbers)


def searched(part, share, spans, readings):
    """Turn the numbers for run-up and run-down in ever smaller steps while the error falls. They start from the fans and
    the pump of the measured OCTO, and doubling one has to be worth 7 %, as few reports show a speed on its way."""
    start = moving(part)

    def cost(numbers):
        return off(moved(part, numbers), share, spans, readings) * (1 + sum(abs(math.log(a / b)) for a, b in zip(numbers, start)) / 10)

    numbers, factor = start, 1.5
    best = cost(numbers)
    while factor > 1.04:
        better = False
        for n in range(len(numbers)):
            for by in factor, 1 / factor:
                tried = [*numbers[:n], round(numbers[n] * by, 3), *numbers[n + 1:]]
                if (found := cost(tried)) < best:
                    numbers, best, better = tried, found, True
                    break
        factor = factor if better else factor ** 0.5
    return moved(part, numbers)


def output(stretches, share):
    """One output's numbers, the mean error over the tests they come from, and what these tests did not show."""
    part, unseen = measured(stretches, share)
    if part is None:
        return None, None, unseen
    pieces = spans(stretches, FITTED)
    for _ in range(2):
        readings = due(part, share, pieces)
        part = searched(part, share, pieces, readings)
    error, numbers = off(part, share, pieces, readings), moving(part)
    for n, name in enumerate(MOTIONS[type(part)]):
        others = [moved(part, [*numbers[:n], numbers[n] * by, *numbers[n + 1:]]) for by in (0.5, 2)]
        if min(off(other, share, pieces, readings) for other in others) < error * 1.03:
            unseen.append(f"the tests hardly show its {name}, {numbers[n]:g} is taken")
    return part, round(error, 1), unseen


def predicted(recording, parts, share):
    """The jumps test as the model runs it from the settings and packets alone: for each output the mean and the largest
    error, and the same for a speed that simply stays what it was before each write."""
    steps = recording.steps
    first = next((i for i, step in enumerate(steps) if step.test == PREDICTED and recording.reports[i]), None)
    if first is None:
        return None
    start = max(1, next(i for i, step in enumerate(steps) if step.at >= steps[first].at - WARM_MS))
    start = next((i for i in range(start, first + 1) if recording.reports[i - 1]), None)
    if start is None:
        return None
    ms, data = steps[start - 1].status[-1]
    settings = next((s.stored() for s in reversed(steps[:start]) if s.kind == "feature" and s.data[0] == recording.own[0]
                     and s.stored()), recording.own)
    model = Modelled(recording.layout, parts, share, settings, data, steps[start - 1].at + ms)
    for step in steps[:start]:
        if step.kind == "bulk" and step.data[0] == OVERRIDES and step.answer == "ok":
            model.write(step.kind, step.data)
    errors, naive = [[] for _ in parts], [[] for _ in parts]
    before = recording.reports[start - 1][-1][1]
    for step, reports in zip(steps[start:], recording.reports[start:]):
        if step.at > steps[first].at and step.test != PREDICTED:
            break
        model.advance(step.at)
        if step.stored() and (step.kind == "bulk" or step.data[0] == recording.own[0]):
            model.write(step.kind, step.stored())
        stays = before
        for ms, reading in reports:
            model.advance(ms)
            for n, part in enumerate(model.parts):
                if part and step.test == PREDICTED:
                    errors[n].append(abs(part.reading - reading.rpm[n]))
                    naive[n].append(abs(stays.rpm[n] - reading.rpm[n]))
            model.sense(reading)
            before = reading
    return [found and {"mean": round(mean(found), 1), "largest": max(found), "repeating_mean": round(mean(other), 1),
                       "repeating_largest": max(other)} or None for found, other in zip(errors, naive)]


class Verdicts:
    """What the recording says about each control rule."""

    def __init__(self):
        self.seen = {rule: [] for rule in RULES}
        self.notes = {}

    def of(self, rule, where, wanted, got, near, unit="%"):
        """Compares in 0.01 %, or in ms."""
        scale = 100 if unit == "%" else 1000
        self.seen[rule].append((abs(wanted - got) <= near, where, wanted / scale, got / scale, unit))

    def verdict(self, rule):
        seen = self.seen[rule]
        return FAILS if any(not fine for fine, *_ in seen) else HOLDS if seen else OPEN if rule in self.notes else UNTESTED


def judged(recording):
    """Compare the last report of every write with what the rules expect, and the times of sensor expiry and start boost."""
    verdicts = Verdicts()
    for i, (step, reports) in enumerate(zip(recording.steps, recording.reports)):
        if not reports or reports[-1][0] - step.at < SLACK_MS:
            continue
        reading, settings = reports[-1][1], recording.settings[i]
        for n in range(recording.count):
            where, drive = f"{step.test} {step.step}, output {n + 1}", recording.expected[i][-1][n]
            channel, setup = settings.channels[n], settings.fans[n]
            sensed = channel.mode in (TARGET, CURVE) and source(reading, channel.source) is not None
            rule = {PRESET: "preset", TARGET: "target mode", CURVE: "curve"}.get(channel.mode)
            if channel.mode in (TARGET, CURVE) and not sensed:
                rule = "fallback"
            rule = "overrides" if recording.overrides[i][n] != NEUTRAL else rule or (follows(channel.mode) and "follow")
            near, boosting = NEAR_TARGET if TARGET in modes(settings, n) else NEAR, recording.boosting(i, len(reports) - 1, n)
            limited = sensed and (setup.hold_minimum or (setup.minimum, setup.maximum) != (0, FULL))
            if reading.controllers:
                controller = reading.controllers[n]
                if rule:
                    verdicts.of(rule, where, drive.controller, controller, near)
                wanted = fitted(controller, setup.minimum, setup.maximum) if controller else setup.minimum * setup.hold_minimum
                if limited and not boosting:
                    verdicts.of("minimum and maximum", where, wanted, reading.powers[n], NEAR)
            elif rule and not boosting:
                verdicts.of(rule, where, drive.output, reading.powers[n], near)
                if limited:
                    verdicts.of("minimum and maximum", where, drive.output, reading.powers[n], near)
    expiry(recording, verdicts)
    boosts(recording, verdicts)
    return verdicts


def source(reading, number):
    values = [*reading.temperatures, reading.flow, *reading.software]
    return values[number] if number < len(values) else None


def modes(settings, n):
    """The mode of an output and of those it follows."""
    found = [settings.channels[n].mode]
    while follows(found[-1]) and len(found) < 9:
        found.append(settings.channels[found[-1] - FOLLOW_FIRST].mode)
    return found


def expiry(recording, verdicts):
    """How long the device keeps a software sensor nobody sends any more."""
    feed = family(recording.device["model"]).feeds.get(SENSORS)
    recording.kept_ms = known = feed.kept_ms if feed else 15_000
    fed, sent, last = {}, None, None
    for step, reports in zip(recording.steps, recording.reports):
        if step.data[0] == SENSORS and step.kind != "feature" and step.answer == "ok":
            fed.update({n: (step.at, step.data == sent) for n in range(len(recording.layout.software))
                        if word(step.data, 1 + 2 * n) is not None})
            sent = step.data
        for ms, reading in reports:
            for n in [n for n in fed if last and last[1].software[n] is not None and reading.software[n] is None]:
                at, again = fed.pop(n)
                where, middle = f"{step.test} {step.step}, software sensor {n + 1}", (last[0] + ms) / 2 - at
                if again or ms - at < known - SLACK_MS:
                    recording.kept_ms = known if abs(known - middle) <= (ms - last[0]) / 2 + SLACK_MS else round(middle)
                    verdicts.of("sensor expiry", where, known, middle, (ms - last[0]) / 2 + SLACK_MS, "s")
                else:
                    verdicts.notes["sensor expiry"] = (f"a software sensor was gone {(ms - at) / 1000:.1f} s after its last packet "
                                                       "in the file; the file may leave out packets that repeat it")
            last = ms, reading


def boosts(recording, verdicts):
    """A start boost begins with the output and ends two seconds after the first speed shows."""
    for n in range(recording.count):
        since, shown, last = None, None, None
        for i, (step, reports) in enumerate(zip(recording.steps, recording.reports)):
            for k, (ms, reading) in enumerate(reports):
                where, boosting = f"{step.test} {step.step}, output {n + 1}", recording.boosting(i, k, n)
                stood = last and last[1].rpm[n] == 0 and last[1].powers[n] == 0
                wanted = recording.settings[i].fans[n].start_boost and 0 < recording.expected[i][k][n].output < FULL
                if wanted and stood and not reading.rpm[n]:
                    verdicts.of("start boost", where, FULL, reading.powers[n], 0)
                if boosting and since is None:
                    since, shown = ms, None
                if since and shown is None and reading.rpm[n]:
                    shown = last[0], ms
                if since and not boosting:
                    if wanted and shown and ms - last[0] < GAP_MS:
                        low, high = last[0] - shown[1], ms - shown[0]
                        verdicts.of("start boost", where, BOOST_AFTER_READING_MS, (low + high) / 2, (high - low) / 2 + SLACK_MS, "s")
                    since = None
                last = ms, reading


def fit(folder):
    """The numbers for `fit.json`, and the verdicts."""
    recording = Recording(folder)
    verdicts = judged(recording)
    outputs = [recording.stretches(n) for n in range(recording.count)]
    share = lag(outputs)
    turning = [n for n, stretches in enumerate(outputs) if any(shown.rpm for stretch in stretches for shown in stretch.reports)]
    parts, errors, unseen = [None] * recording.count, [None] * recording.count, []
    if share and turning:
        with ProcessPoolExecutor(len(turning)) as pool:
            for n, found in zip(turning, pool.map(output, [outputs[n] for n in turning], [share] * len(turning))):
                parts[n], errors[n], notes = found
                unseen += [f"output {n + 1}: {note}" for note in notes]
    share = share or Readout.SHARE
    return {
        "fit": 1, "model": recording.device["model"], "reading_share": share, "sensor_kept_ms": recording.kept_ms,
        "outputs": [stored(part) for part in parts], "fitted_error": errors, "jumps_error": predicted(recording, parts, share),
        "rules": {rule: verdicts.verdict(rule) for rule in RULES}, "assumed": unseen,
    }, verdicts


def load(folder):
    """The numbers `fit --write` left in a folder, or None. Raises ValueError if they are not whole."""
    path = folder / FILE
    if not path.is_file():
        return None
    found = json.loads(path.read_text())
    if (found.keys() != KEYS or found["fit"] != 1 or found["model"] != recorded.described(folder)["model"]
            or not (folder / "reactions.jsonl").is_file() or found["rules"].keys() != set(RULES)
            or not set(found["rules"].values()) <= {HOLDS, FAILS, OPEN, UNTESTED} or found["reading_share"] not in SHARES
            or found["sensor_kept_ms"] <= 0 or len(found["outputs"]) != len(LAYOUTS[found["model"]].outputs)):
        raise ValueError(f"{FILE} is not whole or not for this device")
    try:
        return found | {"parts": [loaded(entry) for entry in found["outputs"]]}
    except (KeyError, TypeError) as error:
        raise ValueError(f"{FILE}: the numbers of an output are not whole, {error}") from None


def text(found, verdicts):
    """The report `fit` prints."""
    lines = []
    for n, (entry, error) in enumerate(zip(found["outputs"], found["fitted_error"]), 1):
        if entry is None:
            lines.append(f"output {n}  no speed in the steps, holds and boost tests")
            continue
        table = list(zip(entry["powers"], entry["rpm"], entry["half_ma"] or [None] * len(entry["powers"])))
        low, high = table[0], table[-1]
        about = [f"{low[1]:.0f} rpm at {low[0] / 100:g} % to {high[1]:.0f} rpm at {high[0] / 100:g} %"]
        if entry["kind"] == "fan":
            motion = entry["motion"]
            about += [f"starts at {entry['starts'] / 100:g} %", f"stops at {entry['stops'] / 100:g} %",
                      f"run-up {motion['up_s']:.2g} s and at most {motion['rpm_per_s']:.0f} rpm/s", f"run-down {motion['down_s']:.2g} s"]
        else:
            about += [f"{entry['unpowered']} rpm at 0 %", f"settles in {entry['settles_s']:.2g} s and at most {entry['rpm_per_s']:.0f} rpm/s"]
        about.append(f"{high[2] / 2:g} mA at {high[0] / 100:g} %" if high[2] else "no current")
        lines.append(f"output {n}  {entry['kind']}: {', '.join(about)}; mean error {error} rpm")
    lines += found["assumed"]
    lines.append(f"readings go 1/{found['reading_share']} of the way each second")
    lines.append("jumps, not used above, predicted from the settings and packets (in brackets: the last speed repeated)")
    lines.append("  a speed may be read up to a second earlier or later than on the device, which counts as an error too")
    for n, entry in enumerate(found["jumps_error"] or (), 1):
        if entry:
            lines.append(f"  output {n}  mean {entry['mean']} rpm ({entry['repeating_mean']}), "
                         f"largest {entry['largest']} rpm ({entry['repeating_largest']})")
    if not any(found["jumps_error"] or ()):
        lines.append("  there is no jumps test to compare")
    lines.append("rules of the measured OCTO")
    for rule in RULES:
        seen = verdicts.seen[rule]
        differ = [row for row in seen if not row[0]]
        count = f", {len(differ)} of {len(seen)} compared differ" if differ else f", {len(seen)} compared" if seen else ""
        lines.append(f"  {rule}: {verdicts.verdict(rule)}{count}")
        if rule in verdicts.notes and not seen:
            lines.append(f"    {verdicts.notes[rule]}")
        for _, where, wanted, got, unit in differ[:3]:
            lines.append(f"    {where}: expected {wanted:.4g} {unit}, the device showed {got:.4g} {unit}")
    return "\n".join(lines)


def dump(found):
    """`fit.json` with one output or key a line."""
    lines = []
    for key, value in found.items():
        if key in ("outputs", "jumps_error"):
            value = value and "[\n" + ",\n".join(f"  {json.dumps(entry)}" for entry in value) + "\n ]"
            lines.append(f" {json.dumps(key)}: {value or 'null'}")
        else:
            lines.append(f" {json.dumps(key)}: {json.dumps(value)}")
    return "{\n" + ",\n".join(lines) + "\n}\n"
