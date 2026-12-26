import fcntl
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from bench import octo_bench as b
from virtual_octo import fixture
from virtual_octo.memory import Flash, Memory


class BenchTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(b.time, "sleep"))
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        run = self.run_bench = b.Bench(SimpleNamespace(cmd="run", out=root, tests=[]))
        run.dir = root / "test-run"
        run.base_dir = run.dir / "baseline"
        run.base_dir.mkdir(parents=True)
        run.test_name = "b1"
        run.log = Mock()
        ram = self.ram = Memory(Flash.from_dump())
        ram.power_on(0)
        run.base_s = run.exp_s = ram.settings
        run.base_n = run.exp_n = ram.names
        self.status = bytearray(fixture("input-01.bin"))
        run.band = b.make_band(ram.settings, [b.words(self.status)])
        run.meta = {"settings_sha256": b.sha(ram.settings), "names_sha256": b.sha(ram.names)}
        dev = self.dev = run.dev = Mock(spec=b.Octo, wrote=False)
        dev.settings.side_effect = lambda: ram.settings
        dev.names.side_effect = lambda: ram.names
        dev.status.side_effect = self.read_status
        dev.set_feature.side_effect = self.set_feature
        dev.write_output.side_effect = lambda data: ram.save(data, 0)

    def read_status(self, **kwargs):
        self.ram.tick(1000)
        seconds = b.u32(self.status, b.S_UPTIME) + 1
        self.status[b.S_UPTIME:b.S_UPTIME + 4] = seconds.to_bytes(4, "big")
        self.status[b.S_SAVED:b.S_SAVED + 2] = b.be16(self.ram.saved_checksum(1000))
        return bytes(self.status)

    def set_feature(self, data, **kwargs):
        self.dev.wrote = True
        write = {3: self.ram.write_settings, 8: self.ram.write_names}[data[0]]
        self.assertTrue(write(data, 0))
        return 1

    def change_preset(self):
        run = self.run_bench
        new = b.edits_settings(run.base_s, b.preset(100))
        run.write_settings(new, b.test_fields(run.test_name), 0, {})

    def test_writer_respects_coldplate_lock_and_reader_is_read_only(self):
        path = self.run_bench.dir / "node"
        with path.open("wb") as fp:
            fcntl.flock(fp, fcntl.LOCK_EX)
            with self.assertRaises(b.Refused):
                b.Octo(path, None, writing=True)
            reader = b.Octo(path, None, writing=False)
            self.addCleanup(reader.close)
            self.assertEqual(fcntl.fcntl(reader.fd, fcntl.F_GETFL) & os.O_ACCMODE, os.O_RDONLY)

    def test_preflight_abort_does_not_undo_or_save_someone_elses_edit(self):
        self.ram.write_settings(b.edits_settings(self.ram.settings, b.preset(300)), 0)
        self.assertFalse(self.run_bench.restore("abort")["ok"])
        self.dev.set_feature.assert_not_called()
        self.dev.write_output.assert_not_called()

    def test_restore_puts_back_only_bytes_attempted_and_does_not_save_foreign_data(self):
        run = self.run_bench
        self.change_preset()
        other = {b.ch_field(b.TEST_FAN, 0x14): b.be16(2900)}
        self.ram.write_settings(b.edits_settings(self.ram.settings, other), 0)
        self.assertTrue(run.restore("abort")["unsaved"])
        self.assertEqual(self.ram.settings, b.edits_settings(run.base_s, other))
        self.dev.write_output.assert_not_called()

    def test_completed_names_test_cannot_overwrite_a_later_rename(self):
        run = self.run_bench
        run.test_name = "b20"
        run.write_names(b.edits_names(run.base_n, b.TEST_FAN, b"Test"), {})
        self.assertTrue(run.restore("names")["ok"])
        self.assertFalse(run.touch_n)
        run.test_name = "b2"
        self.change_preset()
        name = b.edits_names(run.base_n, b.TEST_FAN, b"Other")
        self.ram.write_names(name, 0)
        self.assertTrue(run.restore("preset")["unsaved"])
        self.assertEqual(self.ram.names, name)
        self.assertEqual(self.ram.settings, run.base_s)
        self.dev.write_output.assert_called_once_with(b.SAVE)

    def test_resume_a_names_write_even_if_the_slot_was_put_back_before_the_crash(self):
        run = self.run_bench
        run.test_name = "b20"
        run.write_names(b.edits_names(run.base_n, b.TEST_FAN, b"Test"), {})
        self.ram.write_names(run.base_n, 0)
        self.assertFalse(self.ram.flash.names_valid)
        run.args.cmd = "restore"
        self.dev.wrote = False
        path = run.dir / "touched.json"
        run.load_touched(path)
        self.assertTrue(run.restore("after a crash")["ok"])
        self.assertTrue(self.ram.flash.names_valid)
        with self.assertRaises(b.Refused):
            run.load_touched(path)

    def test_old_journal_cannot_restore_an_unrelated_output_8_field(self):
        run = self.run_bench
        path = run.dir / "touched.json"
        (run.dir / "b20").mkdir()
        (run.dir / "b20" / "report.json").write_text(json.dumps({"restore": {"ok": True}}))
        path.write_text(json.dumps({"baseline": str(run.base_dir), "settings": sorted(b.OUT8),
                                   "alarm_mask": 0, "names_slot7": True, "tests": ["b20", "b2"]}))
        run.load_touched(path)
        self.assertFalse(run.touch_n)
        self.assertEqual(run.touched_tests, ["b2"])
        self.assertEqual(run.touch_s - b.SETTINGS_CRC, b.test_fields("b2"))

    def test_profile_change_prevents_restoring_into_a_different_profile(self):
        self.change_preset()
        changed = bytes([self.ram.settings[b.PROFILE] ^ 1])
        self.dev.settings.side_effect = None
        self.dev.settings.return_value = b.edits_settings(self.ram.settings, {b.PROFILE: changed})
        self.assertIn("profile", self.run_bench.restore("abort")["refused"])
        self.dev.set_feature.assert_called_once()
        self.dev.write_output.assert_not_called()

    def test_clean_manual_restore_sends_no_save(self):
        run = self.run_bench
        run.args.cmd = "restore"
        run.touch_tests(["b1"])
        self.assertTrue(run.restore("manual")["nothing_written"])
        self.dev.set_feature.assert_not_called()
        self.dev.write_output.assert_not_called()

    def test_bad_settings_checksum_cannot_be_resealed_by_a_restore(self):
        self.change_preset()
        self.dev.settings.side_effect = None
        report = self.ram.settings
        self.dev.settings.return_value = report[:-1] + bytes([report[-1] ^ 1])
        self.dev.rawinfo.return_value = (3, b.VENDOR, b.PRODUCT)
        self.assertFalse(self.run_bench.restore("abort")["ok"])
        self.dev.set_feature.assert_called_once()
        self.dev.write_output.assert_not_called()

    def test_restore_stops_the_run_if_an_alarm_does_not_clear(self):
        self.change_preset()
        self.status[b.S_ALARMS_NOW:b.S_ALARMS_NOW + 2] = b.be16(b.BIT_FAN8)
        result = self.run_bench.restore("alarm")
        self.assertFalse(result["status_settled"])
        self.assertFalse(result["ok"])
        self.dev.write_output.assert_called_once_with(b.SAVE)

    def test_each_planned_write_stays_inside_the_test_fields(self):
        run = self.run_bench
        for name in b.QUESTIONS:
            for step in b.test_steps(name, run.base_s, 3300):
                if step["kind"] == "settings":
                    report = b.edits_settings(run.base_s, step["edits"])
                    b.guard_settings(report, run.base_s, b.test_fields(name), b.test_alarm_mask(name))
                    self.assertTrue(all(report[i] == run.base_s[i] for i in b.NEVER))
        self.assertFalse(set(b.ALL) & {"b4", "b5", "b6", "b12", "b17", "b17-flow", "b18", "b19"})
