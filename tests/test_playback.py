"""Recordings arrive again as they were recorded. The three public folders come from real devices, see their READMEs."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devices.octo.reports import SAVE_REPORT, sealed, u16, u32
from virtual_devices import recorded
from virtual_devices.check import check
from virtual_devices.clock import ManualClock
from virtual_devices.descriptors import OK, STALL
from virtual_devices.lab import lab, parse
from virtual_devices.models import create
from virtual_devices.recorded import FIXTURES, statuses
from tests.test_lab import request

MINUTES = 10 * 60_000
UPTIME = (0x14, 4)
PLAYED = {  # model, firmware: endpoint of the status, ms between two reports, counters beside the uptime
    ("octo", 1020): (0x83, 1010, []),
    ("highflow", 1017): (0x83, 1011, [(0x20, 2), (0x65, 4), (0x69, 4), (0x6D, 4)]),
    ("vision", 1018): (0x81, 500, [(0x20, 2), (0x23, 4)]),
}


def without(data, places):
    data = bytearray(data)
    for offset, size in places:
        data[offset:offset + size] = bytes(size)
    return bytes(data)


class Listener:
    """Reads the status as a USB server does: as soon as the device says it is there."""

    def __init__(self, device, clock, endpoint):
        self.device, self.clock, self.endpoint, self.got = device, clock, endpoint, []
        device.add_listener(self)

    def in_ready(self, endpoint):
        while reply := self.device.interrupt_in(self.endpoint, 1024):
            self.got.append((self.clock.now_ms(), reply.data))

    def power(self, on):
        pass


class Playback(unittest.TestCase):
    def device(self, *args, **more):
        clock = ManualClock()
        device = create(clock, *args, **more)
        self.addCleanup(device.close)
        return device, clock

    def test_ten_minutes_arrive_as_recorded_and_the_counters_count_on(self):
        for (key, firmware), (endpoint, period, counters) in PLAYED.items():
            with self.subTest(key):
                device, clock = self.device(key, firmware=firmware)
                listener = Listener(device, clock, endpoint)
                clock.advance(MINUTES)
                own = [data for _, data in statuses(FIXTURES / f"{key}-{firmware}")]
                places = [UPTIME, *counters]
                self.assertEqual([at for at, _ in listener.got], list(range(period, MINUTES + 1, period)))
                self.assertGreater(len(listener.got), 2 * len(own))
                for number, (_, data) in enumerate(listener.got):
                    self.assertEqual(without(data, places), without(own[number % len(own)], places))
                for offset, size in places:
                    values = [int.from_bytes(data[offset:offset + size], "big") for _, data in listener.got]
                    self.assertEqual(values[0], int.from_bytes(own[0][offset:offset + size], "big"))
                    self.assertTrue(all(0 <= new - old for old, new in zip(values, values[1:])), f"counter at {offset}")
                uptimes = [u32(data, UPTIME[0]) for _, data in listener.got]
                self.assertAlmostEqual((uptimes[-1] - uptimes[0]) * 100, listener.got[-1][0] - period, delta=100)

    def test_a_power_cut_starts_the_uptime_again(self):
        device, clock = self.device("octo", firmware=1020)
        clock.advance(MINUTES)
        before = device.status_report()
        device.restart()
        self.assertLess(u32(device.status_report(), UPTIME[0]), u32(before, UPTIME[0]))
        clock.advance(1010)
        self.assertEqual(device.interrupt_in(0x83, 1024).data, statuses(FIXTURES / "octo-1020")[0][1])

    def test_vision_answers_on_its_own_endpoint_only(self):
        device, clock = self.device("vision", firmware=1018)
        clock.advance(500)
        self.assertEqual(device.interrupt_in(0x81, 1024).data[0], 1)
        self.assertIsNone(device.interrupt_in(0x82, 1024))
        self.assertEqual(device.bulk_out(0x02, b"\xc8\x64").kind, STALL)

    def test_known_packets_are_taken_and_software_sensors_expire(self):
        device, clock = self.device("octo", firmware=1020)
        packet = bytearray(b"\x04" + b"\x7f\xff" * 16 + bytes(18))
        packet[1:3] = (2550).to_bytes(2, "big")
        self.assertEqual(device.bulk_out(2, sealed(packet)).kind, OK)
        self.assertEqual(u16(device.status_report(), 0x45), 2550)
        self.assertEqual(device.bulk_out(2, bytes([12]).ljust(63, b"\0")).kind, OK)
        self.assertEqual(device.bulk_out(2, bytes([12]).ljust(64, b"\0")).kind, STALL)
        clock.advance(15_010)
        self.assertEqual(u16(device.status_report(), 0x45), 0x7FFF)

    def test_settings_are_kept_only_after_the_save_command(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "01-vision.json"
            device, _ = self.device("vision", firmware=1018, path=path)
            settings = bytearray((FIXTURES / "vision-1018/feature-03.bin").read_bytes())
            settings[40] ^= 1
            settings = sealed(settings)
            self.assertEqual(request(device, 3, settings, True).kind, OK)
            device.restart()
            self.assertNotEqual(request(device, 3, settings).data, settings)
            self.assertEqual(request(device, 3, settings, True).kind, OK)
            self.assertEqual(request(device, 2, SAVE_REPORT, True).kind, OK)
            device.restart()
            self.assertEqual(request(device, 3, settings).data, settings)
            self.assertEqual([p.name for p in Path(folder).iterdir()], ["01-vision-1018.json"])


class Units(unittest.TestCase):
    """A second unit of a model and firmware, made here from the first one with another uptime."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        for name in ("octo-1020", "octo-1020-2"):
            shutil.copytree(FIXTURES / "octo-1020", self.root / name)
        second = self.root / "octo-1020-2"
        about = recorded.described(second) | {"format": 2, "unit": 2, "made_with": "a test"}
        about["status"]["period_ms"] = 980
        (second / "device.json").write_text(json.dumps(about))
        find = mock.patch.object(recorded.find, "__defaults__", (None, self.root))
        find.start()
        self.addCleanup(find.stop)

    def test_the_number_behind_the_firmware_picks_the_unit(self):
        self.assertEqual([parse(spec) for spec in ("octo", "octo:1020", "octo:1020:2")],
                         [("octo", None, None), ("octo", 1020, None), ("octo", 1020, 2)])
        with lab(self.root / "lab", ["octo:1020", "octo:1020:2"]) as records:
            self.assertEqual([r["recording"] for r in records], ["octo-1020", "octo-1020-2"])
            self.assertEqual([r["serial"] for r in records], ["10000-00001", "10000-00002"])
        for spec in ("octo:1020:3", "octo:1021:2", "octo:1020:2:1", "octo:x"):
            with self.subTest(spec), self.assertRaises(ValueError), lab(self.root / "lab", [spec]):
                pass

    def test_the_only_recording_plays_without_its_number(self):
        """The collector names a folder after the day and a random number, so there is no unit 1."""
        shutil.rmtree(self.root / "octo-1020")
        folder = (self.root / "octo-1020-2").rename(self.root / "octo-1020-2612254821")
        about = recorded.about(folder) | {"unit": 2612254821}
        (folder / "device.json").write_text(json.dumps(about))
        check(folder)
        with lab(self.root / "lab", ["octo:1020"]) as records:
            self.assertEqual([r.get("recording") for r in records], [folder.name])

    def test_each_unit_keeps_its_own_pace(self):
        for unit, period in ((1, 1010), (2, 980)):
            clock = ManualClock()
            device = create(clock, "octo", firmware=1020, unit=unit)
            self.addCleanup(device.close)
            listener = Listener(device, clock, 0x83)
            clock.advance(10_000)
            self.assertEqual([at for at, _ in listener.got], list(range(period, 10_001, period)))


if __name__ == "__main__":
    unittest.main()
