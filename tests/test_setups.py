"""Report sizes and selected values from Coldplate issue 68. See docs/models.md."""

import struct
import tempfile
import unittest
from pathlib import Path

from devices.octo.reports import checksum_ok, i16, u16
from virtual_devices.clock import ManualClock
from virtual_devices.descriptors import OK, STALL
from virtual_devices.lab import lab
from virtual_devices.models import create
from tests.test_lab import request


class ReportedSetups(unittest.TestCase):
    def device(self, key, setup):
        device = create(ManualClock(), key, setup=setup)
        self.addCleanup(device.close)
        return device

    def test_pair_reports_the_same_four_speeds(self):
        controller = self.device("aquaero6", "aquabus")
        expansion = self.device("quadro", "aquabus")
        status = controller.status_report()
        source = expansion.status_report()
        speeds = [u16(source, 0x78 + 13 * i) for i in range(4)]
        self.assertEqual(speeds, [745, 0, 0, 1493])
        self.assertEqual([u16(status, 0x197 + 12 * i) for i in range(4)], speeds)
        self.assertEqual(status[0x75:0x7D], source[0x34:0x3C])
        self.assertEqual(u16(status, 0xFD), 0)
        self.assertEqual(controller.descriptors.hid_interface, 2)
        self.assertEqual(u16(expansion.memory.settings, 6), 522)
        for device in (controller, expansion):
            self.assertEqual(request(device, 3, device.memory.settings, True).kind, STALL)

    def test_two_pumps_have_separate_usb_identities(self):
        with tempfile.TemporaryDirectory() as folder, lab(Path(folder), [], setup="dual-pump") as rows:
            self.assertEqual([r["model"] for r in rows], ["d5next", "d5next", "leakshield", "highflow"])
            self.assertNotEqual(rows[0]["serial"], rows[1]["serial"])
        for key, length in (("d5next", 162), ("leakshield", 837)):
            dev = self.device(key, "dual-pump")
            self.assertEqual(len(dev.status_report()), length)
            self.assertEqual(dev.descriptors.hid_interface, 1)
            self.assertEqual(request(dev, 3, b"\x08").kind, STALL)

    def test_meters_without_an_external_probe(self):
        for setup, flow, temp, offset, alarm in (
            ("dual-pump", 330, 3087, 0, 450),
            ("vision-loop", 1787, 2329, -140, 600),
        ):
            dev = self.device("highflow", setup)
            status = dev.status_report()
            self.assertEqual(struct.unpack_from(">4H", status, 0x51), (flow, flow, temp, 0x7FFF))
            self.assertEqual(u16(status, 0x5B), 0)
            self.assertTrue(checksum_ok(dev.memory.settings))
            self.assertEqual(i16(dev.memory.settings, 0x2B), offset)
            self.assertEqual(u16(dev.memory.settings, 0x29E), alarm)

    def test_vision_is_inventory_only_on_interface_zero(self):
        dev = self.device("vision", "vision-loop")
        self.assertEqual([e[3] for e in dev.descriptors.endpoints()], [0, 1, 2])
        self.assertEqual(dev.control(struct.pack("<BBHHH", 0x80, 6, 0x0F00, 0, 255)).kind, STALL)
        self.assertEqual(dev.control(struct.pack("<BBHHH", 0x80, 6, 0x03EE, 0, 255)).kind, STALL)
        for number, size in enumerate((272, 9, 3)):
            reply = dev.control(struct.pack("<BBHHH", 0x81, 6, 0x2200, number, 512))
            self.assertEqual(reply.kind, OK)
            self.assertIn(bytes((0x85, 1, 0x95, size - 1)) if number else bytes.fromhex("85 01 96 0f 01"), reply.data)
        self.assertEqual(request(dev, 1, b"\x01").kind, STALL)
        self.assertEqual(request(dev, 3, b"\x03").kind, STALL)
        self.assertEqual(dev.status_report(), b"")
