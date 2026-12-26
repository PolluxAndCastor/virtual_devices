import contextlib
import io
import struct
import tempfile
import unittest
from pathlib import Path

from vm import usbpcap


def record(kind, xfer, ep, status, length, setup=b"", data=b"", usec=0, dev=0, ident=0):
    header = struct.pack("<QBBBBHccqiiII", ident, ord(kind), xfer, ep, dev, 0,
                         b"\0" if setup else b"-", b"<", 1000, usec, status, length, 64 + len(data))
    header += (setup or bytes(8)) + bytes(16)
    body = header + data
    return struct.pack("<IIII", 1000, usec, len(body), len(body)) + body


SET_FEATURE_3 = bytes.fromhex("21 09 03 03 01 00 5f 06")
SAVE = bytes.fromhex("21 09 02 02 01 00 0b 00")
QUALIFIER = bytes.fromhex("80 06 00 06 00 00 0a 00")


class QemuCapture(unittest.TestCase):
    def capture(self, records):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "capture.pcap"
        head = struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 4160, 220)
        path.write_bytes(head + b"".join(records))
        return path

    def test_pairs_completions_with_submissions_although_every_id_is_zero(self):
        report = bytes([3]) + bytes(1630)
        path = self.capture([
            record("S", 2, 0x00, 0, 1631, SET_FEATURE_3, report, usec=0),
            record("S", 2, 0x80, 0, 0, QUALIFIER, usec=10),
            record("C", 2, 0x00, 0, 1631, usec=20),
            record("C", 2, 0x80, -121, 10, data=bytes(10), usec=30),
        ])
        items = list(usbpcap.transfers(path))
        self.assertEqual(len(items), 2)
        self.assertEqual(usbpcap.label(items[0]), "SET_REPORT feature 0x03 if1 (interface, wLength 1631)")
        self.assertEqual(items[0]["data"], report)
        self.assertEqual(usbpcap.status_text(items[1]), "STALL/error")
        self.assertEqual(items[1]["data"], b"")

    def test_pending_controls_do_not_mix_devices_or_directions(self):
        path = self.capture([
            record("S", 2, 0, 0, 11, SAVE, b"first", dev=2),
            record("S", 2, 0, 0, 11, SAVE, b"second", dev=3),
            record("S", 2, 0x80, 0, 0, QUALIFIER, dev=2),
            record("C", 2, 0x80, -121, 10, dev=2),
            record("C", 2, 0, 0, 11, dev=3),
            record("C", 2, 0, 0, 11, dev=2),
        ])
        self.assertEqual([item["data"] for item in usbpcap.transfers(path)], [b"", b"second", b"first"])

    def test_status_poll_retries_do_not_leak_into_the_next_transfer(self):
        path = self.capture([record(k, 1, 0x83, 0, 0, ident=7, usec=t)
                             for t, k in enumerate("SSSCSSC")])
        first, second = usbpcap.transfers(path)
        self.assertEqual(first["start"], 0)
        self.assertAlmostEqual(second["start"], 4e-6)

    def test_truncated_capture_is_not_silently_accepted(self):
        path = self.capture([record("S", 2, 0, 0, 11, SAVE), record("C", 2, 0, 0, 11)])
        full = path.read_bytes()
        for size in (12, 32, len(full) - 1):
            path.write_bytes(full[:size])
            with self.assertRaisesRegex(SystemExit, "truncated"):
                list(usbpcap.packets(path))

    def test_an_orphan_bulk_completion_cannot_export_an_old_buffer(self):
        path = self.capture([record("C", 3, 0x02, -121, 2, data=b"old buffer")])
        item, = usbpcap.transfers(path)
        self.assertEqual(item["data"], b"")
        self.assertIn("bulk OUT", usbpcap.label(item))

    def test_a_bulk_id_reused_without_a_logged_completion_keeps_later_payloads_in_place(self):
        first, second, third = (bytes([0x0B, n, 15, 0]).ljust(256, b"\0") for n in (0, 1, 6))
        path = self.capture([
            record("S", 3, 0x02, 0, 364, data=first, ident=0x20),
            record("S", 3, 0x02, 0, 364, data=second, ident=0x40),
            record("C", 3, 0x02, 0, 0, ident=0x40),
            record("S", 3, 0x02, 0, 364, data=third, ident=0x20),
            record("C", 3, 0x02, 0, 0, ident=0x20),
        ])
        items = list(usbpcap.transfers(path))
        self.assertEqual([item["data"] for item in items], [second, third], "W, 26 such ids on 12 Dec 2026")
        self.assertEqual(usbpcap.label(items[1]), "bulk OUT ep2 screen (364 bytes)")

    def test_truncated_report_is_not_exported(self):
        path = self.capture([record("S", 2, 0, 0, 11, SAVE, data=b"short"), record("C", 2, 0, 0, 11)])
        out = path.parent / "writes"
        with self.assertRaisesRegex(SystemExit, "truncated write"):
            usbpcap.writes(type("Args", (), {"file": path, "outdir": out}))
        self.assertEqual(list(out.iterdir()), [])

    def test_writes_keeps_each_report_sent_to_the_device_in_order(self):
        save = bytes.fromhex("02 00 00 00 02 00 00 00 00 34 c6")
        path = self.capture([
            record("S", 2, 0x00, 0, 11, SAVE, save),
            record("C", 2, 0x00, 0, 11),
            record("S", 2, 0x00, 0, 11, SAVE, save),
            record("C", 2, 0x00, -121, 11, data=b"old buffer"),
            record("S", 3, 0x02, 0, 2, data=b"\xc8\x64"),
            record("C", 3, 0x02, 0, 2),
        ])
        out = path.parent / "writes"
        args = type("Args", (), {"file": path, "outdir": out})
        with contextlib.redirect_stdout(io.StringIO()):
            usbpcap.writes(args)
        files = sorted(p.name for p in out.iterdir())
        self.assertEqual(len(files), 3)
        self.assertIn("set-output-02-ok", files[0])
        self.assertIn("set-output-02-STALL-error", files[1])
        self.assertEqual((out / files[1]).read_bytes(), save)
        self.assertIn("bulk-c8-ok", files[2])
        self.assertEqual((out / files[0]).read_bytes(), save)


if __name__ == "__main__":
    unittest.main()
