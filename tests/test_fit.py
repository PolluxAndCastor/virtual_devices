"""Fits the measured OCTO to the recordings in `fixtures/golden/`, and to devices whose numbers are known."""

import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from bench.replay import SETTINGS, attached_settings
from devices.octo.device import STATUS_PERIOD_MS, TICK_MS, Options
from devices.octo.readout import Readout
from devices.octo.reports import NO_VALUE, parse_status, put16, sealed
from devices.virtual_d5 import D5, Pump
from devices.virtual_fan import FANS, RPM
from tests.golden import Golden
from tests.recording import Recording, edited
from virtual_devices import fit, recorded
from virtual_devices.__main__ import main
from virtual_devices.check import check, report
from virtual_devices.clock import ManualClock
from virtual_devices.families import FEATURE
from virtual_devices.lab import lab
from virtual_devices.models import ReportDevice, profile
from virtual_devices.outputs import LAYOUTS, Modelled
from virtual_devices.playback import RecordedDevice

LEVELS = 0, 500, 600, 800, 1000, 1200, 2000, 3000, 4000, 6000, 8000, 10_000
PUMPS = 10_000, 9000, 8000, 7000, 6000, 5000, 4500, 4000, 3500, 3000, 2500, 2000
JUMPS = (10_000, 2000), (0, 10_000), (5000, 2000), (3000, 10_000), (6000, 2000), (0, 10_000)


class Folder(unittest.TestCase):
    """A test class with one recording and its fit."""

    @classmethod
    def setUpClass(cls):
        root = tempfile.TemporaryDirectory()
        cls.addClassCleanup(root.cleanup)
        cls.folder = cls.record(Path(root.name))
        cls.found, cls.verdicts = fit.fit(cls.folder)
        cls.parts = [fit.loaded(entry) for entry in cls.found["outputs"]]
        cls.text = fit.text(cls.found, cls.verdicts)

    def assertSpeeds(self, part, known, most, mean):
        """The settled speeds at the powers both have."""
        apart = [abs(rpm - known.rpm[known.powers.index(power)]) for power, rpm in zip(part.powers, part.rpm) if power in known.powers]
        self.assertGreater(len(apart), 5)
        self.assertLessEqual(max(apart), most)
        self.assertLessEqual(sum(apart) / len(apart), mean)


class GoldenTest(Folder):
    """The owner's OCTO 1021: six fans, a pump with its own supply, and the rules on output 8."""

    @classmethod
    def record(cls, root):
        return Golden().rules().attached().save(root)

    def test_the_numbers_are_those_of_the_hand_made_model(self):
        self.assertEqual(self.found["reading_share"], Readout.SHARE)
        for part, known in zip(self.parts, FANS):
            self.assertEqual((part.starts, part.stops), (known.starts, known.stops))
            self.assertSpeeds(part, known, 23, 4)
            self.assertAlmostEqual(part.half_ma[-1], known.half_ma[-1], delta=1)
        self.assertIsInstance(self.parts[6], Pump)
        self.assertSpeeds(self.parts[6], D5, 25, 4)
        self.assertIsNone(self.parts[7])
        self.assertIn("output 7: its speed at 0 % was not seen", self.text)
        self.assertIn("output 7: the tests hardly show its rpm_per_s", self.text)
        self.assertIn("up to a second earlier or later", self.text)

    def test_the_jumps_are_predicted_about_as_well_as_by_hand(self):
        recording = fit.Recording(self.folder)
        by_hand = fit.predicted(recording, [*FANS, D5, None], Readout.SHARE)
        for found, known in zip(self.found["jumps_error"][:7], by_hand):
            self.assertLess(found["mean"], known["mean"] * 1.6)
            self.assertLess(found["mean"], found["repeating_mean"] / 10)
        self.assertIsNone(self.found["jumps_error"][7])

    def test_the_jumps_are_kept_out_of_the_fit(self):
        lines = (self.folder / "reactions.jsonl").read_text().splitlines(True)
        with tempfile.TemporaryDirectory() as root:
            copy = shutil.copytree(self.folder, Path(root) / self.folder.name)
            (copy / "reactions.jsonl").write_text("".join(line for line in lines if '"jumps"' not in line))
            found, verdicts = fit.fit(copy)
        self.assertEqual(found["outputs"], self.found["outputs"])
        self.assertIsNone(found["jumps_error"])
        self.assertIn("there is no jumps test", fit.text(found, verdicts))

    def test_the_command_prints_the_report_and_writes_only_when_asked(self):
        with tempfile.TemporaryDirectory() as root:
            folder = shutil.copytree(Path(__file__).parent / "vectors/reactions/octo-1099", Path(root) / "octo-1099")
            for words, there in ((["fit"], False), (["fit", "--write"], True)):
                with redirect_stdout(StringIO()) as out:
                    self.assertEqual(main([*words, str(folder)]), 0)
                self.assertRegex(out.getvalue(), "curve: holds")
                self.assertEqual((folder / fit.FILE).is_file(), there)
            (folder / "reactions.jsonl").unlink()
            with redirect_stderr(StringIO()) as err:
                self.assertEqual(main(["fit", str(folder)]), 2)
                self.assertEqual(main(["fit", str(recorded.FIXTURES / "vision-1018")]), 2)
        self.assertIn("no reactions.jsonl", err.getvalue())

    def test_the_rules_hold(self):
        self.assertEqual({rule for rule, verdict in self.found["rules"].items() if verdict != fit.HOLDS}, {"sensor expiry"})
        self.assertEqual(self.found["rules"]["sensor expiry"], fit.OPEN)
        spare = [row for rows in self.verdicts.seen.values() for row in rows if row[1].endswith("output 8")]
        self.assertGreater(len(spare), 100)

    def test_the_file_is_checked_and_served(self):
        with tempfile.TemporaryDirectory() as root:
            copy = shutil.copytree(self.folder, Path(root) / self.folder.name)
            (copy / fit.FILE).write_text(fit.dump(self.found))
            self.assertEqual(json.loads((copy / fit.FILE).read_text()), json.loads(json.dumps(self.found)))
            self.assertEqual(check(copy)["fitted outputs"], 7)
            self.serve(copy)
            with patch.object(recorded, "find", return_value=copy):
                with lab(Path(root) / "lab", ["octo:1021:2"], fitted=True) as records:
                    self.assertTrue(records[0]["fitted"])
                (copy / fit.FILE).unlink()
                with self.assertRaisesRegex(ValueError, "fit.json"), lab(Path(root) / "lab", ["octo:1021:2"], fitted=True):
                    pass
            (copy / fit.FILE).write_text(fit.dump(self.found | {"outputs": self.found["outputs"][:7]}))
            with self.assertRaisesRegex(ValueError, "fit.json"):
                check(copy)

    def serve(self, folder):
        """Only writes nobody recorded are modelled."""
        for fitted in (False, True):
            clock = ManualClock()
            device = RecordedDevice(clock, Options(firmware=1021, serial="10000-00002"), recorded.build(folder, fitted))
            self.addCleanup(device.close)
            clock.advance(3 * STATUS_PERIOD_MS)
            before = parse_status(device.status_report())

            def write(data):
                self.assertEqual(report(device, FEATURE, 3, len(data), data).kind, "ok")
                clock.advance(60 * STATUS_PERIOD_MS)
                return parse_status(device.status_report())

            new = write(attached_settings([4000, 6000], False))
            if fitted:
                self.assertEqual([fan.power for fan in new.fans], [4000] * 6 + [6000, 0])
                for fan, rpm in zip(new.fans, [table[9] for table in RPM]):
                    self.assertAlmostEqual(fan.rpm, rpm, delta=25)
                self.assertAlmostEqual(new.fans[6].rpm, 2320, delta=25)
                self.assertEqual(new.total_current, sum(fan.current for fan in new.fans))
                off = write(attached_settings([400, 6000], False))
                self.assertEqual([(fan.power, fan.rpm, fan.flags) for fan in off.fans[:6]], [(400, 0, 8)] * 6)
            else:
                self.assertEqual([fan.power for fan in new.fans], [fan.power for fan in before.fans])
            step = next(step for step in device.model["reactions"] if step.test == "holds")
            shown = write(step.data)
            self.assertEqual(shown.fans, parse_status(step.status[-1][1]).fans)
            self.assertIn(write(SETTINGS).fans, [parse_status(data).fans for data in device.model["stream"]])


class Known(ReportDevice):
    """A device with these fans and pumps on it that follows the OCTO's rules, but for what `differs` changes."""

    def __init__(self, clock, key, parts, share=Readout.SHARE, kept_ms=15_000, differs=lambda settings: settings):
        self.parts, self.share, self.kept_ms, self.differs, self.run, self.fed = parts, share, kept_ms, differs, None, {}
        self.status_endpoint, self.packet_endpoint = 0x83, 2
        model = profile(key)
        super().__init__(clock, Options(firmware=model["firmware"]), model, None)

    def _advance(self):
        layout = LAYOUTS[self.model["key"]]
        if self.run is None:
            report = bytearray(self.model["status"])
            self.run = Modelled(layout, self.parts, self.share, self.memory.settings, report, self._now - TICK_MS)
        self.run.settings = self.differs(layout.settings(self.memory.settings))
        self.run.firmware.software.kept = [value if self._now - at < self.kept_ms else None
                                           for value, at in (self.fed.get(n, (None, 0)) for n in range(16))]
        self.run.advance(self._now)

    def _read(self, report):
        super()._read(report)
        if self.run:
            for at, value in zip(self.run.layout.software, self.run.firmware.software.kept):
                put16(report, at, NO_VALUE if value is None else value)
            report[:] = self.run.patched(report)

    def bulk_out(self, endpoint, data):
        for n in range(16):
            if (value := int.from_bytes(data[1 + 2 * n:3 + 2 * n], "big")) != NO_VALUE:
                self.fed[n] = value, self._now
        return super().bulk_out(endpoint, data)


def on_sensor(data, layout, number, source):
    """An output on a straight curve over a software sensor, as the collector sets it for its tests."""
    at, points = layout.controls[number], [10_000 * n // 15 for n in range(16)]
    return edited(data, (at, [2]), (at + 3, source), (at + 0x13, 0), *((at + 0x15 + 2 * n, p) for n, p in enumerate(points)),
                  *((at + 0x35 + 2 * n, p) for n, p in enumerate(points)))


def fixed(data, layout, number, power, boost=False):
    return edited(data, (layout.controls[number], [0]), (layout.controls[number] + 1, power), (layout.setups[number], [2 * boost]))


class QuadroTest(Folder):
    """Three fans the way the collector drives them: a curve on a software sensor that it sends every second."""

    @classmethod
    def record(cls, root):
        clock = ManualClock()
        cls.known = [FANS[0], None, FANS[2], FANS[4]]
        device = Known(clock, "quadro", cls.known, share=16, kept_ms=7000,
                       differs=lambda s: replace(s, fans=tuple(replace(fan, fallback=8000) for fan in s.fans)))
        cls.addClassCleanup(device.close)
        recording, layout = Recording(device, clock, "quadro"), LAYOUTS["quadro"]
        clock.advance(5000)
        recording.heard = []
        recording.listen(3100)
        settings = own = recording.features[3]
        for n in range(4):
            settings = edited(on_sensor(settings, layout, n, 5 + 15), (layout.setups[n], [0]), (layout.setups[n] + 1, 0))

        def send(test, level, ms, again=1000):
            packet = bytearray(b"\x04" + b"\x7f\xff" * 15 + level.to_bytes(2, "big") + bytes(34))
            recording.write(test, sealed(packet), ms, "bulk", again=again)

        send("drives", 10_000, 200)
        recording.write("drives", settings, 700)
        send("drives", 10_000, 6000)
        send("expiry", 9000, 100)
        send("expiry", 9000, 14_000, None)
        for level in (*LEVELS, *reversed(LEVELS[:-1])):
            send("steps", level, 15_000)
        for level in LEVELS[6::2]:
            send("holds", level, 40_000)
        for level, _ in JUMPS:
            send("jumps", level, 15_000)
        limits = edited(settings, (layout.setups[0] + 1, 2500), (layout.setups[0] + 3, 7500))
        send("control", 5000, 300)
        recording.write("control", limits, 5000)
        send("control", 6000, 5000)
        recording.write("control", edited(limits, (layout.controls[3], [3])), 5000)
        at = layout.controls[2]
        aims = edited(settings, (at, [1]), (at + 5, 5000), (at + 7, 500), (at + 9, 500), (at + 11, 0), (at + 13, 1), (at + 15, 0))
        recording.write("control", aims, 900)
        send("control", 6000, 8000)
        send("control", 4900, 8000)
        recording.write("restore", own, 5000)
        return recording.save(root)

    def test_the_numbers_of_its_fans_come_back(self):
        self.assertIsNone(self.parts[1])
        self.assertEqual(self.found["reading_share"], 16)
        for part, known in zip(self.parts, self.known):
            if known:
                self.assertEqual((part.starts, part.stops), (known.starts, known.stops))
                self.assertSpeeds(part, known, 4, 2)

    def test_the_rules_that_differ_are_named_and_the_others_hold(self):
        verdicts = self.found["rules"]
        self.assertEqual({rule for rule in verdicts if verdicts[rule] == fit.FAILS}, {"fallback", "sensor expiry"})
        for rule in ("preset", "curve", "target mode", "follow", "minimum and maximum"):
            self.assertEqual(verdicts[rule], fit.HOLDS, rule)
        self.assertIn("software sensor 16: expected 10 s, the device showed", self.text)
        self.assertRegex(self.text, r"fallback: does not hold.*\n +expiry 2, output 1: expected 100 %, the device showed 80 %")
        self.assertAlmostEqual(self.found["sensor_kept_ms"], 7000, delta=505)


class D5NextTest(Folder):
    """A fan and a pump that runs from the device, driven by fixed powers."""

    @classmethod
    def record(cls, root):
        clock = ManualClock()
        cls.known = [FANS[1], replace(D5, unpowered=2500, half_ma=tuple(power / 10 for power in D5.powers))]
        device = Known(clock, "d5next", cls.known)
        cls.addClassCleanup(device.close)
        recording, layout = Recording(device, clock, "d5next"), LAYOUTS["d5next"]
        clock.advance(5000)
        recording.heard = []
        recording.listen(3100)
        own = recording.features[3]

        def send(test, fan, pump, ms=15_000, boost=False):
            recording.write(test, fixed(fixed(own, layout, 0, fan, boost), layout, 1, pump), ms)

        send("drives", 0, 10_000)
        for fan, pump in (*zip(LEVELS, PUMPS), *zip(LEVELS[-2::-1], PUMPS[-2::-1])):
            send("steps", fan, pump)
        for fan, pump in ((2000, 10_000), (4000, 8000), (6000, 6000), (8000, 4000), (10_000, 2000)):
            send("holds", fan, pump, 40_000)
        for fan, pump in JUMPS:
            send("jumps", fan, pump)
        for fan in (0, 2500, 0, 4000):
            send("boost", fan, 6000, 12_000, True)
        for pump in (10_000, 0, 10_000):
            send("pump-stop", 10_000, pump, 10_000)
        recording.write("restore", own, 5000)
        return recording.save(root)

    def test_the_numbers_of_its_fan_and_pump_come_back(self):
        fan, pump = self.parts
        self.assertEqual((fan.starts, fan.stops), (1000, 500))
        self.assertSpeeds(fan, self.known[0], 4, 2)
        self.assertSpeeds(pump, self.known[1], 4, 2)
        self.assertAlmostEqual(pump.unpowered, 2500, delta=5)
        self.assertNotIn("at 0 % was not seen", self.text)
        self.assertAlmostEqual(pump.half_ma[-1], 1000, delta=2)
        self.assertEqual(self.found["rules"]["start boost"], fit.HOLDS)
        for error in self.found["jumps_error"]:
            self.assertLess(error["mean"], error["repeating_mean"] / 10)


if __name__ == "__main__":
    unittest.main()
