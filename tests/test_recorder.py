import contextlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest import mock

from devices.octo import fixture
from devices.octo.reports import SAVE_REPORT, checksum_ok, sealed
from recorder import Stop, __main__ as command, session
from recorder.bridge import Bridge, Source
from recorder.pack import check, pack, texts
from recorder.read import read
from recorder.rehearsal import VirtualUsb
from recorder.session import earlier, offers
from recorder.usbfs import Found, Usb, reports
from recorder.walk import Walker, controls, difference
from virtual_devices import recorded
from virtual_devices.descriptors import string_descriptor
from virtual_devices.models import CATALOG, profile
from virtual_devices.recorded import FIXTURES

OCTO = Found(Path("/nowhere"), 0xF011, "OCTO", Path("/nowhere"))


def setup(request_type, request, value, index, length):
    return struct.pack("<BBHHH", request_type, request, value, index, length)


class BridgeTest(unittest.TestCase):
    def setUp(self):
        self.usb = VirtualUsb("octo", 7)
        self.addCleanup(self.usb.close)
        self.bridge = Bridge(Source(self.usb))
        self.addCleanup(self.bridge.close)

    def test_nothing_the_guest_writes_reaches_the_device(self):
        before = self.usb.read(0xA1, 1, 0x303, 1, 1631), self.usb.read(0xA1, 1, 0x308, 1, 1013)
        settings, names = bytearray(before[0]), bytearray(before[1])
        settings[88] ^= 1
        names[10] ^= 1
        for request, data in (
            (setup(0x21, 9, 0x303, 1, 1631), sealed(bytes(settings))),
            (setup(0x21, 9, 0x308, 1, 1013), sealed(bytes(names))),
            (setup(0x21, 9, 0x202, 1, 11), SAVE_REPORT),
            (setup(0x21, 9, 0x302, 1, 11), SAVE_REPORT),
            (setup(0x21, 9, 0x205, 1, 64), bytes(64)),
            (setup(0x21, 10, 0, 1, 0), b""),
            (setup(0x40, 7, 0, 7, 4), b"abcd"),
            (setup(0x00, 9, 1, 0, 0), b""),
        ):
            self.assertEqual(self.bridge.control(request, data).kind, "ok")
        for data in (b"\xc8\x64", b"\x04" + bytes(50), b"\x0a" + bytes(80)):
            self.assertEqual(self.bridge.bulk_out(2, data).kind, "ok")
        self.bridge.reset()
        self.assertEqual(self.usb.written, [])
        self.assertEqual((self.usb.read(0xA1, 1, 0x303, 1, 1631), self.usb.read(0xA1, 1, 0x308, 1, 1013)), before)

    def test_the_guest_reads_its_own_change_until_it_is_forgotten(self):
        ask = setup(0xA1, 1, 0x303, 1, 1631)
        before = self.bridge.control(ask).data
        after = bytearray(before)
        after[88] ^= 1
        after = sealed(bytes(after))
        self.bridge.control(setup(0x21, 9, 0x303, 1, 1631), after)
        self.assertEqual(self.bridge.control(ask).data, after)
        self.assertEqual(self.bridge.events[-1][1:], ("report", 3, after))
        self.bridge.restore()
        self.assertEqual(self.bridge.control(ask).data, before)

    def test_only_descriptors_and_listed_reports_are_read_from_the_device(self):
        asked, read = [], self.usb.read
        self.usb.read = lambda *args, **more: asked.append(args) or read(*args, **more)
        self.assertEqual(self.bridge.control(setup(0xC0, 7, 0, 7, 178)).data[:2], b"\x0a\0")
        for request in (setup(0xC0, 0x40, 0, 7, 8), setup(0xC0, 0x40, 0, 0, 8), setup(0xA1, 9, 0x303, 1, 8), setup(0xA1, 1, 0x377, 1, 8),
                        setup(0xA1, 1, 0x303, 0, 8), setup(0xA2, 1, 0x303, 1, 8), setup(0x80, 11, 0, 0, 1)):
            self.assertEqual(self.bridge.control(request).kind, "stall")
        for value, index, length in ((0x100, 0, 18), (0x200, 0, 9), (0x303, 0x409, 255), (0x2200, 1, 60), (0xF00, 0, 5)):
            self.assertGreater(len(self.bridge.control(setup(0x81 if value == 0x2200 else 0x80, 6, value, index, length)).data), 4)
        for value in (0x377, 0x7F00, 0x201):
            self.assertEqual(self.bridge.control(setup(0x80, 6, value, 0, 9)).kind, "stall")
        self.assertEqual(asked, [])
        self.assertEqual(len(self.bridge.control(setup(0xA1, 1, 0x101, 1, 8)).data), 8)
        self.assertEqual(asked, [(0xA1, 1, 0x101, 1, 327)])

    def test_status_reaches_the_guest_whole(self):
        self.bridge.run()
        for _ in range(60):
            if self.bridge.waiting.get(0x83):
                break
            self.bridge._stop.wait(0.05)
        with self.bridge.lock:
            data = b""
            while (reply := self.bridge.interrupt_in(0x83, 64)) and reply.data:
                data += reply.data
        self.assertEqual((len(data), data[0]), (327, 1))


class UsbTest(unittest.TestCase):
    def test_the_usb_layer_refuses_to_write(self):
        usb = Usb.__new__(Usb)
        with self.assertRaises(PermissionError):
            usb.read(0x21, 9, 0x303, 1, 0)
        with self.assertRaises(PermissionError):
            usb.receive(0x02, 64)

    def test_report_sizes_come_from_the_descriptor(self):
        self.assertEqual(reports(fixture("hid-report-descriptor-hidraw5.bin")),
                         {(1, 1): 327, (2, 2): 11, (3, 3): 1631, (3, 8): 1013})


def record(folder, key="octo", number=7, firmware=None, seconds=0.3):
    """Read a virtual device into a private folder, as the recorder reads a real one."""
    with VirtualUsb(key, number, firmware) as usb:
        model = getattr(usb.model, "model", {"pid": 0xF011, "name": "OCTO"})
        read(Source(usb), Found(Path("/nowhere"), model["pid"], model["name"], Path("/nowhere")), folder, seconds)
        return usb.written


class PackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.first = Path(folder.name)
        record(cls.first / "raw")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.raw, self.out = self.root / "raw", self.root / "out"
        shutil.copytree(self.first / "raw", self.raw)

    def about(self, folder):
        return json.loads((folder / "device.json").read_text())

    def names(self, *texts, place=None):
        path = (place or self.raw) / "feature-08.bin"
        names = bytearray(path.read_bytes())
        for number, text in enumerate(texts):
            names[3 + 24 * number:27 + 24 * number] = text.ljust(24, b"\0")
        path.write_bytes(sealed(bytes(names)))

    def test_a_recording_plays_back_without_the_serial_and_the_names(self):
        self.names(b"Rad of Zo\xc3\xab", b"", b"Pump")
        base = (self.raw / "feature-03.bin").read_bytes()
        old, new = base[88:90].hex(), "0064"
        (self.raw / "walk.json").write_text(json.dumps({
            "software": "X.96", "save_kind": "output", "opening": [], "commands": {}, "corrections": {}, "skipped": [],
            "pages": [{"name": "Fans", "of": "Rad of Zo\u00eb", "rows": [["text", "10000-00007", 1, 2, 3, 4], ["text", "Pump", 1, 2, 3, 4]]}],
            "dialogs": [],
            "controls": [{"page": "Fans", "of": "Rad of Zo\u00eb", "kind": "text", "section": "Fan setup", "label": "Name",
                          "from": "Rad of Zo\u00eb", "steps": [
                              {"to": "Test", "bytes": {"8": [[7, b"of Zo\xc3\xab".hex(), b"st\0\0\0\0\0".hex()]]}},
                              {"to": "100", "bytes": {"3": [[88, old, new]]}}]}]}))
        made = pack(self.raw, self.out)
        self.assertEqual(made.name, "octo-1021")
        done = check(made)
        self.assertEqual((done["feature reports"], done["writes"]), (2, 2 + 1 + 4), "the walk's, the save command, four kinds of packet")
        names = (made / "feature-08.bin").read_bytes()
        self.assertEqual([names[at:at + 24].rstrip(b"\0") for at in (3, 27, 51)], [b"Name1", b"", b"Name3"])
        self.assertTrue(checksum_ok(names))
        for path in made.iterdir():
            for private in (b"10000-00007", "10000-00007".encode("utf-16-le"), "Zo\u00eb".encode(), "of Zo\u00eb".encode().hex().encode()):
                self.assertNotIn(private, path.read_bytes(), path.name)
        self.assertIn('"Pump"', (made / "pages.jsonl").read_text(), "a usual word is nobody's name")
        self.assertTrue(all(status[3:7] == struct.pack(">HH", 10000, 1) for _, status in recorded.statuses(made)))

    def test_the_pages_lose_every_name_whole_with_and_without_the_names_report(self):
        names = "GPU", "GPU Smith", "Rad  of Zo\u00eb"
        self.names(*(text.encode() for text in names))
        items = [["item", " ".join(text.split()), 1, 2, 3, 4] for text in (*names, "Fan 8")]
        controls_ = [{"page": "Fans", "of": "GPU Smith", "kind": "text", "section": "", "label": "Name", "from": text, "steps": []}
                     for text in names]
        (self.raw / "walk.json").write_text(json.dumps({
            "pages": [{"name": "Fans", "rows": [["text", "Source: GPU Smith", 1, 2, 3, 4], *items]}], "dialogs": [], "controls": controls_}))
        for report in ("read", "refused"):
            with self.subTest(report):
                if report == "refused":
                    (self.raw / "feature-08.bin").unlink()
                    about = json.loads((self.raw / "read.json").read_text())
                    about["missing"].append({"what": "feature 0x08", "why": "the device refused it"})
                    (self.raw / "read.json").write_text(json.dumps(about))
                made = pack(self.raw, self.out)
                walked = (made / "pages.jsonl").read_text() + (made / "settings.jsonl").read_text()
                for private in ("GPU", "Smith", "Rad", "Zo\u00eb"):
                    self.assertNotIn(private, walked)
                self.assertIn("Source: Name2", walked)
                self.assertIn("Fan 8", walked)

    def test_every_model_with_a_status_is_recorded_and_played_back(self):
        """The models are simulated, some from reports of real ones. See docs/models.md."""
        keys = [key for key in CATALOG if profile(key)["status"]]
        with ThreadPoolExecutor(len(keys)) as pool:
            writes = dict(zip(keys, pool.map(lambda key: record(self.root / key, key, seconds=2.2), keys)))
        for key in keys:
            with self.subTest(key):
                self.assertEqual(writes[key], [], "the recorder only reads")
                model, made = profile(key), pack(self.root / key, self.out)
                about = self.about(made)
                self.assertGreater(check(made)["status reports"], 2)
                self.assertEqual((about["model"], about["firmware"], about["unit"]), (key, model["firmware"], 1))
                self.assertEqual(about["settings"], model["settings"][0] if model.get("settings") else None)
                self.assertEqual(about["status"]["kind"], "feature" if model.get("status_feature") else "input")
                self.assertEqual(about["serial_offset"], model.get("serial_offset", 3))

    def test_a_recorded_vision_gives_its_own_reports_and_says_what_it_refused(self):
        record(self.root / "vision", "vision", 7, 1018, 1.2)
        made = pack(self.root / "vision", self.out)
        about, first = self.about(made), FIXTURES / "vision-1018"
        self.assertEqual((about["interface"], about["status"]["id"]), (0, 1))
        self.assertAlmostEqual(about["status"]["period_ms"], 500, delta=25)
        self.assertEqual([gap["what"] for gap in about["missing"]], [f"feature 0x{id_:02x}" for id_ in (5, 7, 9, 10)])
        self.assertEqual((made / "feature-03.bin").read_bytes(), (first / "feature-03.bin").read_bytes())
        names = (made / "feature-08.bin").read_bytes()
        self.assertEqual(names[961:3089], bytes(2128), "the pictures behind the names")

    def test_a_display_picture_and_the_save_command_are_not_read(self):
        asked = []
        with VirtualUsb("highflow", 7, 1017) as usb:
            take = usb.read
            usb.read = lambda *args, **more: args[0] == 0xA1 and asked.append(args[2]) or take(*args, **more)
            source = Source(usb)
            source.map[1][3, 2] = 11
            about = read(source, Found(Path("/nowhere"), 0xF012, "high flow NEXT", Path("/nowhere")), self.root / "flow", 1.2)
        self.assertEqual(about["missing"], [{"what": "feature 0x02", "why": "save command"}, {"what": "feature 0x0c", "why": "picture"}])
        self.assertEqual(asked, [0x303, 0x303, 0x308, 0x308])
        self.assertFalse((self.root / "flow/feature-0c.bin").exists())

    def test_a_display_picture_an_older_recorder_kept_is_left_out(self):
        (self.raw / "feature-0c.bin").write_bytes(b"\x0c" + bytes(range(256)) * 4)
        made = pack(self.raw, self.out)
        self.assertFalse((made / "feature-0c.bin").exists())
        self.assertIn({"what": "feature 0x0c", "why": "picture"}, self.about(made)["missing"])

    def test_each_model_with_a_display_keeps_its_picture_private(self):
        def recorded_with_a_picture(key, id_, firmware):
            asked = []
            with VirtualUsb(key, 7, firmware) as usb:
                take, model = usb.read, profile(key)
                usb.read = lambda *args, **more: args[0] == 0xA1 and asked.append(args[2]) or take(*args, **more)
                source = Source(usb)
                for listed in source.map.values():
                    listed[3, id_] = 1028
                read(source, Found(Path("/nowhere"), model["pid"], model["name"], Path("/nowhere")), self.root / key, 1.2)
            return asked

        models = ("aquaero5", 8, None), ("aquaero6", 8, None), ("leakshield", 5, None), ("vision", 5, 1018)
        with ThreadPoolExecutor(len(models)) as pool:
            reads = list(pool.map(lambda model: recorded_with_a_picture(*model), models))
        for (key, id_, _), asked in zip(models, reads):
            raw, name, gap = self.root / key, f"feature-{id_:02x}.bin", {"what": f"feature 0x{id_:02x}", "why": "picture"}
            with self.subTest(key, step="read"):
                self.assertNotIn(0x300 | id_, asked)
                self.assertFalse((raw / name).exists())
                self.assertIn(gap, self.about(pack(raw, self.out))["missing"])
            with self.subTest(key, step="packed"):
                about = json.loads((raw / "read.json").read_text())
                about["missing"] = [entry for entry in about["missing"] if entry != gap]
                (raw / "read.json").write_text(json.dumps(about))
                (raw / name).write_bytes((bytes([id_]) + bytes(range(1, 256)) * 5)[:1028])
                made = pack(raw, self.out)
                self.assertFalse((made / name).exists())
                self.assertIn(gap, self.about(made)["missing"])

    def test_a_second_unit_gets_the_next_number_and_only_the_own_folder_is_replaced(self):
        other = self.root / "other"
        record(other, number=8)
        serials = ["10000-00007", "10000-00008"]
        (self.out / "octo-1021").mkdir(parents=True)
        (self.out / "octo-1021/probe.txt").write_text("made by hand")
        first, second = (pack(raw, self.out, serials=serials) for raw in (self.raw, other))
        self.assertEqual([(made.name, self.about(made)["unit"]) for made in (first, second)], [("octo-1021-2", 2), ("octo-1021-3", 3)])
        self.assertEqual([recorded.statuses(made)[0][1][6] for made in (first, second)], [1, 2], "the place in the run")
        kept = (first / "device.json").read_bytes()
        settings = (other / "feature-03.bin").read_bytes()
        (other / "feature-03.bin").write_bytes(sealed(settings[:1500] + b"Cellar" + settings[1506:]))
        self.assertEqual(pack(other, self.out, hide=["Cellar"], serials=serials), second)
        self.assertEqual((second / "feature-03.bin").read_bytes()[1500:1506], b"Namexx")
        self.assertEqual((first / "device.json").read_bytes(), kept)
        self.assertEqual((self.out / "octo-1021/probe.txt").read_text(), "made by hand")
        for command_ in (["init", "-q"], ["add", "."], ["-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "-m", "merged"]):
            subprocess.run(["git", "-C", self.out, *command_], check=True)
        with self.assertRaisesRegex(ValueError, "part of the repository"):
            pack(other, self.out, serials=serials)
        kept = {path.name: path.read_bytes() for path in second.iterdir()}
        (other / "walk.json").write_text(json.dumps({"pages": [{"name": "Fans", "rows": []}], "dialogs": [], "controls": []}))
        for _ in range(2):
            self.assertEqual(pack(other, self.out, serials=serials), second)
            now = {path.name: path.read_bytes() for path in second.iterdir()}
            self.assertEqual(now.keys() - kept.keys(), {"pages.jsonl", "settings.jsonl", "session.json"})
            self.assertEqual({name: now[name] for name in kept}, kept)

    def test_half_a_serial_in_the_settings_keeps_them_back(self):
        path = self.raw / "string3.bin"
        path.write_bytes(string_descriptor("31847-21590"))
        settings = bytearray((self.raw / "feature-03.bin").read_bytes())
        settings[900:902] = (21590).to_bytes(2, "big")
        (self.raw / "feature-03.bin").write_bytes(sealed(settings))
        made = pack(self.raw, self.out)
        self.assertFalse((made / "feature-03.bin").exists())
        self.assertIn({"what": "feature 0x03", "why": "half of a serial number"}, self.about(made)["missing"])
        self.assertIsNone(self.about(made)["settings"])

    def test_a_private_name_the_owner_typed_is_not_packed_until_it_is_hidden(self):
        rows = [["text", "Device description", 1, 2, 3, 4, {"value": "Ben's loop", "off": True}]]
        (self.raw / "walk.json").write_text(json.dumps({"pages": [{"name": "System", "rows": rows}], "dialogs": [], "controls": []}))
        with mock.patch("getpass.getuser", lambda: "ben"):
            with self.assertRaisesRegex(ValueError, "--hide"):
                pack(self.raw, self.out)
            made = pack(self.raw, self.out, hide=["Ben"])
        self.assertNotIn("Ben", (made / "pages.jsonl").read_text())

    def test_texts_left_in_the_reports_are_listed_for_the_owner(self):
        settings = bytearray((self.raw / "feature-03.bin").read_bytes())
        settings[1500:1520] = "Loop of Zo".encode("utf-16-le")
        (self.raw / "feature-03.bin").write_bytes(sealed(settings))
        self.assertTrue(any("Loop of Zo" in text for text in texts(pack(self.raw, self.out))))


class SendTest(unittest.TestCase):
    def test_one_commit_contains_selected_recordings_and_their_catalogue(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        work, local, fork = root / "work", root / "work/local", root / "fork.git"

        def git(*args, at=work):
            return subprocess.run(["git", "-C", at, *args], check=True, capture_output=True, text=True).stdout.strip()

        (root / "gh").write_text(f"""#!/bin/sh
case "$1 $2" in
  "api user") echo '{{"login": "someone", "id": 5}}' ;;
  "pr list") echo "$([ -f {root}/pr ] && echo '[{{"url": "the pull request"}}]' || echo '[]')" ;;
  "pr create") echo "$@" > {root}/pr; echo "the pull request" ;;
esac
""")
        (root / "gh").chmod(0o755)
        raw, other = local / "f011-1", local / "f011-2"
        for number, place in ((7, raw), (8, other)):
            record(place, number=number)
        (raw / "walk.json").write_text(json.dumps({"pages": [], "dialogs": [], "controls": []}))
        settings = (raw / "feature-03.bin").read_bytes()
        (raw / "feature-03.bin").write_bytes(sealed(settings[:1500] + "Jos\u00e9s PC".encode() + settings[1509:]))
        (work / "notes.txt").write_text("private")
        subprocess.run(["git", "init", "-q", "--bare", fork], check=True)
        git("init", "-q")
        git("-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "--allow-empty", "-m", "start")
        base = git("rev-parse", "HEAD")
        (work / "docs").mkdir()
        (work / "docs/coverage.md").write_text("private draft")
        more = {"PATH": f"{root}:{os.environ['PATH']}", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": f"url.{fork}.insteadOf",
                "GIT_CONFIG_VALUE_0": "https://github.com/someone/virtual_devices.git"}
        with mock.patch.dict(os.environ, more), mock.patch.multiple(
                command, ROOT=work, LOCAL=local, STATE=local / "state.json", LOG=local / "log.txt"), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            command.finish(command.recorded())
            command.send()
            command.finish(command.recorded(), ["Jos\u00e9s PC"])
            command.finish(command.recorded())
            command.send()
            with self.assertRaisesRegex(command.Stop, "folder names"):
                command.send(["unselected"])
            command.send(["octo-1021-2"])
            old = work / "fixtures/octo-1021/feature-0c.bin"
            old.write_bytes(b"\x0c" + bytes(1027))
            self.assertRaisesRegex(command.Stop, "feature-0c.bin is a picture of the display", command.send)
            command.send(["octo-1021-2"])
            git("add", "fixtures/octo-1021/feature-0c.bin")
            git("-c", "user.name=a", "-c", "user.email=a@b", "commit", "-q", "-m", "more")
            self.assertIsNone(command.picture(command.Raw(raw), work, "fixtures/octo-1021"))
            old.write_bytes(b"\x0c" + bytes(1026) + b"\x01")
            self.assertRaisesRegex(command.Stop, "feature-0c.bin is a picture of the display", command.send)
            git("reset", "-q", base)
            command.finish(command.recorded())
            self.assertFalse(old.exists())
            command.send()
            page = work / "fixtures/octo-1021/README.md"
            page.write_text(page.read_text() + "10000-00007")
            self.assertRaisesRegex(ValueError, "private value", command.send)
        self.assertEqual(out.getvalue().count("the pull request\n"), 5)
        self.assertEqual((work / "docs/coverage.md").read_text(), "private draft")
        selected = "devices/octo-1021-2"
        single = git("show", f"{selected}:docs/coverage.md", at=fork)
        self.assertIn("octo-1021-2/", single)
        self.assertNotIn("octo-1021/", single)
        self.assertNotIn("private draft", single)
        self.assertNotIn("octo-1021/", git("ls-tree", "-r", "--name-only", selected, at=fork))
        self.assertNotIn("fixtures/octo-1021`", (local / "selection.md").read_text())
        branch = "devices/octo-1021-octo-1021-2"
        self.assertEqual(git("log", "--format=%an <%ae> %s", f"{base}..{branch}", at=fork),
                         "someone <5+someone@users.noreply.github.com> Devices: recordings of OCTO 1021, OCTO 1021")
        self.assertEqual({Path(p).parent.as_posix() for p in git("ls-tree", "-r", "--name-only", branch, at=fork).splitlines()},
                         {"docs", "fixtures/octo-1021", "fixtures/octo-1021-2"})
        self.assertEqual(git("ls-tree", "-r", "--name-only", branch, "--", "docs", at=fork), "docs/coverage.md")
        both = git("show", f"{branch}:docs/coverage.md", at=fork)
        self.assertIn("octo-1021/", both)
        self.assertIn("octo-1021-2/", both)
        self.assertNotIn("private draft", both)
        self.assertIn("settings.jsonl", git("ls-tree", "-r", "--name-only", branch, at=fork))
        self.assertNotIn("Jos".encode(), subprocess.run(["git", "-C", fork, "show", f"{branch}:fixtures/octo-1021/feature-03.bin"],
                                                       check=True, capture_output=True).stdout)
        self.assertEqual(git("rev-parse", "HEAD"), base)
        self.assertEqual(git("diff", "--cached", "--name-only"), "")


class StopTest(unittest.TestCase):
    def test_stop_ends_a_running_recorder_in_order(self):
        with tempfile.TemporaryDirectory() as folder:
            code = ("import signal, sys, time; from pathlib import Path; from recorder import __main__ as r\n"
                    f"r.LOCAL = Path({folder!r}); r.STATE = r.LOCAL / 'state.json'\n"
                    "def run(args):\n try: print('runs', flush=True); time.sleep(60)\n finally: print('unplugged', flush=True)\n"
                    "r.run = run; r.main([])")
            process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, cwd=command.ROOT)
            self.assertEqual(process.stdout.readline(), "runs\n")
            with mock.patch.object(command, "LOCAL", Path(folder)), contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch("recorder.guest.left_over", lambda: None):
                command.main(["stop"])
            self.assertEqual(process.communicate(timeout=10)[0], "unplugged\n")


class DevicesTest(unittest.TestCase):
    """One run with six devices. The recordings are made once and stand in for the two minutes of reading."""

    OWNED = (("octo", "OCTO", 21), ("octo", "OCTO", 22), ("d5next", "D5 NEXT", 23), ("leakshield", "LEAKSHIELD", 24),
             ("highflow_usb", "high flow USB", 25))

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.first = Path(folder.name)
        with ThreadPoolExecutor(5) as pool:
            list(pool.map(lambda owned: record(cls.first / str(owned[2]), owned[0], owned[2], seconds=1.2), cls.OWNED))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.local, self.walked, self.shown = Path(folder.name) / "local/recorder", [], io.StringIO()
        self.local.mkdir(parents=True)
        self.root = Path(folder.name)
        self.owned = [Found(Path(name), profile(key)["pid"], name, Path("/nowhere"), f"{9999 + n}" if n == 25 else f"10000-{n:05}")
                      for key, name, n in self.OWNED]
        self.owned.append(Found(Path("VISION"), 0xF00C, "VISION", Path("/nowhere"), "31847-21590"))

    def reads(self, source, device, place):
        if device.name == "VISION":
            raise OSError(5, "Input/output error")
        shutil.copytree(self.first / str(int(device.serial[-2:]) + 1 if "-" not in device.serial else int(device.serial[-5:])), place)

    def records(self, device, place, say):
        self.walked.append(device.name)
        if device.name == "D5 NEXT":
            raise Stop("the pages stay locked")
        if device.name == "LEAKSHIELD":
            raise ConnectionError("the desktop helper closed the connection")
        (place / "walk.json").write_text(json.dumps({"pages": [], "dialogs": [], "controls": []}))

    def run_(self, *words):
        with mock.patch.multiple(command, ROOT=self.root, LOCAL=self.local, STATE=self.local / "state.json", LOG=self.local / "log.txt",
                                 read=self.reads, devices=lambda: self.owned, Usb=mock.MagicMock()), \
                mock.patch.multiple("recorder.guest", missing=lambda: self.needs, free_mb=lambda: 10**6, done=lambda name: True), \
                mock.patch("recorder.bridge.Source"), mock.patch.object(session, "record", self.records), \
                mock.patch.multiple("signal", signal=mock.DEFAULT), contextlib.redirect_stdout(self.shown):
            return command.main(list(words))

    needs = ()

    def made(self):
        return sorted(path.name for path in (self.root / "fixtures").glob("*"))

    def test_a_device_that_cannot_be_finished_does_not_hold_up_the_others(self):
        self.assertEqual(self.run_("--agree"), 3)
        self.assertEqual(self.walked, ["OCTO", "D5 NEXT", "LEAKSHIELD", "high flow USB"])
        self.assertEqual(self.made(), ["highflow_usb-1012", "octo-1021", "octo-1021-2"])
        stopped = json.loads((self.local / "state.json").read_text())["stopped"]
        for reason in ("VISION: [Errno 5]", "D5 NEXT: the pages stay locked", "LEAKSHIELD: the connection to the Windows guest broke"):
            self.assertIn(reason, stopped)
        self.assertEqual(self.run_("pack"), 0, "the recordings without pages help too")
        self.assertEqual(self.made(), ["d5next-1019", "highflow_usb-1012", "leakshield-1018", "octo-1021", "octo-1021-2"])

    def test_resume_uses_the_private_usb_string_including_older_folders(self):
        device = self.owned[0]
        with mock.patch.object(command, "LOCAL", self.local):
            self.assertNotEqual(command.folder(device), command.folder(device))
            old = self.local / "f011-previous"
            shutil.copytree(self.first / "21", old)
            self.assertEqual(command.folder(replace(device, path=Path("other-port"))), old)
            self.assertNotEqual(command.folder(self.owned[1]), old)
            self.assertEqual(command.folder(replace(device, serial="")), command.folder(replace(device, serial="")))

    def test_without_the_virtual_machine_only_the_devices_are_needed(self):
        self.needs = ["QEMU for x86-64 with qemu-img"]
        self.owned[-1] = replace(self.owned[-1], serial="1234567890")
        self.assertEqual(self.run_("--no-vm"), 3)
        terms = json.loads((self.local / "state.json").read_text())["stopped"]
        self.assertIn("--no-vm --agree", terms)
        self.assertNotIn("Windows", terms)
        self.assertEqual(self.run_("--no-vm", "--agree"), 3)
        self.assertEqual(self.walked, [])
        self.assertEqual(self.made(), ["d5next-1019", "highflow_usb-1012", "leakshield-1018", "octo-1021", "octo-1021-2"])
        for folder in (self.root / "fixtures").iterdir():
            self.assertFalse((folder / "pages.jsonl").exists())
            check(folder)
        self.assertEqual(self.run_(), 3, "Windows has terms of its own")
        self.assertIn("Windows 11", json.loads((self.local / "state.json").read_text())["stopped"])

    def test_the_serial_of_a_device_that_was_not_read_is_masked_in_the_others(self):
        place = self.first / "23/feature-03.bin"
        whole = place.read_bytes()
        self.addCleanup(place.write_bytes, whole)
        place.write_bytes(sealed(whole[:200] + struct.pack("<HH", 31847, 21590) + whole[204:]))
        self.run_("--no-vm", "--agree")
        made = (self.root / "fixtures/d5next-1019/feature-03.bin").read_bytes()
        self.assertEqual(struct.unpack_from("<HH", made, 200), (10000, 6))


class WalkTest(unittest.TestCase):
    def row(self, depth, kind, cls, name="", box=None, id_="", **more):
        return dict(d=depth, w=0, type=kind, id=id_, name=name, on=True, off=False, box=box, **{"class": cls}, **more)

    def test_a_field_gets_the_label_next_to_it(self):
        rows = [self.row(0, "Custom", "ContentTitle", box=[313, 868, 930, 30]),
                self.row(1, "Text", "TextBlock", "Fan setup", [328, 873, 65, 20]),
                self.row(0, "Text", "TextBlock", "Minimum power in %", [328, 1062, 115, 15]),
                self.row(0, "Custom", "NumericBox", box=[453, 1056, 55, 25]),
                self.row(1, "Edit", "TextBox", box=[455, 1058, 36, 21], value="3"),
                self.row(0, "Custom", "NumericBox", box=[1026, 1056, 55, 25]),
                self.row(1, "Edit", "TextBox", box=[1028, 1058, 36, 21], value="100"),
                self.row(0, "Text", "TextBlock", "Maximum power", [1091, 1062, 90, 15])]
        self.assertEqual([(c.section, c.kind, c.label, c.value) for c in controls(rows)],
                         [("Fan setup", "number", "Minimum power in %", "3"), ("Fan setup", "number", "Maximum power", "100")])

    def test_a_field_below_its_label_gets_the_nearest_one(self):
        rows = [self.row(0, "Text", "TextBlock", "Temperature", [364, 386, 68, 15]),
                self.row(0, "Custom", "NumericBox", box=[361, 401, 70, 25]),
                self.row(0, "Text", "TextBlock", "Controller output in %", [440, 386, 119, 15]),
                self.row(0, "Custom", "NumericBox", box=[437, 401, 70, 25]),
                self.row(0, "Text", "TextBlock", "Startup temperature", [569, 386, 107, 15]),
                self.row(0, "Custom", "NumericBox", box=[566, 401, 70, 25])]
        self.assertEqual([c.label for c in controls(rows)], ["Temperature", "Controller output in %", "Startup temperature"])

    def test_a_tree_has_folders_and_entries(self):
        rows = [self.row(0, "TreeItem", "TreeViewItem", box=[791, 137, 478, 80], expand="Expanded", selected=False),
                self.row(1, "Button", "ToggleButton", box=[791, 139, 16, 16], toggle="On"),
                self.row(1, "Text", "TextBlock", "Service", [831, 139, 413, 15]),
                self.row(1, "TreeItem", "TreeViewItem", box=[807, 157, 462, 20], expand="Collapsed", selected=False),
                self.row(2, "Button", "ToggleButton", box=[807, 159, 16, 16], toggle="Off"),
                self.row(2, "Text", "TextBlock", "Time", [847, 159, 397, 15]),
                self.row(1, "TreeItem", "TreeViewItem", box=[807, 177, 462, 20], expand="LeafNode", selected=False),
                self.row(2, "Button", "ToggleButton", toggle="Off"),
                self.row(2, "Text", "TextBlock", "Minutes", [847, 179, 397, 15])]
        self.assertEqual([(c.kind, c.label, c.value) for c in controls(rows)],
                         [("folder", "Service", True), ("folder", "Time", False), ("item", "Minutes", False)])

    def test_a_strip_opens_and_its_controllers_can_be_chosen(self):
        rows = [self.row(0, "Custom", "LedTimeline", box=[313, 77, 1591, 325]),
                self.row(1, "Group", "Expander", box=[313, 77, 1591, 235], expand="Expanded"),
                self.row(2, "Button", "Button", box=[313, 77, 1591, 35], id_="HeaderSite", toggle="On"),
                self.row(2, "Custom", "LedTimelineItem", box=[323, 122, 1170, 20]),
                self.row(3, "Text", "TextBlock", "LED Controller 1", [375, 125, 85, 15]),
                self.row(3, "Thumb", "Thumb", box=[314, 122, 10, 20]),
                self.row(3, "Thumb", "Thumb", box=[324, 122, 188, 20]),
                self.row(2, "Button", "Button", box=[792, 279, 26, 26], id_="btnAdd") | {"on": False}]
        self.assertEqual([(c.kind, c.label, c.box, c.on) for c in controls(rows)], [
            ("strip", "", [313, 77, 1591, 35], True), ("item", "LED Controller 1", [324, 122, 188, 20], True),
            ("button", "btnAdd", [792, 279, 26, 26], False)])

    def test_the_same_label_in_another_view_is_another_control(self):
        def page(view):
            return [self.row(0, "Custom", view, box=[328, 422, 1561, 367]), self.row(1, "Text", "TextBlock", "Speed", [748, 554, 62, 15]),
                    self.row(1, "Slider", "Slider", box=[820, 551, 1059, 21], range=[0, 50, 100, 0.1])]

        first, other = controls(page("ViewRainbow"))[0], controls(page("ViewWave"))[0]
        self.assertEqual(first.plain, other.plain)
        self.assertNotEqual(first.key, other.key)

    def test_a_hidden_field_is_not_used(self):
        walker = Walker(None, None)
        rows = [self.row(0, "Window", "Window", box=[0, 0, 1280, 820], id_="myPage"),
                self.row(1, "Pane", "ScrollViewer", box=[298, 31, 981, 788], id_="contentScroll"),
                self.row(2, "Custom", "NumericBox", "shown", [586, 700, 70, 25]),
                self.row(2, "Custom", "NumericBox", "under the edge of a short page", [586, 773, 70, 25]) | {"off": True},
                self.row(2, "Custom", "NumericBox", "below the page's end", [586, 876, 70, 25]) | {"off": True}]
        walker.screen = mock.Mock(dump=lambda: rows)
        walker.look()
        self.assertEqual([r["name"] for r in walker.content(rows)], ["shown"])
        walker.extent = 144
        self.assertEqual([r["name"] for r in walker.content(rows)], ["shown", "below the page's end"])

    def test_a_step_waits_for_the_change_and_not_for_the_save_of_the_one_before(self):
        usb = VirtualUsb("octo", 7)
        self.addCleanup(usb.close)
        bridge = Bridge(Source(usb))
        changed = bytearray(bridge.original[3])
        changed[18] ^= 1

        def software():
            time.sleep(0.2)
            bridge.control(setup(0x21, 9, 0x202, 1, 11), SAVE_REPORT)
            time.sleep(0.4)
            bridge.control(setup(0x21, 9, 0x303, 1, 1631), sealed(bytes(changed)))

        thread = threading.Thread(target=software)
        step = Walker(None, bridge).act(thread.start, "On")
        thread.join()
        self.assertEqual([run[0] for run in step["bytes"]["3"]], [18])
        self.assertNotIn("sent", step)

    def test_an_interrupted_walk_keeps_the_finished_pages(self):
        result = {"done": ["Sensors"], "pages": [{"name": "Sensors"}, {"name": "Fans"}], "corrections": {"3": []},
                  "controls": [{"page": "Sensors"}, {"page": "Fans"}], "skipped": [["Fans", "", "", "icon", "Reset", "off"]],
                  "dialogs": [{"name": "Sensors: Data source"}, {"name": "Fans: Mode: Source"}]}
        self.assertEqual(earlier(result), {
            "done": ["Sensors"], "pages": [{"name": "Sensors"}], "corrections": {"3": []}, "controls": [{"page": "Sensors"}],
            "skipped": [], "dialogs": [{"name": "Sensors: Data source"}]})

    def test_a_page_that_works_in_the_second_run_is_not_called_unfinished(self):
        fails = [3]

        class Failing(Walker):
            def walk(self, page, again=False):
                fails[0] -= 1
                if fails[0] >= 0:
                    raise ConnectionError("gone")
                return 1

        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(session, Walker=Failing, recover=lambda walker: None):
            def walk():
                session.walk(mock.Mock(dump=lambda: []), mock.Mock(errors=[], events=[], asked=[]), Path(folder), ["Fans"], lambda text: None)

            self.assertRaisesRegex(Stop, "unfinished: Fans", walk)
            walk()
            result = json.loads((Path(folder) / "walk.json").read_text())
            self.assertEqual((result["done"], result["failed"]), (["Fans"], []))

    def test_a_page_that_fails_is_tried_in_a_second_run_before_the_walk_counts_as_whole(self):
        class Failing(Walker):
            def walk(self, page, again=False):
                if page == "Fans":
                    raise ConnectionError("gone")
                return 1

        bridge = mock.Mock(errors=[], events=[], asked=[])
        with tempfile.TemporaryDirectory() as folder, mock.patch.multiple(session, Walker=Failing, recover=lambda walker: None):
            def walk():
                session.walk(mock.Mock(dump=lambda: []), bridge, Path(folder), ["Sensors", "Fans"], lambda text: None)

            self.assertRaisesRegex(Stop, "unfinished: Fans", walk)
            self.assertFalse((Path(folder) / "walk.done").exists())
            self.assertEqual(json.loads((Path(folder) / "walk.json").read_text())["done"], ["Sensors"])
            walk()
            self.assertTrue((Path(folder) / "walk.done").exists())
            (Path(folder) / "walk.done").unlink()
            bridge.errors.append("the device stopped answering")
            self.assertRaisesRegex(Stop, "stopped answering", walk)
            self.assertFalse((Path(folder) / "walk.done").exists())

    def test_a_difference_leaves_the_checksum_out(self):
        self.assertEqual(difference(b"\3\0\1\7\xe8\0\0\xaa\xbb", b"\3\0\1\0\x64\0\0\xcc\xdd"), [[3, "07e8", "0064"]])


class SetupTest(unittest.TestCase):
    def test_a_guest_from_an_earlier_run_gets_the_older_runtimes_before_the_setup(self):
        from recorder import guest
        order, said = [], []
        refused = subprocess.CalledProcessError(255, "scp")

        def run(command):
            order.append(next(n for n in ("dotnet8", "dotnet7") if n in command))
            if "dotnet7" in command:
                raise subprocess.CalledProcessError(1, "ssh")

        with tempfile.TemporaryDirectory() as folder, mock.patch("time.sleep"), \
                mock.patch.multiple(guest, ports=mock.DEFAULT, Screen=mock.DEFAULT), \
                mock.patch.multiple(guest.vm, running=lambda: False, boot=mock.DEFAULT, wait_ssh=lambda s: True, stop=mock.DEFAULT,
                                    revert=lambda a: order.append(a.name), scp=mock.Mock(side_effect=[refused] + [None] * 4), guest=run), \
                mock.patch.object(guest.Guest, "attach", lambda *_: order.append("attach")), \
                mock.patch.multiple(session, Usb=mock.MagicMock(), Source=mock.DEFAULT, Bridge=mock.Mock(return_value=mock.Mock(errors=[])),
                                    fetch=lambda say, files: order.append(sorted(p.name for p in files)),
                                    set_up=lambda *_: order.append("setup"), ready=lambda *_: ("", [])):
            self.assertRaisesRegex(Stop, "locked", session.record, OCTO, Path(folder), said.append)
        self.assertEqual(order, [["dotnet7-desktop.exe", "dotnet8-desktop.exe"], "clean", "dotnet8", *["dotnet7"] * 3, "attach", "setup"])
        self.assertEqual(said, ["adding older .NET versions to Windows, a few minutes", "dotnet7-desktop.exe did not install; going on without it"])

    def test_every_page_of_the_makers_wizard_goes_on(self):
        def window(name, *buttons):
            return [{"d": 0, "w": 0, "type": "Window", "class": "#32770", "id": "", "name": name, "on": True}] + [
                {"d": 1, "w": 0, "type": "Button", "class": "Button", "id": id_, "name": "", "on": True, "box": [at, 0, 10, 10]} for at, id_ in buttons]

        pages = [window("aquasuite X Setup", (10, "1"), (20, "2")), window("aquasuite X Setup ", (30, "3"), (40, "1")),
                 window("aquasuite X Setup : Installing", (50, "2")), window("Another program", (60, "1"))]
        clicks = []

        def dump(_):
            if not pages:
                raise ConnectionError("Windows restarts")
            return pages.pop(0)

        screen = mock.Mock(dump=dump, click=lambda x, y: clicks.append(x))
        screen.open.side_effect = [subprocess.CalledProcessError(255, "ssh"), screen]
        with tempfile.TemporaryDirectory() as folder, mock.patch("time.sleep"), \
                mock.patch.multiple(session.vm, guest=mock.Mock(return_value=mock.Mock(returncode=0)), wait_ssh=lambda s: True):
            session.set_up(screen, Path(folder), lambda text: None)
        self.assertEqual(clicks, [15, 45])
        self.assertEqual(screen.open.call_count, 2)

    def test_the_newest_version_the_device_may_use_is_offered(self):
        def text(name):
            return dict(d=1, w=0, type="Text", id="", name=name, on=True, box=[1, 1, 9, 9], **{"class": "TextBlock"})

        def button(x):
            return dict(d=1, w=0, type="Button", id="", name="Install", on=True, box=[x, 1, 9, 9], **{"class": "Button"})

        rows = [text("You will receive all updates until the release date:"), text("6/16/2026"),
                text("X.96"), text("10/21/2026"), button(1), text("X.90"), text("5/2/2026"), button(2),
                text("X.80"), text("1/2/2026"), button(3)]
        self.assertEqual([box[0] for _, box in offers(rows)], [2, 3])


if __name__ == "__main__":
    unittest.main()
