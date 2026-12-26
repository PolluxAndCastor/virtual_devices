import json
import unittest

from bench import replay
from tests import test_usbpcap
from tests.test_usbpcap import record


class HardwareRecording(unittest.TestCase):
    def test_seven_complete_physical_bench_runs(self):
        cases = json.loads(replay.GOLDEN.read_text())["cases"]
        self.assertEqual({c["test"] for c in cases}, replay.CASES)
        result = replay.compare(cases)
        self.assertEqual(result["reports"], 264)
        self.assertEqual(result["differences"][:3], [], "R:b1,b2,b13,b14,b17,b18,b20")
        self.assertLessEqual(len({r[0] for r in result["small_control_deltas"]}), 66)

    def test_output_eight_never_receives_the_sampling_allowance(self):
        case = json.loads(replay.GOLDEN.read_text())["cases"][0]
        case["steps"][0]["samples"][0][-4][7] += 1
        diff = replay.compare([case])["differences"]
        self.assertEqual([r[1:3] for r in diff], [["power", 8]])

    def test_wrong_crc_or_missing_sample_is_not_a_pass(self):
        case = json.loads(replay.GOLDEN.read_text())["cases"][0]
        case["steps"][0]["check"] = "0000"
        with self.assertRaisesRegex(ValueError, "CRC"):
            replay.compare([case])
        case["steps"][0]["samples"] = []
        with self.assertRaisesRegex(ValueError, "empty step"):
            replay.compare([case])

    def trace(self, settings, size=256, flags=0, writes=()):
        rows = []
        for value, data in [(0x303, settings), (0x308, replay.NAMES)]:
            setup = bytes.fromhex("a101") + value.to_bytes(2, "little") + bytes.fromhex("01005f06")
            rows.extend([record("S", 2, 0x80, 0, 1631, setup), record("C", 2, 0x80, 0, len(data), data=data)])
        for data in writes:
            rows.extend([record("S", 3, 2, 0, len(data), data=data), record("C", 3, 2, 0, len(data))])
        data = bytearray(size)
        data[0] = 1
        if len(data) > 0xE4:
            data[0xE4] = flags
        for i in range(3):
            rows.extend([record("S", 1, 0x83, 0, 327),
                         record("C", 1, 0x83, 0, 327, data=bytes(data), usec=i * 100)])
        return test_usbpcap.QemuCapture.capture(self, rows)

    def test_usb_comparison_checks_read_bytes_and_interrupt_length(self):
        ref = self.trace(replay.SETTINGS)
        same = replay.compare_usb(ref, self.trace(replay.SETTINGS))
        self.assertEqual(same["matched"], 2)
        self.assertTrue(same["ordered"])
        self.assertEqual(same["physical"]["captured_status_bytes"], [256])
        result = replay.compare_usb(ref, self.trace(replay.SETTINGS[:-1] + b"\0"))
        self.assertEqual(result["matched"], 1)
        self.assertTrue(result["physical_only"])
        with self.assertRaisesRegex(ValueError, "interrupt"):
            replay.compare_usb(ref, self.trace(replay.SETTINGS, size=100))
        result = replay.compare_usb(ref, self.trace(replay.SETTINGS, flags=8))
        self.assertEqual(result["status_changes"], ["fan8"])

    def test_same_packets_in_reverse_order_are_a_difference(self):
        recording = json.loads(replay.CONTROLS.read_text())
        writes = [bytes.fromhex(s["bulk"]) for s in recording["steps"] if "bulk" in s][:2]
        a = self.trace(replay.SETTINGS, writes=writes)
        b = self.trace(replay.SETTINGS, writes=reversed(writes))
        result = replay.compare_usb(a, b)
        self.assertEqual(result["matched"], 4)
        self.assertFalse(result["report_order"])

    def test_recorded_controller_transitions(self):
        recording = json.loads(replay.CONTROLS.read_text())
        self.assertEqual(replay.compare_controls(recording), {"reports": 80, "differences": []})
        recording["steps"][0]["status"][0][1] = 1
        self.assertEqual(replay.compare_controls(recording)["differences"], [["preset/1", "unit16", None, 1, 0]])
        recording["steps"][0]["settings"].pop()
        with self.assertRaisesRegex(ValueError, "patch"):
            replay.compare_controls(recording)

    def test_spare_fan_matches_power_and_flags_in_both_boosts(self):
        recording = json.loads(replay.FAN.read_text())
        result = replay.compare_fans(recording)
        self.assertEqual(result["reports"], 358)
        self.assertEqual(result["differences"], [], "R:d10, firmware 1021, 12 Dec 2026")
        for run in result["fan_runs"]:
            self.assertLess(run["rpm_mae"], 30)
            self.assertLess(run["ma_mae"], 2)
        recording["runs"][0][0]["crc"] = "0000"
        with self.assertRaisesRegex(ValueError, "CRC"):
            replay.compare_fans(recording)

    def test_the_attached_fans_and_pump_follow_the_recording(self):
        result = replay.compare_attached(json.loads(replay.ATTACHED.read_text()))
        self.assertEqual(result["reports"], 1916)
        self.assertEqual(result["differences"], [], "R:e1 to R:e5, firmware 1021, 22 Dec 2026")
        runs = result["attached_runs"]
        self.assertLess(max(runs["settled"]["settled_mae"]), 15)
        for name in ("steps", "rising", "falling"):
            self.assertLess(max(runs[name]["settled_mae"]), 30, name)
            self.assertLess(max(runs[name]["settled_max"]), 120, name)
            self.assertLess(max(runs[name]["ma_mae"]), 2, name)

    def test_curve_transition_allowance_expires_after_one_report(self):
        recording = json.loads(replay.TIMING.read_text())
        result = replay.compare_timing(recording)
        self.assertEqual(result["reports"], 32)
        self.assertEqual(result["differences"], [], "R:b16, 16 timed software sensor updates")
        self.assertLessEqual(len(result["timing_deltas"]), 11)
        step = recording["steps"][-1]
        step["before_ms"] = 10
        step["status"][0][0] = 1234
        step["status"][1][1] = recording["steps"][-2]["status"][1][1]
        fields = [r[1] for r in replay.compare_timing(recording)["differences"]]
        self.assertIn("sensor16", fields)
        self.assertIn("controller", fields)
