import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from vm import windows_guest as guest


class WindowsGuestTest(unittest.TestCase):
    def setUp(self):
        self.local = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for key in ("PIDFILE", "TPM_PID", "TPM_DIR", "VARS", "STATE", "DISK"):
            self.enterContext(patch.object(guest, key, self.local / getattr(guest, key).name))
        self.enterContext(patch.object(guest, "LOCAL", self.local))
        self.run_command = self.enterContext(patch.object(guest, "run"))

    def test_invalid_or_reused_pid_cannot_signal_a_process(self):
        with patch.object(guest.signal, "pidfd_send_signal") as send:
            for path in (guest.PIDFILE, guest.TPM_PID):
                for value in ("", "0", "1", "-1", "invalid", str(os.getpid())):
                    path.write_text(value)
                    with self.assertRaises(SystemExit):
                        guest.stop_pidfile(path)
                    self.assertEqual(path.read_text(), value)
            send.assert_not_called()

    def test_force_cannot_remove_a_running_guests_disk(self):
        guest.DISK.write_bytes(b"current")
        with patch.object(guest, "running", return_value=True), self.assertRaisesRegex(SystemExit, "stop"):
            guest.prepare(SimpleNamespace(force=True))
        self.assertEqual(guest.DISK.read_bytes(), b"current")
        self.run_command.assert_not_called()

    def test_incomplete_snapshot_cannot_replace_disk_or_tpm(self):
        guest.TPM_DIR.mkdir()
        current = guest.TPM_DIR / "state"
        current.write_bytes(b"current")
        (self.local / "tpm-test").mkdir()
        with self.assertRaisesRegex(SystemExit, "missing"):
            guest.revert(SimpleNamespace(name="test"))
        self.assertEqual(current.read_bytes(), b"current")
        self.run_command.assert_not_called()

    def test_attach_rejects_a_stale_backend_and_keeps_the_last_good_port(self):
        guest.STATE.write_text(json.dumps({"redir": 4010}))
        with patch.object(guest, "qmp", return_value=[{"label": "octo"}]) as qmp:
            with self.assertRaisesRegex(SystemExit, "detach"):
                guest.attach(SimpleNamespace(port=4020, pcap=None))
            qmp.assert_called_once_with("query-chardev")
        self.assertEqual(json.loads(guest.STATE.read_text())["redir"], 4010)

    def test_a_failed_device_add_releases_the_port(self):
        failure = guest.QmpError("device_add", {"class": "GenericError", "desc": "no bus"})
        for version, option in (((8, 2), "reconnect"), ((10, 1), "reconnect-ms")):
            qemu = {"qemu": dict(zip(("major", "minor"), version))}
            with patch.object(guest, "qmp", side_effect=[[], qemu, {}, failure, {}]) as qmp:
                with self.assertRaises(guest.QmpError):
                    guest.attach(SimpleNamespace(port=4020, pcap=None))
                self.assertIn(option, qmp.call_args_list[2].kwargs["backend"]["data"])
                qmp.assert_called_with("chardev-remove", id="octo")
        self.assertFalse(guest.STATE.exists())

    def test_detach_waits_for_device_deletion_before_releasing_the_backend(self):
        busy = guest.QmpError("chardev-remove", {"class": "GenericError", "desc": "busy"})
        with patch.object(guest, "qmp", side_effect=[{}, [{"label": "octo"}], busy, {}]) as qmp, \
                patch.object(guest.time, "sleep"), patch("builtins.print"):
            guest.detach(None)
            self.assertEqual([c.args[0] for c in qmp.call_args_list],
                             ["device_del", "query-chardev", "chardev-remove", "chardev-remove"])
