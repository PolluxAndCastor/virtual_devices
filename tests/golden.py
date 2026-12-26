"""The recordings of the owner's OCTO 1021 in `fixtures/golden/` as recorded folders with reactions.

What was recorded there is in the status reports: speeds, currents and flags of outputs 1 to 7 on 22 December 2026,
and on 12 December 2026 the rules on output 8 without a fan, then a spare fan on it. All else in the reports comes
from the virtual OCTO, such as outputs 1 to 7 while the rules were tested on output 8."""

import json
from pathlib import Path

from bench.replay import SETTINGS, attached_settings
from bench import octo_bench as bench
from devices.octo.device import STATUS_PERIOD_MS, Device
from devices.octo.reports import FAN_BASES, STATUS_CURRENT_HALVES, STATUS_UPTIME, parse_status, put16, put32
from tests.recording import Recording
from virtual_devices.clock import ManualClock
from virtual_devices.reactions import Step

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures/golden"
TESTS = {"rising": "steps", "falling": "steps", "settled": "holds", "boost": "boost", "steps": "jumps"}
APART_MS = 60_000
ECHO, SENSOR, UNIT = 0xE5 + 8 * 7, 0x45 + 2 * 15, 0x65 + 15


def golden(name):
    return json.loads((GOLDEN / f"{name}-1021.json").read_text())


class Golden:
    """Writes are sent to a virtual OCTO that serves as the frame. Its reports then carry the recorded values."""

    def __init__(self):
        self.clock = ManualClock()
        self.device = Device(self.clock)
        self.recording = Recording(self.device, self.clock, "octo")
        self.clock.advance(10 * STATUS_PERIOD_MS)
        self.recording.heard = []
        self.recording.listen(4 * STATUS_PERIOD_MS)
        self.at = 0

    def rules(self):
        """Output 8 without a fan: every kind of write with the two reports after it."""
        for step in golden("controls")["steps"]:
            data = bytearray(SETTINGS)
            for offset, value in step.get("settings", ()):
                data[offset] = value
            data = bytes.fromhex(step["bulk"]) if "bulk" in step else bytes(data)
            self._rule("override" if data[0] == 12 else "control", data, 760 if "bulk" in step else 385, step["status"])
        self.clock.advance(20 * STATUS_PERIOD_MS)
        timing = golden("timing")
        data = bytearray(SETTINGS)
        for offset, value in timing["settings"]:
            data[offset] = value
        self._rule("control", bytes(data), 500, [])
        for step in timing["steps"]:
            self._rule("control", bytes.fromhex(step["bulk"]), step["before_ms"],
                       [[s, None, None, None, None, c, p, None, None, None] for s, c, p in step["status"]])
        self.recording.write("restore", SETTINGS, 20 * STATUS_PERIOD_MS)
        self.at = self.clock.now_ms() - self.recording.began
        return self

    def _rule(self, test, data, before_ms, status):
        """Its first report comes `before_ms` after the write."""
        now = self.clock.now_ms() % STATUS_PERIOD_MS
        self.clock.advance((2 * STATUS_PERIOD_MS - before_ms - now) % STATUS_PERIOD_MS)
        self.recording.write(test, data, before_ms + STATUS_PERIOD_MS, "bulk" if data[0] in (4, 12) else "feature")
        step = self.recording.steps[-1]
        for n, values in enumerate(status):
            ms, report = step.status[n]
            report = bytearray(report)
            places = SENSOR, UNIT, ECHO, ECHO + 2, ECHO + 4, ECHO + 6, *(FAN_BASES[7] + at for at in (0, 12, 8, 4))
            for place, value in zip(places, values):
                if value is None:
                    continue
                if place in (UNIT, FAN_BASES[7] + 12):
                    report[place] = value
                else:
                    put16(report, place, value)
            step.status[n] = ms, bytes(report)

    def attached(self):
        """The six fans and the pump. The first step of a run only sets where it starts."""
        for name in ("rising", "falling", "settled", "boost", "steps"):
            self.at += APART_MS
            for index, step in enumerate(golden("attached")["runs"][name]):
                rows = [[power if not row[14 + n] & 4 else 10_000, row[7 + n] // 2, row[n], row[14 + n], row[7 + n], power]
                        for row in step["samples"] if row
                        for n, power in enumerate([step["preset"][0]] * 6 + [step["preset"][1]])]
                rows = iter([rows[at:at + 7] for at in range(0, len(rows), 7)])
                rows = [next(rows) if row else None for row in step["samples"]]
                self._attached(TESTS[name] if index else "drives", attached_settings(step["preset"], step["boost"]), step["first_ms"], rows)
        return self

    def spare(self):
        """The spare fan on output 8: two runs, and a third one to predict."""
        for run, steps in enumerate(golden("fan")["runs"]):
            self.at += APART_MS
            for index, step in enumerate(steps):
                edits = bench.preset(step["preset"])
                if step["boost"]:
                    flag = bench.FAN_SETUP + 9 * bench.TEST_FAN
                    edits[flag] = bytes([SETTINGS[flag] | 2])
                rows = [[None] * 7 + [[power, current, rpm, flags, 2 * current, step["preset"]]]
                        for power, flags, rpm, current, _ in step["samples"]]
                self._attached(("steps", "holds", "jumps")[run] if index else "drives", bench.edits_settings(SETTINGS, edits),
                               step["first_ms"], rows)
        return self

    def _attached(self, test, settings, first_ms, rows):
        frame, status = self.recording.stream[-1][1], []
        at = self.at + STATUS_PERIOD_MS - first_ms
        for index, row in enumerate(rows):
            ms = first_ms + index * STATUS_PERIOD_MS
            if row is None:
                continue
            report = bytearray(frame)
            put32(report, STATUS_UPTIME, int.from_bytes(frame[STATUS_UPTIME:STATUS_UPTIME + 4], "big") + (at + ms) // 100)
            for n, values in enumerate(row):
                if values is None:
                    continue
                power, current, rpm, flags, halves, controller = values
                volts = parse_status(frame).supply if power else 0
                torque = int(volts * current // 1000 / (rpm * 0.10472) * 100) if rpm > 1 else 0
                for k, value in enumerate((power, volts, current, volts * current // 1000, rpm, torque)):
                    put16(report, FAN_BASES[n] + 2 * k, value)
                report[FAN_BASES[n] + 12] = flags
                put16(report, STATUS_CURRENT_HALVES + 2 * n, halves)
                put16(report, 0xE5 + 8 * n + 6, controller)
            status.append((ms, bytes(report)))
        number = 1 + sum(step.test == test for step in self.recording.steps)
        self.recording.steps.append(Step(test, number, at, "feature", settings, "ok", 9, settings, status))
        self.at = at + first_ms + (len(rows) - 1) * STATUS_PERIOD_MS

    def save(self, root, unit=2):
        folder = self.recording.save(root, unit, made_with="fixtures/golden")
        self.device.close()
        return folder
