import unittest
from struct import pack_into, unpack_from
from unittest import mock

from devices.octo.reports import checksum_ok, crc16_usb, sealed, u16, u32
from virtual_devices import recorded
from virtual_devices.clock import ManualClock
from virtual_devices.descriptors import OK, STALL
from virtual_devices.models import create, profile, report_map


def frame(model, elapsed=0, settings=None, sensors=None):
    reports = {}
    data = settings if settings is not None else model.get("settings")
    if data:
        reports[data[0]] = sealed(data) if model["checksum"] == "crc16_usb" else bytes(data)
    if sensors:
        reports[4] = sensors
    status = bytearray(model["status"])
    model["update"](status, reports, elapsed)
    return bytes(status)


class SyntheticReports(unittest.TestCase):
    """The hand-written models, also of a firmware that has a recording."""

    def setUp(self):
        find = mock.patch.object(recorded, "find", return_value=None)
        find.start()
        self.addCleanup(find.stop)

    def test_status_layouts_and_clocks(self):
        for key, pid, version, length, offset in (
            ("quadro", 0xF00D, 1034, 220, 13),
            ("d5next", 0xF00E, 1019, 158, 13),
            ("aquastream", 0xF00B, 1011, 104, 13),
            ("aquaero5", 0xF001, 2104, 903, 11),
            ("aquaero6", 0xF001, 2104, 903, 11),
            ("highflow", 0xF012, 1017, 164, 13),
            ("farbwerk360", 0xF010, 1025, 182, 13),
            ("farbwerk_usb", 0xF00A, 1009, 140, 21),
            ("ampinel", 0xF015, 0, 544, None),
            ("leakshield", 0xF014, 1018, 820, 13),
        ):
            with self.subTest(key=key):
                model = profile(key)
                self.assertEqual((model["pid"], model["firmware"]), (pid, version))
                status = frame(model, 1000)
                self.assertEqual(len(status), length)
                self.assertEqual(status[0], 1)
                self.assertNotEqual(status, model["status"])
                self.assertEqual(frame(model), model["status"])
                if offset is not None:
                    self.assertEqual(u16(status, offset), version)
                if model["serial_offset"] is not None:
                    serial = 7 if key.startswith("aquaero") else 3
                    self.assertEqual(unpack_from(">HH", status, serial), (10000, 1))

    def test_legacy_feature_layouts(self):
        for key, pid, code, length, firmware, offset, serial in (
            ("aquastream_xt", 0xF0B6, 4, 66, 1017, 0x32, 0x3A),
            ("poweradjust3", 0xF0BD, 3, 49, 1010, 0x21, 0x27),
            ("highflow_usb", 0xF003, 2, 50, 1012, 3, 9),
            ("mps", 0xF003, 2, 50, 1012, 3, 9),
        ):
            with self.subTest(key=key):
                model = profile(key)
                status = frame(model, 1010)
                self.assertEqual(model["pid"], pid)
                self.assertEqual((len(status), status[0]), (length, code))
                self.assertEqual(unpack_from("<H", status, offset)[0], firmware)
                self.assertEqual(unpack_from("<H", status, serial)[0], 10000)
                self.assertEqual(report_map(model)[0][3, code], "status")
                self.assertNotEqual(status, model["status"])

    def test_identification_only(self):
        for key, pid in (
            ("aquaero4", 0xF0B0), ("aquaduct_ii_iii", 0xF0B8),
            ("aquaduct_iv_v", 0xF002), ("tubemeter", 0xF0B1), ("vision", 0xF00C)
        ):
            with self.subTest(key=key):
                model = profile(key)
                self.assertEqual(model["pid"], pid)
                self.assertTrue(model["identification_only"])
                self.assertEqual(frame(model, 5000), b"")
                self.assertEqual(report_map(model), ({}, {}))

    def test_writable_reports(self):
        for key, length, names, kind in (
            ("quadro", 961, 1013, 3), ("d5next", 809, 0, 3),
            ("highflow", 682, 773, 2), ("farbwerk360", 1666, 0, 2)
        ):
            with self.subTest(key=key):
                model = profile(key)
                self.assertEqual(len(model["settings"]), length)
                self.assertEqual(model["settings"][0], 3)
                self.assertTrue(checksum_ok(model["settings"]))
                self.assertEqual(len(model.get("names", b"")), names)
                if names:
                    self.assertEqual(model["names"][0], 8)
                    self.assertTrue(checksum_ok(model["names"]))
                self.assertEqual(report_map(model)[1][kind, 2], "save")
                self.assertEqual(model["save"], bytes.fromhex("02000000020000000034c6"))

    def test_quadro_follows_a_software_temperature_curve(self):
        sensors = bytearray(67)
        pack_into(">BH", sensors, 0, 4, 3000)
        sensors[33] = 3
        sensors[49:65] = bytes([100] * 16)
        for version, length in ((1028, 188), (1032, 220), (1033, 220), (1034, 220)):
            with self.subTest(version=version):
                model = profile("quadro", version)
                data = bytearray(model["settings"])
                data[0x36] = 2
                pack_into(">H", data, 0x39, 5)
                data[0x8B] = 3
                status = frame(model, 1200, data, sealed(sensors))
                self.assertEqual(len(status), length)
                self.assertEqual(u32(status, 0x14), 12)
                self.assertEqual(u16(status, 0x3C), 3000)
                self.assertEqual(status[0x5C], 3)
                self.assertEqual(u16(status, 0x70), 5000)
                self.assertEqual(u16(status, 0x7D), 5000)
                self.assertEqual(u16(frame(model, settings=data), 0x70), 10000)

    def test_d5next_channels_are_independent(self):
        model = profile("d5next")
        data = bytearray(model["settings"])
        pack_into(">H", data, 0x97, 5000)
        status = frame(model, settings=data)
        self.assertEqual(status[0x5F:0x6C], model["status"][0x5F:0x6C])
        self.assertEqual(u16(status, 0x6C), 5000)
        self.assertEqual(u16(status, 0x74), 2400)
        self.assertLess(u16(status, 0x59), u16(model["status"], 0x59))

    def test_temperature_offsets(self):
        for key, field, sensor in (
            ("farbwerk360", 8, 0x32), ("quadro", 10, 0x34), ("d5next", 0x2D, 0x57),
            ("aquaero5", 0xDB, 0x65), ("aquaero6", 0xDB, 0x65), ("highflow", 0x2B, 0x55)
        ):
            with self.subTest(key=key):
                model = profile(key)
                data = bytearray(model["settings"])
                pack_into(">h", data, field, -125)
                status = frame(model, settings=data)
                self.assertEqual(u16(status, sensor), u16(model["status"], sensor) - 125)

    def test_aquaero_shared_preset_and_revision(self):
        for key, hardware in (("aquaero5", 5600), ("aquaero6", 6000)):
            for version, length in ((2009, 871), (2104, 903)):
                with self.subTest(key=key, version=version):
                    model = profile(key, version)
                    data = bytearray(model["settings"])
                    self.assertEqual((len(data), data[0], u16(data, 1)), (2707, 11, 1200))
                    pack_into(">H", data, 0x230, 0x5C)
                    pack_into(">H", data, 0x55C, 7250)
                    status = frame(model, 3000, data)
                    self.assertEqual(len(status), length)
                    self.assertEqual(u16(status, 15), hardware)
                    self.assertEqual(u32(status, 17), 3)
                    self.assertEqual(u16(status, 0x169), 7250)
                    self.assertEqual(u16(status, 0x175), 7250)
                    self.assertEqual(u16(status, 0x2DF), 7250)

    def test_xt_manual_fan_stop(self):
        model = profile("aquastream_xt")
        data = bytearray(model["settings"])
        self.assertEqual((len(data), data[0], data[0x1A]), (52, 6, 1))
        self.assertEqual(model["save"], bytes((2, 5, 0, 0)))
        data[0x1B] = 0
        status = frame(model, settings=data)
        self.assertEqual(unpack_from("<HHB", status, 0x1B), (0, 4, 0))
        self.assertEqual(status[0x13:0x17], model["status"][0x13:0x17])

    def test_bulk_feeds_use_different_crc_ranges(self):
        for key, length, first in (("leakshield", 51, 0), ("quadro", 67, 1)):
            with self.subTest(key=key):
                device = create(ManualClock(), key)
                self.addCleanup(device.close)
                packet = bytearray(length)
                pack_into(">B16H", packet, 0, 4, 3800, 1140, *([0x7FFF] * 14))
                packet[33:35] = bytes((3, 12 if key == "leakshield" else 3))
                if key == "quadro":
                    packet[49:65] = bytes([100] * 16)
                for offset, expected in ((1 - first, STALL), (first, OK)):
                    pack_into(">H", packet, length - 2, crc16_usb(packet[offset:-2]))
                    self.assertEqual(device.bulk_out(2, bytes(packet)).kind, expected)
                status = device.status_report()
                if key == "leakshield":
                    self.assertEqual(u16(status, 101), 3800)
                    self.assertEqual(u16(status, 111), 1140)
                    self.assertLess(u16(status, 291), u16(status, 285))
                    self.assertLess(u16(status, 285), u16(status, 295))
                else:
                    self.assertEqual(status[0x3C:0x6C], packet[1:49])
                device.restart()
                self.assertEqual(u16(device.status_report(), 101 if key == "leakshield" else 0x3C), 0x7FFF)

    def test_ampinel_totals(self):
        status = frame(profile("ampinel"), 9000)
        milliamps = sum(unpack_from(">6H", status, 0x6F))
        self.assertEqual(u16(status, 0xC9) * 10, milliamps)
        self.assertEqual(u16(status, 0xC7), round(u16(status, 0xCF) * milliamps / 100000))

    def test_highflow_volume(self):
        status = frame(profile("highflow"), 90000)
        self.assertEqual(unpack_from(">3I", status, 0x65), (3, 1998, 90))

    def test_restart_increments_start_count_and_resets_uptime(self):
        for key in ("quadro", "d5next", "highflow", "farbwerk360"):
            with self.subTest(key=key):
                clock = ManualClock()
                device = create(clock, key, number=2)
                self.addCleanup(device.close)
                clock.advance(1500)
                first = device.status_report()
                self.assertEqual(unpack_from(">II", first, 0x14), (15, 1))
                device.restart()
                second = device.status_report()
                self.assertEqual(unpack_from(">II", second, 0x14), (0, 2))
                self.assertEqual(unpack_from(">HH", second, 3), (10000, 2))


class AnyRecording(unittest.TestCase):
    def test_no_recording_changes_what_is_tested_here(self):
        """Somebody may send a recording of any model and firmware. Here there is one of each."""
        every = mock.MagicMock(**{"get.return_value": recorded.FIXTURES / "octo-1020"})
        tests, result = unittest.defaultTestLoader.loadTestsFromTestCase(SyntheticReports), unittest.TestResult()
        with mock.patch.object(recorded, "recordings", return_value=every):
            self.assertIn("folder", profile("quadro", 1034))
            tests.run(result)
        self.assertGreater(result.testsRun, 10)
        self.assertEqual([text for _, text in result.errors + result.failures], [])
