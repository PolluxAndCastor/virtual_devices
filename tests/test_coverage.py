"""Catalogue checks using the public meter recordings `highflow-1017` and `highflow-1017-2` and synthetic edits."""

import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.recording import Recording
from virtual_devices import coverage, recorded
from virtual_devices.__main__ import main
from virtual_devices.clock import ManualClock
from virtual_devices.evidence import catalogue
from virtual_devices.models import create


class Catalogue(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.meter = self.copy("highflow-1017")

    def copy(self, name):
        return shutil.copytree(recorded.FIXTURES / name, self.root / name)

    def test_unseen_models_and_disjoint_ranges(self):
        one = coverage.generate(self.root)
        self.assertIn("First recording", one)
        self.assertIn("external temperature probe", one)
        self.assertNotIn("50 to 150 l/h", one)
        self.copy("highflow-1017-2")
        both = coverage.generate(self.root)
        self.assertIn("50 to 150 l/h", both)
        self.assertIn("178.7–179 l/h", both)
        self.assertIn("32.7–32.8 l/h", both)
        self.assertNotIn("32.7–179", both)
        self.assertIn("-1.40 °C", both)

    def test_filled_gaps_disappear_and_private_text_stays_out(self):
        self.copy("highflow-1017-2")
        frames = recorded.statuses(self.meter)
        with (self.meter / "status.jsonl").open("w") as out:
            for at, frame in frames:
                data = bytearray(frame)
                data[81:83] = (800).to_bytes(2, "big")
                data[87:89] = (2400).to_bytes(2, "big")
                print(json.dumps([at, data.hex()]), file=out)
        (self.meter / "pages.jsonl").write_text('{"page":"Private Label"}\n')
        (self.meter / "settings.jsonl").write_text('{"label":"Private Label"}\n')
        (self.meter / "session.json").write_text('{"comment":"Private Label"}')
        text = coverage.generate(self.root)
        for item in ("Private Label", "10000-00001", "external temperature probe", "50 to 150 l/h",
                     "Windows software pages"):
            self.assertNotIn(item, text)
        self.assertIn("External probe — 24 °C", text)

    def test_a_polled_status_and_a_save_command_are_not_missing(self):
        clock = ManualClock()
        device = create(clock, "aquastream_xt")
        self.addCleanup(device.close)
        recording = Recording(device, clock, "aquastream_xt")
        recording.listen(3000)
        folder = recording.save(self.root)
        self.assertEqual(catalogue(self.root)[folder.name].missing, set())
        (folder / "feature-06.bin").unlink()
        self.assertEqual(catalogue(self.root)[folder.name].missing, {6})

    def test_nobody_is_asked_for_a_report_that_was_left_out_as_private(self):
        folder = self.copy("aquaero6-2104")
        self.assertEqual(catalogue(self.root)[folder.name].missing, set())
        self.assertNotIn("Missing feature", coverage.generate(self.root).replace("Missing features are", ""))
        path = folder / "device.json"
        path.write_text(path.read_text().replace('"feature 0x08","why":"picture"', '"feature 0x08","why":"not answered"'))
        self.assertEqual(catalogue(self.root)[folder.name].missing, {8})
        self.assertIn("Missing features 0x08", coverage.generate(self.root))

    def test_manual_dump_separate_and_unknown_fields_open(self):
        self.copy("vision-1018")
        self.assertIn("Readings remain **open**", coverage.generate(self.root))
        self.assertNotIn("Earlier OCTO", coverage.generate(self.root))
        self.copy("octo-1021")
        self.assertIn("Earlier OCTO evidence", coverage.generate(self.root))

    def test_readme_counts_change_together_with_their_alt_text(self):
        readme = (coverage.DOCUMENT.parent.parent / "README.md").read_text(encoding="utf-8")
        updated = coverage.refresh_badges(readme, 123, 456)
        self.assertIn("device profiles: 123](https://img.shields.io/badge/device%20profiles-123-", updated)
        self.assertIn("recorded units: 456](https://img.shields.io/badge/recorded%20units-456-", updated)
        self.assertEqual(coverage.refresh_badges(updated, 123, 456), updated)
        with self.assertRaises(ValueError):
            coverage.refresh_badges("", 1, 2)

    def test_write_verify_and_stale_detection(self):
        path = self.root / "catalogue.md"
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(coverage.run(check=True, path=path), 1)
            self.assertEqual(coverage.run(write=True, path=path), 0)
            self.assertEqual(coverage.run(check=True, path=path), 0)
            path.write_text("old")
            self.assertEqual(coverage.run(check=True, path=path), 1)
        self.assertEqual(path.read_text(), "old")

    def test_only_a_change_of_nothing_but_recordings_may_leave_the_catalogue_stale(self):
        def git(*args):
            subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                            "-c", "commit.gpgsign=false", *args], check=True, stdout=subprocess.DEVNULL)

        def commit(*names):
            for name in names:
                (self.root / name).parent.mkdir(parents=True, exist_ok=True)
                (self.root / name).write_text(name)
            git("add", "--all")
            git("commit", "-q", "-m", "one")

        def checked(**more):
            with contextlib.redirect_stdout(io.StringIO()) as out:
                return coverage.run(check=True, path=self.root / "docs/coverage.md", **more), out.getvalue()

        git("init", "-q")
        commit("docs/coverage.md", "virtual_devices/old.py")
        commit("fixtures/octo-1021-2/status.jsonl", "setups/octo-1021-2.json")
        code, text = checked(since="HEAD^1")
        self.assertEqual(code, 0)
        self.assertIn("Notice for the maintainer", text)
        self.assertIn("Look at the list of files before you merge", text)
        self.assertEqual(checked()[0], 1)
        commit("fixtures/octo-1021-3/status.jsonl", "docs/coverage.md", "docs/other.md")
        self.assertEqual(checked(since="HEAD^1")[0], 1)
        git("mv", "virtual_devices/old.py", "fixtures/old.py")
        commit()
        self.assertEqual(checked(since="HEAD^1")[0], 1, "a file that leaves another folder is another change")
        with self.assertRaises(ValueError):
            coverage.run(since="HEAD^1")

    def test_command_is_deterministic_and_separates_reactions_from_controls(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["coverage"]), 0)
        self.assertEqual(out.getvalue(), coverage.generate())
        self.assertIn("Only separate reaction files", out.getvalue())
        self.assertNotIn("10000-00001", out.getvalue())
