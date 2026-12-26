"""Review the two high flow NEXT recordings, `highflow-1017` and `highflow-1017-2`, and altered copies of the first."""

import contextlib
import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from devices.octo.reports import sealed
from virtual_devices import compare, reactions, recorded
from virtual_devices.__main__ import main

FIRST = recorded.FIXTURES / "highflow-1017"
SECOND = recorded.FIXTURES / "highflow-1017-2"
ADDED_LATER = "reactions.jsonl", "pages.jsonl", "settings.jsonl", "session.json"


class Compare(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.base = self.root / "base"
        self.current = self.root / "current"
        self.first = shutil.copytree(FIRST, self.base / FIRST.name, ignore=shutil.ignore_patterns(*ADDED_LATER))
        shutil.copytree(self.base, self.current)

    def copy(self, unit=2, firmware=1017):
        new = shutil.copytree(self.first, self.current / recorded.folder_name("highflow", firmware, unit))
        info = recorded.described(new) | {"format": 2, "unit": unit, "firmware": firmware, "made_with": "test"}
        (new / "device.json").write_text(json.dumps(info))
        return new

    def report(self, blocked=False):
        lines, failed = compare.changes(self.base, self.current)
        self.assertEqual(failed, blocked, lines)
        return "\n".join(lines)

    def test_two_meters_and_command(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["compare", str(SECOND), "--base", str(self.base)]), 0)
        report = out.getvalue()
        for expected in ("1 existing", "USB descriptors: same", "Report layout: same", "217/682",
                         "178.7–179 l/h → 32.7–32.8 l/h", "1011 → 1009 ms", "KEEP"):
            self.assertIn(expected, report)

    def test_duplicate_even_with_another_unit_and_readme(self):
        new = self.copy()
        (new / "README.md").write_text("another unit")
        self.assertIn("exact duplicate", self.report(True))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["compare", str(new), "--base", str(self.base)]), 1)

    def test_compares_new_units_to_each_other(self):
        self.copy(1, 1018)
        self.assertIn("new firmware", self.report())
        self.copy(2, 1018)
        self.assertIn("exact duplicate", self.report(True))

    def test_overwrite_deletion_and_supplement(self):
        old = self.current / FIRST.name
        self.assertIn("No recording changes", self.report())
        (old / "pages.jsonl").write_text('{"page":"example"}\n')
        self.assertIn("supplement", self.report())
        (old / "status.jsonl").write_bytes((SECOND / "status.jsonl").read_bytes())
        self.assertIn("replaced", self.report(True))
        shutil.rmtree(old)
        self.assertIn("removed", self.report(True))

    def test_a_later_run_adds_reactions_but_replaces_none(self):
        old = self.current / FIRST.name
        self.reaction(old, "ok")
        self.assertIn("SUPPLEMENT", self.report())
        shutil.copy(old / "reactions.jsonl", self.first)
        self.assertIn("No recording changes", self.report())
        self.reaction(old, "refused")
        self.assertIn("replaced", self.report(True))

    def test_a_recording_takes_no_folder_made_by_hand(self):
        name = recorded.folder_name("highflow", 1018, 1)
        (self.base / name).mkdir()
        (self.base / name / "probe.txt").write_text("made by hand")
        new = self.copy(1, 1018)
        self.assertIn("BLOCK — the folder is taken", self.report(True))
        self.assertTrue(compare.compare(new, self.base)[1])
        shutil.rmtree(new)
        self.copy(2, 1018)
        self.assertIn("new firmware", self.report())

    def test_private_fields_counters_and_small_variations_do_not_add_coverage(self):
        new = self.copy()
        for name in ("feature-08.bin", "feature-0c.bin", "string3.bin"):
            (new / name).write_bytes(b"private")
        path = new / "status.jsonl"
        lines = path.read_text().splitlines()
        at, whole = json.loads(lines[0])
        data = bytearray.fromhex(whole)
        data[0x14] ^= 1
        data[0x52] += 1
        lines[0] = json.dumps([at + 1, data.hex()])
        path.write_text("\n".join(lines))
        report = self.report()
        self.assertIn("SKIP", report)
        self.assertNotIn("private", report)
        self.reaction(new, "ok")
        self.assertIn("KEEP", self.report())
        self.assertIn("reactions.jsonl: added", self.report())

    def test_sensor_appears(self):
        new = self.copy()
        path = new / "status.jsonl"
        lines = path.read_text().splitlines()
        at, whole = json.loads(lines[0])
        data = bytearray.fromhex(whole)
        data[0x57:0x59] = (2300).to_bytes(2, "big")
        lines[0] = json.dumps([at, data.hex()])
        path.write_text("\n".join(lines))
        self.assertIn("External probe: absent → 23 °C", self.report())
        self.assertIn("KEEP", self.report())

    def test_new_model_and_unknown_readings(self):
        vision = recorded.FIXTURES / "vision-1018"
        shutil.copytree(vision, self.current / vision.name)
        self.assertIn("new model", self.report())
        other = shutil.copytree(vision, self.current / "vision-1018-2")
        info = recorded.described(other) | {"format": 2, "unit": 2, "made_with": "test"}
        (other / "device.json").write_text(json.dumps(info))
        (other / "status.jsonl").write_text((vision / "status.jsonl").read_text().rstrip())
        self.assertIn("not decoded", self.report())
        self.assertIn("REVIEW", self.report())

    def test_original_submission_would_have_blocked(self):
        old = self.current / FIRST.name
        (old / "feature-03.bin").write_bytes((SECOND / "feature-03.bin").read_bytes())
        self.assertIn("BLOCK", self.report(True))
        lines, failed = compare.compare(old, self.base)
        self.assertTrue(failed)
        self.assertIn("overwrite", lines[-1])

    def test_different_descriptor_and_period(self):
        new = self.copy()
        (new / "bos.bin").write_bytes(b"changed")
        info = recorded.about(new)
        info["status"]["period_ms"] = 500
        (new / "device.json").write_text(json.dumps(info))
        report = self.report()
        self.assertIn("USB descriptors: different", report)
        self.assertIn("1011 → 500 ms", report)
        self.assertIn("KEEP", report)

    def reaction(self, folder, answer):
        # Synthetic answers to the same write, using the settings in `highflow-1017`. No device I/O.
        step = reactions.Step("steps", 1, 0, "feature", recorded.features(folder)[3], answer, 10, None, [])
        reactions.write(folder, [step], "test", "2026-12-23")

    def test_contradiction_is_advisory(self):
        self.reaction(self.first, "ok")
        self.reaction(self.current / FIRST.name, "ok")
        self.reaction(self.copy(), "refused")
        self.assertIn("KEEP + INVESTIGATE", self.report())
        self.assertIn("conflicting answers", self.report())

    def test_settings_from_one_meter_and_readings_from_another_are_covered(self):
        for parent in (self.base, self.current):
            shutil.copytree(SECOND, parent / SECOND.name)
        new = self.copy(3)
        shutil.copyfile(SECOND / "status.jsonl", new / "status.jsonl")
        self.assertIn("SKIP", self.report())
        report, failed = compare.compare(new, self.base, independent=True)
        self.assertFalse(failed)
        self.assertIn("CORROBORATE", report[-1])
        # A synthetic sample in the gap between the two ranges adds coverage.
        stream = recorded.statuses(new)
        with (new / "status.jsonl").open("w") as out:
            for t, data in stream:
                frame = bytearray(data)
                frame[81:83] = (1000).to_bytes(2, "big")
                print(json.dumps([t, frame.hex()]), file=out)
        self.assertIn("Flow range", self.report())

    def test_masked_bytes_and_dependent_checksum_are_incidental(self):
        new = self.copy()
        info = recorded.about(new)
        info["changed"] = [{"report": [3, 3], "why": "name", "offset": 10, "length": 1}]
        (new / "device.json").write_text(json.dumps(info))
        data = bytearray(recorded.features(new)[3])
        data[10] ^= 1
        (new / "feature-03.bin").write_bytes(sealed(data))
        self.assertIn("SKIP", self.report())

    def test_new_report_layout_needs_investigation(self):
        new = self.copy()
        info = recorded.about(new)
        info["reports"]["1"].append([3, 17, 42])
        (new / "device.json").write_text(json.dumps(info))
        self.assertIn("KEEP + INVESTIGATE", self.report())

    def test_octos_hardware_word_and_output_state(self):
        # Alter the hardware word and stopped output in a copy of `octo-1020`.
        source = recorded.FIXTURES / "octo-1020"
        shutil.copytree(source, self.base / source.name)
        new = shutil.copytree(source, self.current / "octo-1020-2")
        info = recorded.described(new) | {"format": 2, "unit": 2, "made_with": "test"}
        (new / "device.json").write_text(json.dumps(info))
        frames = recorded.statuses(new)
        with (new / "status.jsonl").open("w") as out:
            for t, data in frames:
                frame = bytearray(data)
                frame[8] ^= 1
                frame[0xb1 + 8:0xb1 + 10] = (20).to_bytes(2, "big")
                print(json.dumps([t, frame.hex()]), file=out)
        report = compare.compare(new, self.base)[0][-1]
        self.assertIn("hardware revision", report)
        self.assertIn("sensor or output state", report)

    def test_markdown_summary_of_mixed_batch(self):
        self.copy()
        shutil.copytree(recorded.FIXTURES / "d5next-1027", self.current / "d5next-1027")
        lines, blocked = compare.changes(self.base, self.current, markdown=True)
        report = "\n".join(lines)
        self.assertTrue(blocked)
        for text in ("1 BLOCK", "1 KEEP", "exact duplicate", "new model", "Additional reports: none"):
            self.assertIn(text, report)
        self.assertNotIn("10000-00001", report)
        self.assertNotIn("CPU Core", report)

    def test_new_firmware_and_layout_need_review(self):
        folder = self.copy(1, 1018)
        info = recorded.about(folder)
        info["reports"]["1"].append([3, 17, 42])
        (folder / "device.json").write_text(json.dumps(info))
        self.assertIn("KEEP + INVESTIGATE", self.report())
