import json
import struct
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from . import FIELDS, NAMES, SAVE, SAVE_REPORT, SETTINGS, WRITE, compare, intended, load, sealed
from .__main__ import main


def usbmon(commands):
    output = bytearray(struct.pack("<IHHIIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 189))
    for index, (ms, setup, payload) in enumerate(commands):
        ep = setup[0] & 128
        for kind in (b"S", b"C"):
            incoming = kind == b"C"
            data = payload if bool(ep) == incoming else b""
            head = struct.pack("<QcBBBHccqiiII", index, kind, 2, ep, 1, 0, b"-" if incoming else b"\0",
                               b"\0", 0, 0, 0, len(data), len(data))
            record = head + (bytes(8) if incoming else setup) + data
            output.extend(struct.pack("<IIII", ms // 1000, ms % 1000 * 1000, len(record), len(record)))
            output.extend(record)
    return bytes(output)


def edit(report, delay=3800, readback=True):
    read = bytes.fromhex("a101030301005f06")
    steps = [(0, read, SETTINGS), (100, bytes.fromhex("a101080301005f06"), NAMES),
             (500, WRITE, report)]
    if readback:
        steps.append((700, read, report))
    return steps + [(500 + delay, SAVE, SAVE_REPORT)]


class ComparisonTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.paths = [self.root / f"run{i}.pcap" for i in range(4)]

    def record(self, reference, actual, delay=3800):
        for i, path in enumerate(self.paths):
            path.write_bytes(usbmon(edit(reference if i < 2 else actual, delay + i, i >= 2)))

    def evaluate(self, field="preset"):
        return compare(field, self.paths[:2], self.paths[2:])

    def test_restarts_and_retry_for_each_setting(self):
        for field in FIELDS:
            with self.subTest(field=field):
                self.record(intended(field), intended(field))
                result = self.evaluate(field)
                self.assertEqual(result["regression"]["differences"], [])
                self.assertEqual(result["regression"]["issues"], [])
                self.assertEqual(result["captures"]["coldplate"][0]["readback_ms"], [200])
                self.assertEqual(result["captures"]["windows"][1]["save_ms"], 3801)

    def test_cases_keep_incidental_bytes_and_ignore_jitter(self):
        actual = intended("preset")
        changed = bytearray(actual)
        changed[25] ^= 1
        self.record(sealed(changed), actual)
        result = self.evaluate()
        self.assertEqual([d["offset"] for d in result["regression"]["differences"]], [25])
        self.record(sealed(changed), actual, 3890)
        self.assertEqual(self.evaluate()["case_id"], result["case_id"])
        previous = self.root / "previous.json"
        previous.write_text(json.dumps(result))
        command = ["comparison", "preset", "--windows", *map(str, self.paths[:2]),
                   "--coldplate", *map(str, self.paths[2:])]
        with redirect_stdout(StringIO()):
            with patch.object(sys, "argv", command):
                self.assertEqual(main(), 1)
            with patch.object(sys, "argv", command + ["--expect", str(previous)]):
                self.assertEqual(main(), 0)
                self.record(actual, actual)
                self.assertEqual(main(), 1)

    def test_same_mistake_on_both_sides_is_a_failure(self):
        self.record(SETTINGS, SETTINGS, 4400)
        issues = self.evaluate()["regression"]["issues"]
        self.assertIn("windows: save outside comparison window", issues)
        self.assertIn("coldplate: requested field differs", issues)

    def test_invalid_data_or_unknown_command_is_refused(self):
        valid = edit(intended("preset"))
        corrupt = bytearray(SETTINGS)
        corrupt[100] ^= 1
        bad_save = bytearray(SAVE_REPORT)
        bad_save[3] ^= 1
        for steps in [valid[:-1], valid[1:], valid + valid[-1:], valid[:2] + [(300, WRITE, corrupt)] + valid[3:],
                      valid[:-1] + [(4500, SAVE, sealed(bad_save))],
                      valid[:3] + [(700, valid[0][1], SETTINGS)] + valid[4:],
                      valid + [(4500, bytes.fromhex("2109050301000100"), b"\x05")]]:
            with self.subTest(count=len(steps)):
                self.paths[0].write_bytes(usbmon(steps))
                with self.assertRaises(ValueError):
                    load(self.paths[0])

    def test_missing_completion_or_partial_capture_is_refused(self):
        raw = usbmon(edit(intended("preset")))
        for cut in (1, 64):
            self.paths[0].write_bytes(raw[:-cut])
            with self.assertRaises(ValueError):
                load(self.paths[0])

    def test_independent_edits_are_required(self):
        report = intended("preset")
        self.record(report, report)
        self.paths[1].write_bytes(self.paths[0].read_bytes())
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.evaluate()
        self.paths[1].write_bytes(usbmon(edit(SETTINGS)))
        with self.assertRaisesRegex(ValueError, "different settings"):
            self.evaluate()
