import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from virtual_octo.__main__ import build, main, parser
from virtual_octo.clock import ManualClock
from virtual_octo.control import ControlServer, Simulator, control, handle, parse_words
from virtual_octo.device import Device, Options

ROOT = Path(__file__).resolve().parent.parent


class FakeTransport:
    name = "usbip"
    port = 4321

    def __init__(self):
        self.attached = True
        self.disconnects = 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def disconnect(self) -> None:
        self.disconnects += 1


class Words(unittest.TestCase):
    def test_old_fake_word_syntax(self):
        self.assertEqual(parse_words(["state"]), {"cmd": "state"})
        self.assertEqual(parse_words(["fault", "slow", "off"]), {"cmd": "fault", "name": "slow", "on": False})
        self.assertEqual(parse_words(["fault", "stall", "targets=save,sensors", "count=2"]),
                         {"cmd": "fault", "name": "stall", "targets": ["save", "sensors"], "count": 2})
        self.assertEqual(parse_words(["env", "water=31.5", "fan8=fan:1500", "sensor2=none", "sensor3=40"]),
                         {"cmd": "env", "water": 31.5, "headers": {"8": "fan:1500"},
                          "sensors": {"2": "none", "3": 40.0}})
        self.assertEqual(parse_words(["restart", "off_ms=2000"]), {"cmd": "restart", "off_ms": 2000})
        self.assertEqual(parse_words(['{"cmd": "events"}']), {"cmd": "events"})
        self.assertEqual(parse_words(["fault", "serial", "value=10000-00002"])["value"], "10000-00002")


class Handle(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.device = Device(self.clock, Options())
        self.addCleanup(self.device.close)
        self.transport = FakeTransport()
        self.sim = Simulator(self.device, self.clock, [self.transport])

    def test_state_names_the_transports(self):
        state = handle(self.sim, {"cmd": "state"})
        self.assertTrue(state["attached"])
        self.assertEqual(state["port"], 4321)
        self.assertEqual(state["transports"], {"usbip": {"port": 4321, "attached": True}})
        self.assertEqual(state["serial"], "10000-00001")

    def test_faults_and_clear(self):
        reply = handle(self.sim, {"cmd": "fault", "name": "slow", "targets": "settings,query", "value": 200})
        self.assertEqual(reply["faults"]["slow"], {"targets": ["query", "settings"], "count": None, "value": 200})
        handle(self.sim, {"cmd": "fault", "name": "slow", "on": False})
        self.assertEqual(self.device.faults.active(), {})
        handle(self.sim, {"cmd": "fault", "name": "stall"})
        self.assertEqual(handle(self.sim, {"cmd": "clear"}), {"faults": {}})
        self.assertEqual(self.device.faults.active(), {})
        with self.assertRaises(ValueError):
            handle(self.sim, {"cmd": "fault", "name": "melt"})

    def test_fault_values_are_checked_when_set_not_when_they_fire(self):
        for request in ({"name": "slow", "value": "abc"}, {"name": "latency", "value": float("nan")},
                        {"name": "eproto", "value": -1}, {"name": "short", "value": 1000},
                        {"name": "long", "value": "x"}, {"name": "firmware", "value": 70000},
                        {"name": "serial", "value": "abc"}, {"name": "serial", "value": 1.5},
                        {"name": "stall", "count": 0}, {"name": "stall", "count": "two"}):
            with self.subTest(request), self.assertRaises(ValueError):
                handle(self.sim, {"cmd": "fault", **request})
        self.assertEqual(self.device.faults.active(), {})
        handle(self.sim, {"cmd": "fault", "name": "slow", "value": "250"})
        self.assertEqual(self.device.faults.active()["slow"]["value"], 250)
        self.clock.advance(2000)
        handle(self.sim, {"cmd": "state"})

    def test_the_firmware_fault_runs_down_its_count(self):
        handle(self.sim, {"cmd": "fault", "name": "firmware", "count": 1})
        self.assertEqual(int.from_bytes(self.device._faulted_status()[0x0D:0x0F], "big"), 9999)
        self.assertNotIn("firmware", self.device.faults.active())
        self.assertEqual(int.from_bytes(self.device._faulted_status()[0x0D:0x0F], "big"), 1021)

    def test_env_reaches_the_report(self):
        reply = handle(self.sim, {"cmd": "env", "water": 31.5, "drift": False})
        self.assertEqual(reply["environment"]["water"], 31.5)
        self.clock.advance(1000)
        self.assertEqual(handle(self.sim, {"cmd": "state"})["temperatures"][0], 31.5)
        with self.assertRaises(ValueError):
            handle(self.sim, {"cmd": "env", "rain": 1})

    def test_restart_disconnect_quit_events(self):
        starts = self.device.memory.starts()
        self.assertEqual(handle(self.sim, {"cmd": "restart"}), {"starts": starts + 1})
        handle(self.sim, {"cmd": "restart", "off_ms": 1000})
        self.assertFalse(self.device.powered)
        self.clock.advance(1000)
        self.assertTrue(self.device.powered)
        handle(self.sim, {"cmd": "disconnect"})
        self.assertEqual(self.transport.disconnects, 1)
        self.assertTrue(any("power: cut" in line for line in handle(self.sim, {"cmd": "events"})["events"]))
        handle(self.sim, {"cmd": "quit"})
        self.assertTrue(self.sim.stopping.is_set())
        with self.assertRaises(ValueError):
            handle(self.sim, {"cmd": "dance"})


class Socket(unittest.TestCase):
    def test_json_lines_over_the_control_socket(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "control.sock"
        device = Device(ManualClock(), Options())
        self.addCleanup(device.close)
        server = ControlServer(Simulator(device, device.clock, []), path)
        server.start()
        self.addCleanup(server.stop)
        reply = control(path, {"cmd": "state"})
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["attached"])
        self.assertEqual(control(path, {"cmd": "fault", "name": "melt"})["ok"], False)
        self.assertIn("melt", control(path, {"cmd": "fault", "name": "melt"})["error"])
        server.stop()
        self.assertFalse(path.exists())

    def test_the_control_path_is_never_taken_from_a_file_or_a_live_simulator(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        device = Device(ManualClock(), Options())
        self.addCleanup(device.close)
        sim = Simulator(device, device.clock, [])
        kept = Path(folder.name) / "octo-flash.json"
        kept.write_text("important")
        with self.assertRaises(OSError):
            ControlServer(sim, kept).start()
        self.assertEqual(kept.read_text(), "important")
        path = Path(folder.name) / "deeper" / "control.sock"
        first = ControlServer(sim, path)
        first.start()
        self.addCleanup(first.stop)
        with self.assertRaises(OSError):
            ControlServer(sim, path).start()
        self.assertTrue(control(path, {"cmd": "state"})["ok"])
        first._listener.shutdown(socket.SHUT_RDWR)
        first._listener.close()
        second = ControlServer(sim, path)
        second.start()
        self.addCleanup(second.stop)
        first.stop()
        self.assertTrue(control(path, {"cmd": "state"})["ok"])
        second.stop()
        self.assertFalse(path.exists())

    def test_ctl_exit_status_follows_the_reply(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "control.sock"
        device = Device(ManualClock(), Options())
        self.addCleanup(device.close)
        server = ControlServer(Simulator(device, device.clock, []), path)
        server.start()
        self.addCleanup(server.stop)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["ctl", "--control", str(path), "state"]), 0)
            self.assertEqual(main(["ctl", "--control", str(path), "fault", "nosuch", "on"]), 1)
            self.assertEqual(main(["ctl", "--control", str(path), "env", "water=40", "sensor9=1"]), 1)
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(["ctl", "--control", str(Path(folder.name) / "gone.sock"), "state"]), 2)
        self.assertIn("cannot reach the simulator", errors.getvalue())


class CommandLine(unittest.TestCase):
    def test_build_takes_usbip_by_default_and_both_when_asked(self):
        sim = build(parser().parse_args(["serve", "--interval", "0.5", "--fault", "firmware=1019",
                                         "--fault", "serial=10000-00002"]))
        self.addCleanup(sim.device.close)
        self.assertEqual([(t.name, t.port) for t in sim.transports], [("usbip", 3241)])
        self.assertEqual(sim.device.options.status_period_ms, 500)
        self.assertEqual(sim.device.faults.active()["firmware"]["value"], 1019)
        self.assertEqual(sim.device.faults.active()["serial"]["value"], "10000-00002")
        sim = build(parser().parse_args(["serve", "--port", "0", "--usbredir", "0"]))
        self.addCleanup(sim.device.close)
        self.assertEqual([t.name for t in sim.transports], ["usbip", "usbredir"])

    def test_a_bad_fault_value_stops_the_start_with_a_message(self):
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(main(["serve", "--usbip", "0", "--fault", "short=abc"]), 2)
        self.assertIn("cannot start", errors.getvalue())

    def test_the_flash_file_folder_is_made_when_missing(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "local" / "octo-flash.json"
        device = Device(ManualClock(), Options(state_path=path))
        device.close()
        self.assertTrue(path.exists())

    def test_serve_and_ctl_in_a_child_process(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        sock, ready, state = base / "local" / "control.sock", base / "ready", base / "local" / "flash.json"
        child = subprocess.Popen(
            [sys.executable, "-s", "-m", "virtual_octo", "serve", "--usbip", "0", "--control", str(sock),
             "--ready", str(ready), "--state", str(state)],
            cwd=ROOT, env={"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT)},
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(child.stderr.close)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        deadline = time.monotonic() + 10
        while not (ready.exists() and sock.exists()):
            self.assertIsNone(child.poll(), child.stderr.read().decode() if child.poll() is not None else "")
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        port = int(ready.read_text())
        self.assertGreater(port, 0)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            main(["ctl", "--control", str(sock), "state"])
        reply = json.loads(output.getvalue())
        self.assertEqual((reply["ok"], reply["port"], reply["attached"]), (True, port, False))
        self.assertTrue(control(sock, {"cmd": "quit"})["ok"])
        self.assertEqual(child.wait(timeout=10), 0)
        self.assertFalse(sock.exists())
        self.assertTrue(state.exists())


if __name__ == "__main__":
    unittest.main()
