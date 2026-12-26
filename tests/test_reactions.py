"""A recorded device answers recorded writes. `tests/vectors/reactions/` holds a made-up OCTO with every kind of line."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from devices.octo.reports import SAVE_REPORT, sealed, u16
from virtual_devices import reactions, recorded
from virtual_devices.check import check, report, virtual_device
from virtual_devices.clock import ManualClock
from virtual_devices.descriptors import HANG, OK, STALL
from virtual_devices.families import FEATURE, OUTPUT
from virtual_devices.models import create
from virtual_devices.playback import RecordedDevice
from tests.recording import Recording, edited

VECTORS = Path(__file__).parent / "vectors/reactions"
FOLDER = VECTORS / "octo-1099"
UPTIME = slice(0x14, 0x18)
PERIOD = 1010


def vectors():
    """The steps with whole reports, as the program that recorded them holds them."""
    return [reactions.Step(**row | {"data": bytes.fromhex(row["data"]), "read": row["read"] and bytes.fromhex(row["read"]),
                                    "status": [(ms, bytes.fromhex(data)) for ms, data in row["status"]]})
            for row in json.loads((VECTORS / "steps.json").read_text())]


class Vectors(unittest.TestCase):
    def test_the_lines_and_the_whole_reports_are_the_same_steps(self):
        head, steps = reactions.read(FOLDER)
        self.assertEqual(steps, vectors())
        with tempfile.TemporaryDirectory() as root:
            copy = Path(root) / FOLDER.name
            shutil.copytree(FOLDER, copy)
            reactions.write(copy, vectors(), head["collector"], head["recorded"])
            written, wanted = ([json.loads(line) for line in (folder / "reactions.jsonl").read_text().splitlines()]
                               for folder in (copy, FOLDER))
        self.assertEqual(written, wanted)

    def test_every_kind_of_line_is_there_and_plays(self):
        lines = [json.loads(line) for line in (FOLDER / "reactions.jsonl").read_text().splitlines()][1:]
        self.assertEqual({line["write"]["kind"] for line in lines}, {"feature", "output", "bulk"})
        self.assertEqual({line["answer"] for line in lines}, {"ok", "refused", "none"})
        self.assertEqual({line["read"] if isinstance(line["read"], str) else "runs" for line in lines}, {"same", "none", "runs"})
        self.assertTrue(any("data" in line["write"] and line["write"]["kind"] == "feature" for line in lines))
        self.assertTrue(any(line["write"].get("runs") == [] for line in lines))
        self.assertTrue(any(line["status"] == [] for line in lines))
        self.assertTrue(any([] in [what for _, what in line["status"]] for line in lines))
        done = check(FOLDER)
        self.assertEqual((done["reactions"], done["read backs"]), (len(lines), sum(line["read"] != "none" for line in lines)))

    def test_the_check_notices_what_the_device_would_not_do(self):
        lines = (FOLDER / "reactions.jsonl").read_text().splitlines()
        def changed(number, **new):
            return [*lines[:number], json.dumps(json.loads(lines[number]) | new), *lines[number + 1:]]
        with tempfile.TemporaryDirectory() as root:
            copy = Path(root) / FOLDER.name
            shutil.copytree(FOLDER, copy)
            for wrong, problem in ((changed(2, step=3), "not numbered"), (changed(2, at=1000), "after the next write"),
                                   (changed(8, read="same"), "reads back a packet"),
                                   (changed(1, status=[[200, "01"]]), "another length")):
                (copy / "reactions.jsonl").write_text("\n".join(wrong) + "\n")
                with self.assertRaisesRegex(ValueError, problem):
                    check(copy)


class Played(unittest.TestCase):
    def setUp(self):
        self.steps = {(step.test, step.step): step for step in vectors()}
        self.own = recorded.features(FOLDER)[3]
        self.stream = [data for _, data in recorded.statuses(FOLDER)]
        playing = virtual_device(FOLDER)
        self.device, self.clock = playing.__enter__()
        self.addCleanup(playing.__exit__, None, None, None)
        self.clock.advance(2 * PERIOD)
        self.received()

    def write(self, step):
        data = step.data if isinstance(step, reactions.Step) else step
        kind = step.kind if isinstance(step, reactions.Step) else "feature"
        if kind == "bulk":
            return self.device.bulk_out(2, data)
        return report(self.device, FEATURE if kind == "feature" else OUTPUT, data[0], len(data), data)

    def settings(self):
        return report(self.device, FEATURE, 3, 1631).data

    def received(self):
        got = []
        while reply := self.device.interrupt_in(0x83, 4096):
            got.append(self.bare(reply.data))
        return got

    def bare(self, data):
        return data[:0x14] + data[0x18:]

    def assertFollows(self, step, since=0):
        """The recorded reports come at their times, `since` ms after the write."""
        for ms, data in step.status:
            self.clock.advance(ms - since - 1)
            self.assertEqual(self.received(), [])
            self.clock.advance(1)
            self.assertEqual(self.received(), [self.bare(data)], ms)
            since = ms

    def test_a_recorded_write_has_the_recorded_answer_and_reports_and_the_last_one_stays(self):
        step = self.steps["range", 1]
        reply = self.write(step)
        self.assertEqual((reply.kind, reply.delay_ms), (OK, step.took))
        self.assertEqual(self.settings(), step.read)
        self.assertNotEqual(step.read, step.data)
        self.assertFollows(step)
        uptimes = []
        for _ in range(5):
            self.clock.advance(PERIOD)
            data = self.device.interrupt_in(0x83, 4096).data
            self.assertEqual(self.bare(data), self.bare(step.status[-1][1]))
            uptimes.append(int.from_bytes(data[UPTIME], "big"))
        self.assertTrue(all(new - old in (10, 11) for old, new in zip(uptimes, uptimes[1:])))

    def test_refused_and_unanswered_writes(self):
        refused, silent = self.steps["range", 2], self.steps["range", 3]
        reply = self.write(refused)
        self.assertEqual((reply.kind, reply.delay_ms, self.settings()), (STALL, refused.took, refused.read))
        self.assertEqual(self.write(silent).kind, HANG)
        self.assertEqual(self.settings(), silent.data)

    def test_the_state_a_write_starts_from_picks_the_reaction(self):
        up, down = self.steps["steps", 3], self.steps["jumps", 1]
        self.assertEqual(up.data, down.data)
        self.assertNotEqual(up.status, down.status)
        for step in (self.steps["steps", 2], self.steps["steps", 5], down):
            self.write(step)
            self.clock.advance(5000)
            self.received()
        self.write(self.steps["steps", 5])
        self.write(self.steps["steps", 4])
        self.clock.advance(5000)
        self.received()
        self.write(self.steps["steps", 5])
        self.write(up)
        self.assertFollows(down)

    def test_a_packet_sent_again_and_again_lets_the_reaction_go_on(self):
        self.write(self.steps["steps", 2])
        step, since = self.steps["steps", 3], 0
        self.write(step)
        for ms, data in step.status:
            self.clock.advance(ms - 100 - since)
            self.assertEqual(self.write(step).delay_ms, step.took)
            self.clock.advance(100)
            self.assertEqual(self.received(), [self.bare(data)])
            since = ms

    def test_a_save_from_another_state_changes_no_reading(self):
        step = self.steps["range", 1]
        self.write(step)
        self.clock.advance(5000)
        self.received()
        self.assertEqual(self.write(self.steps["store", 2]).kind, OK)
        self.clock.advance(PERIOD)
        last = bytearray(step.status[-1][1])
        last[0x0F:0x11] = step.read[-2:]
        self.assertEqual(self.received()[-1], self.bare(bytes(last)))
        self.device.restart()
        self.assertEqual(self.settings(), step.read)

    def test_the_folders_own_settings_bring_the_recorded_stream_back(self):
        step, back = self.steps["drives", 1], self.steps["restore", 1]
        self.write(step)
        self.clock.advance(10_000)
        self.received()
        self.write(back)
        found = [s for s in self.steps.values() if s.data == back.data]
        self.assertGreater(len(found), 1)
        self.clock.advance(max(s.status[-1][0] for s in found) + PERIOD)
        self.received()
        self.clock.advance(4 * PERIOD)
        # The queue of the device holds two reports, as on a USB bus nobody reads.
        self.assertIn(self.received()[-1], [self.bare(data) for data in self.stream])

    def test_a_write_nobody_recorded_is_stored_and_the_status_does_not_react(self):
        new = edited(self.own, (0x5B, 4321))
        self.assertEqual(self.write(new).kind, OK)
        self.assertEqual(self.settings(), new)
        for data in (self.stream[2:] + self.stream)[:4]:
            self.clock.advance(PERIOD)
            self.assertEqual(self.received(), [self.bare(data)])
        packet = sealed(b"\x04" + (2550).to_bytes(2, "big") + b"\x7f\xff" * 15 + bytes(18))
        self.assertEqual(self.device.bulk_out(2, packet).kind, OK)
        self.assertEqual(u16(self.device.status_report(), 0x45), 2550)

    def test_what_was_recorded_with_other_settings_plays_no_test_reading(self):
        def goes_on(first):
            for data in (self.stream[first:] + self.stream)[:3]:
                self.clock.advance(PERIOD)
                self.assertEqual(self.received(), [self.bare(data)])

        neutral = self.steps["override", 2]
        self.assertEqual(self.write(edited(self.own, (0x5B, 4321))).kind, OK)
        self.assertEqual(self.write(neutral).kind, OK)
        goes_on(2)
        self.assertEqual(self.write(self.own).kind, OK)
        goes_on(1)

    def test_a_write_without_reports_ends_the_reaction_before_it(self):
        step, back = self.steps["range", 3], self.steps["store", 1]
        next(s for s in self.device.model["reactions"] if s == back).status.clear()
        self.write(step)
        self.clock.advance(100)
        self.assertEqual(self.write(back).delay_ms, back.took)
        for _ in range(4):
            self.clock.advance(PERIOD)
            self.assertIn(self.received()[-1], [self.bare(data) for data in self.stream])

    def test_the_status_shows_the_checksum_of_saved_settings(self):
        def shown():
            self.clock.advance(PERIOD)
            return self.received()[-1][0x0F:0x11]

        step, saves = self.steps["drives", 1], (self.steps["store", 2], self.steps["name", 4])
        self.assertEqual(shown(), self.own[-2:])
        for save in saves:
            for data in (step, edited(self.own, (0x5B, 4321))):
                self.write(data)
                self.assertNotEqual(shown(), self.settings()[-2:])
                self.assertEqual(self.write(save).kind, OK)
                self.assertEqual(shown(), self.settings()[-2:])
                self.device.restart()
                self.assertEqual(shown(), self.settings()[-2:])
        self.write(self.own)
        self.write(saves[0])
        self.assertEqual(shown(), self.own[-2:])

    def test_a_restart_forgets_unsaved_reactions(self):
        self.write(self.steps["drives", 1])
        self.clock.advance(300)
        self.received()
        self.device.restart()
        self.assertEqual(self.settings(), self.own)
        self.clock.advance(PERIOD)
        self.assertEqual(self.received(), [self.bare(self.stream[0])])
        self.clock.advance(PERIOD)
        self.assertEqual(self.received(), [self.bare(self.stream[1])])


class Asked(unittest.TestCase):
    def test_a_status_that_is_asked_for_reacts_too(self):
        clock = ManualClock()
        device = create(clock, "aquastream_xt")
        self.addCleanup(device.close)
        recording = Recording(device, clock, "aquastream_xt")
        recording.listen(5000)
        own = recording.features[6]
        recording.write("steps", edited(own, (0x1B, [200])), 4000)
        recording.write("restore", own, 3000)
        with tempfile.TemporaryDirectory() as root:
            done = check(recording.save(Path(root)))
        self.assertEqual((done["reactions"], done["reaction reports"]), (2, 9))


class LaterRun(unittest.TestCase):
    """The owner of an OCTO 1021 changes a setting, saves it and adds tests to the recording made before. The status shows
    the checksum of the settings saved last."""

    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root, self.clock = Path(root.name), ManualClock()
        with mock.patch.object(recorded, "find", return_value=None):
            device = create(self.clock, "octo", firmware=1021)
        self.addCleanup(device.close)
        self.recording = Recording(device, self.clock, "octo")
        self.recording.listen(5000)
        self.own, self.names = self.recording.features[3], self.recording.features[8]
        self.now, self.tested = edited(self.own, (0x5B, 4321)), edited(self.own, (0x5B, 1234))
        self.run_of((self.now, 3000), (SAVE_REPORT, 3000))

    def run_of(self, *writes):
        self.recording.steps, self.recording.began = [], self.clock.now_ms()
        for data, ms in writes:
            self.recording.write("steps", data, ms, "output" if data == SAVE_REPORT else "feature")
        return self.recording.steps

    def test_the_run_plays_back(self):
        self.run_of((self.tested, 3000), (self.now, 3000), (SAVE_REPORT, 3000))
        self.assertEqual(check(self.recording.save(self.root))["reactions"], 3)

    def test_two_writes_between_two_reports_play_back(self):
        steps = self.run_of((self.now, 3000), (SAVE_REPORT, 1500), (self.tested, 200), (self.now, 100), (self.names, 3000))
        self.assertEqual([bool(step.status) for step in steps], [True, True, False, False, True])
        self.assertEqual(steps[-1].status[0][1][0x0F:0x11], self.tested[-2:])
        self.assertEqual(check(self.recording.save(self.root))["reactions"], 5)

    def test_a_wrong_checksum_in_the_run_and_any_other_byte_after_it_are_noticed(self):
        steps = self.run_of((self.tested, 3000), (self.now, 3000), (SAVE_REPORT, 3000))
        folder = self.recording.save(self.root)
        read = RecordedDevice._read

        def wrong(device, status):
            read(device, status)
            status[0x11] ^= device.memory.settings == self.own and bool(device.shown)

        with mock.patch.object(RecordedDevice, "_read", wrong), \
                self.assertRaisesRegex(ValueError, "^after the last reaction: the virtual device sends another status report$"):
            check(folder)
        ms, data = steps[-1].status[-1]
        steps[-1].status[-1] = ms, data[:0x0F] + self.tested[-2:] + data[0x11:]
        reactions.write(folder, steps, "0.6.0", "2026-12-23")
        with self.assertRaisesRegex(ValueError, "reaction steps 3: the virtual device sends another status report"):
            check(folder)


if __name__ == "__main__":
    unittest.main()
