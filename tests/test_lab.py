import json
import socket
import struct
import tempfile
import unittest
from pathlib import Path

from devices.octo.reports import sealed
from virtual_devices.clock import ManualClock
from virtual_devices.contracts import check_controls, check_report
from virtual_devices.control import control
from virtual_devices.descriptors import OK, STALL
from virtual_devices.lab import lab
from virtual_devices.models import CATALOG, create, profile
from virtual_devices.recorded import FIXTURES, statuses
from virtual_devices.usbip import OP_HEADER, OP_REQ_DEVLIST, RECORD, USBIP_VERSION, recv_exact


def request(device, kind, frame, write=False):
    header = struct.pack("<BBBBHH", 0x21 if write else 0xa1, 9 if write else 1, frame[0], kind,
                         device.descriptors.hid_interface, len(frame))
    return device.control(header, frame if write else b"")


class Lab(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_recorded_octo_replays_in_an_existing_lab(self):
        folder = FIXTURES / "octo-1020"
        path = self.folder / "01-octo.json"
        create(ManualClock(), "octo", path=path).close()
        original = path.read_bytes()
        clock = ManualClock()
        dev = create(clock, "octo", firmware=1020, path=path)
        self.addCleanup(dev.close)
        for name in ("feature-03.bin", "feature-08.bin"):
            report = (folder / name).read_bytes()
            self.assertEqual(request(dev, 3, report).data, report)
        clock.advance(dev.options.status_period_ms)
        self.assertIn(dev.interrupt_in(0x83, 327).data, [frame for _, frame in statuses(folder)])
        self.assertEqual(path.read_bytes(), original)

    def test_interfaces_and_report_routing(self):
        for key in CATALOG:
            with self.subTest(key=key):
                clock = ManualClock()
                device = create(clock, key, 31)
                self.addCleanup(device.close)
                model = profile(key)
                d = device.descriptors
                self.assertEqual(int.from_bytes(d.device[10:12], "little"), model["pid"])
                self.assertEqual(int.from_bytes(d.hid[-2:], "little"), len(d.report))
                self.assertEqual(int.from_bytes(d.configuration[2:4], "little"), len(d.configuration))
                self.assertIn((d.hid_interface, 3, 0, 0), d.interfaces())
                for name in ("settings", "names"):
                    if model.get(name):
                        self.assertEqual(request(device, 3, model[name]).data, model[name])
                status = model["status"]
                if status:
                    kind = 3 if model.get("status_feature") else 1
                    response = request(device, kind, status)
                    self.assertEqual(response.data, device.status_report())
                    self.assertEqual(len(response.data), len(status))
                    self.assertEqual(response.data[0], status[0])
                else:
                    self.assertEqual(request(device, 1, b"\x01").kind, STALL)
                clock.advance(2030)
                if key != "octo":
                    self.assertEqual(request(device, 3, b"\xf0", True).kind, STALL)
                    self.assertEqual(device.bulk_out(2, bytes(11)).kind, STALL)
                    if not model.get("settings"):
                        self.assertEqual(request(device, 3, profile("octo")["settings"], True).kind, STALL)

    def test_restart_and_sensor_faults(self):
        dev = create(ManualClock(), "quadro")
        self.addCleanup(dev.close)
        packet = bytearray(67)
        packet[:3] = bytes([4, 12, 34])
        self.assertEqual(dev.bulk_out(2, sealed(packet)).kind, OK)
        self.assertEqual(dev.status_report()[60:62], packet[1:3])
        packet[2] += 1
        self.assertEqual(dev.bulk_out(2, bytes(packet)).kind, STALL)
        self.assertEqual(dev.status_report()[60:62], bytes([12, 34]))
        dev.restart()
        self.assertEqual(dev.status_report()[24:28], bytes([0, 0, 0, 2]))
        self.assertEqual(dev.status_report()[60:62], bytes([127, 255]))

    def test_save_only_after_explicit_command(self):
        for key in CATALOG:
            model = profile(key)
            if not model.get("settings") or key == "octo":
                continue
            with self.subTest(key=key):
                path = self.folder / (key + ".json")
                dev = create(ManualClock(), key, path=path)
                self.addCleanup(dev.close)
                original = model["settings"]
                bad = bytearray(original)
                bad[1] ^= 1
                if model["checksum"] == "crc16_usb":
                    bad = sealed(bad)
                self.assertEqual(request(dev, 3, bad, True).kind, STALL)
                changed = bytearray(original)
                changed[10] ^= 1
                if model["checksum"] == "crc16_usb":
                    self.assertEqual(request(dev, 3, changed, True).kind, STALL)
                    changed = sealed(changed)
                self.assertEqual(request(dev, 3, changed[:-1], True).kind, STALL)
                self.assertEqual(request(dev, 3, changed, True).kind, OK)
                self.assertEqual(request(dev, 3, original).data, changed)
                dev.restart()
                self.assertEqual(request(dev, 3, original).data, original)
                self.assertEqual(request(dev, 3, changed, True).kind, OK)
                if not model.get("save"):
                    self.assertFalse(path.exists())
                    continue
                save = model["save"]
                kind = 3 if model["save_kind"] == "feature" else 2
                self.assertEqual(request(dev, kind, save + b"\x00", True).kind, STALL)
                if "save_kinds" not in model:
                    self.assertEqual(request(dev, 5 - kind, save, True).kind, STALL)
                self.assertEqual(request(dev, kind, save, True).kind, OK)
                dev.close()
                other = create(ManualClock(), key, path=path)
                self.addCleanup(other.close)
                self.assertEqual(request(other, 3, original).data, changed)
                with self.assertRaises(ValueError):
                    create(ManualClock(), key, number=2, path=path)

    def test_duplicates_and_fault_isolation_on_both_transports(self):
        with lab(self.folder, ["quadro:1028", "quadro", "octo"], 0, 0) as records:
            self.assertEqual(records, json.loads((self.folder / "ready.json").read_text()))
            self.assertEqual(len({r["serial"] for r in records}), 3)
            self.assertEqual(len({r[t] for t in ("usbip", "usbredir") for r in records}), 6)
            a, b, _ = records
            self.assertEqual(a["firmware"], 1028)
            self.assertTrue(control(a["control"], {"cmd": "fault", "name": "silent"})["ok"])
            self.assertTrue(control(a["control"], {"cmd": "state"})["faults"])
            self.assertFalse(control(b["control"], {"cmd": "state"})["faults"])
            self.assertEqual(control(a["control"], {"cmd": "restart"})["starts"], 2)
            self.assertEqual(control(b["control"], {"cmd": "state"})["starts"], 1)
            with self.assertRaises(BlockingIOError), lab(self.folder, ["d5next"]):
                self.fail("overlapping session")
            for row in records:
                with socket.create_connection(("127.0.0.1", row["usbip"]), timeout=2) as sock:
                    sock.sendall(OP_HEADER.pack(USBIP_VERSION, OP_REQ_DEVLIST, 0))
                    recv_exact(sock, OP_HEADER.size + 4)
                    info = RECORD.unpack(recv_exact(sock, RECORD.size))
                    self.assertEqual(info[5:7], (0x0c70, profile(row["model"])["pid"]))
        self.assertFalse((self.folder / "ready.json").exists())
        self.assertFalse(list(self.folder.glob("*.sock")))

    def test_failed_start_unwinds_all_sockets(self):
        with self.assertRaises(ValueError), lab(self.folder, ["quadro", "../octo"]):
            self.fail("unknown model")
        self.assertFalse((self.folder / "ready.json").exists())
        self.assertFalse(list(self.folder.glob("*.sock")))

    def test_contracts_reject_bad_reports_and_out_of_range_offsets(self):
        with self.assertRaises(ValueError):
            check_report("quadro", "status", {"id": 1, "length": 10}, bytes([1]))
        spec = {"fans": 4, "settings": {"id": 3, "length": 961}, "save": "feature-02",
                "fields": [{"key": "fan{}.power", "encoding": "u16be", "count": 4,
                            "offset": 55, "stride": 85, "min": 0, "max": 10000}]}
        check_controls("quadro", spec)
        spec["fields"][0]["stride"] = 400
        with self.assertRaises(ValueError):
            check_controls("quadro", spec)
