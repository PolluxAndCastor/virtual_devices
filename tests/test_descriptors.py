import unittest

from virtual_octo import SERIAL, fixture
from virtual_octo.descriptors import OK, STALL, Descriptors, Reply, Setup, UsbState

RECORDED_ANSWERS = [
    ("80 06 0F00 0000 00FF", "descriptors/bos.bin"),
    ("80 06 0300 0000 00FF", "descriptors/string0.bin"),
    ("80 06 0301 0409 00FF", "descriptors/string1.bin"),
    ("80 06 0302 0409 00FF", "descriptors/string2.bin"),
    ("80 06 0303 0409 00FF", "descriptors/string3.bin"),
    ("80 06 0304 0409 00FF", "descriptors/string4.bin"),
    ("80 06 0305 0409 00FF", "descriptors/string5.bin"),
    ("80 06 03EE 0000 00FF", "descriptors/string0xEE.bin"),
    ("C0 07 0000 0007 00B2", "descriptors/msos20.bin"),
    ("C0 07 0000 0004 0010", "descriptors/msos10-compat-hdr.bin"),
    ("C0 07 0000 0004 00FF", "descriptors/msos10-compat.bin"),
    ("C1 07 0000 0005 00FF", "descriptors/msos10-props-if0.bin"),
    ("C0 07 0000 0005 00FF", "descriptors/msos10-props-dev.bin"),
    ("80 00 0000 0000 0002", "descriptors/status-device.bin"),
    ("80 08 0000 0000 0001", "descriptors/configuration.bin"),
]
RECORDED_STALLS = ["80 06 0600 0000 000A", "80 06 0700 0000 00FF"]


def setup(text: str) -> Setup:
    request_type, request, value, index, length = (int(word, 16) for word in text.split())
    return Setup(request_type, request, value, index, length)


class DescriptorsTest(unittest.TestCase):
    def setUp(self):
        self.descriptors = Descriptors(SERIAL)
        self.usb = UsbState()

    def ask(self, text: str, data: bytes = b"") -> Reply | None:
        return self.descriptors.answer(setup(text), data, self.usb)

    def assertStalls(self, text: str):
        self.assertEqual(self.ask(text), Reply(STALL), text)

    def assertAcked(self, text: str):
        self.assertEqual(self.ask(text), Reply(OK), text)

    def test_every_recorded_answer_is_the_fixture_byte_for_byte(self):
        for request, name in RECORDED_ANSWERS:
            with self.subTest(request=request):
                self.assertEqual(self.ask(request), Reply(OK, fixture(name)))

    def test_requests_the_device_stalled_stall(self):
        for request in RECORDED_STALLS:
            self.assertStalls(request)

    def test_device_and_configuration_are_the_dumped_bytes(self):
        recorded = fixture("usb-descriptors.bin")
        self.assertEqual(self.descriptors.device + self.descriptors.configuration, recorded)
        self.assertEqual(self.ask("80 06 0100 0000 0012").data, recorded[:18])
        self.assertEqual(self.ask("80 06 0200 0000 00FF").data, recorded[18:])
        self.assertEqual(self.descriptors.hid, recorded[0x43:0x4C])

    def test_hid_and_report_descriptors_come_from_interface_one(self):
        report = fixture("hid-report-descriptor-hidraw5.bin")
        self.assertEqual(self.descriptors.report, report)
        self.assertEqual(int.from_bytes(self.descriptors.hid[7:9], "little"), len(report))
        self.assertEqual(self.ask("81 06 2200 0001 003C").data, report)
        self.assertEqual(self.ask("81 06 2200 0001 007C").data, report)
        self.assertEqual(self.ask("81 06 2100 0001 0009").data, self.descriptors.hid)
        self.assertStalls("81 06 2200 0000 003C")

    def test_linux_enumeration_gets_answers_of_the_asked_lengths(self):
        for request, length in [("80 06 0100 0000 0040", 18), ("80 06 0F00 0000 0005", 5),
                                ("80 06 0F00 0000 0021", 33), ("80 06 0200 0000 0009", 9),
                                ("80 06 0200 0000 0041", 65), ("80 06 0300 0000 00FF", 4),
                                ("80 06 0302 0409 00FF", 10), ("80 06 0301 0409 00FF", 56),
                                ("80 06 0303 0409 00FF", 24), ("80 06 0303 0409 0002", 2)]:
            reply = self.ask(request)
            self.assertEqual((reply.kind, len(reply.data)), (OK, length), request)
        self.assertEqual(self.ask("80 06 0200 0000 0009").data[2:4], b"\x41\x00")

    def test_the_serial_string_follows_the_serial(self):
        self.assertEqual(self.descriptors.string(3, 0x0409), fixture("descriptors/string3.bin"))
        other = Descriptors("12345-00042").string(3, 0x0409)
        self.assertEqual(other, bytes([24, 3]) + "12345-00042".encode("utf-16-le"))

    def test_absent_descriptors_stall(self):
        for request in ["80 06 0306 0409 00FF", "80 06 0201 0000 00FF", "80 06 0400 0000 00FF",
                        "80 06 0500 0000 00FF", "80 06 0B00 0000 00FF", "81 06 2300 0001 00FF"]:
            self.assertStalls(request)

    def test_msos20_set_binds_winusb_to_interface_zero(self):
        msos = self.ask("C0 07 0000 0007 00FF").data
        self.assertEqual(len(msos), int.from_bytes(self.descriptors.bos[0x1D:0x1F], "little"))
        self.assertEqual(self.descriptors.bos[0x1F], 7)
        self.assertEqual(msos[0x12:0x1A], bytes.fromhex("0800 0200 00 00 a000"))
        self.assertEqual(msos[0x1E:0x24], b"WINUSB")
        self.assertIn("{99c4bbb0-e925-4397-afee-981cd0702166}".encode("utf-16-le"), msos)

    def test_other_vendor_requests_stall(self):
        for request in ["C0 07 0000 0006 00FF", "C0 07 0000 0008 0000", "C0 06 0000 0007 00B2",
                        "40 07 0000 0007 0000", "C2 07 0000 0007 00B2"]:
            self.assertStalls(request)

    def test_reports_on_the_hid_interface_go_to_the_device(self):
        for request in ["A1 01 0303 0001 065F", "A1 01 0803 0001 03F5", "A1 01 0101 0001 0147",
                        "21 09 0303 0001 065F", "21 09 0202 0001 000B", "21 09 0203 0001 000B"]:
            self.assertIsNone(self.ask(request), request)
        self.assertStalls("A1 01 0303 0000 065F")
        self.assertStalls("21 09 0303 0000 065F")

    def test_idle_and_protocol_are_acknowledged_and_read_back(self):
        self.assertAcked("21 0A 0000 0001 0000")
        self.assertEqual(self.ask("A1 02 0000 0001 0001").data, b"\x00")
        self.assertAcked("21 0A 7D00 0001 0000")
        self.assertEqual(self.usb.idle_rate, 0x7D)
        self.assertAcked("21 0B 0001 0001 0000")
        self.assertEqual(self.ask("A1 03 0000 0001 0001").data, b"\x01")
        self.assertStalls("21 0A 0000 0000 0000")
        self.assertStalls("21 0B 0002 0001 0000")

    def test_status_of_interfaces_and_endpoints_shows_a_halt(self):
        self.assertEqual(self.ask("81 00 0000 0001 0002").data, b"\0\0")
        self.assertEqual(self.ask("82 00 0000 0083 0002").data, b"\0\0")
        self.assertAcked("02 03 0000 0083 0000")
        self.assertEqual(self.usb.halted, {0x83})
        self.assertEqual(self.ask("82 00 0000 0083 0002").data, b"\x01\0")
        self.assertAcked("02 01 0000 0083 0000")
        self.assertEqual(self.ask("82 00 0000 0083 0002").data, b"\0\0")
        self.assertEqual(self.ask("82 00 0000 0000 0002").data, b"\0\0")
        self.assertStalls("82 00 0000 0084 0002")
        self.assertStalls("81 00 0000 0002 0002")
        self.assertStalls("00 03 0001 0000 0000")

    def test_configuration_and_interfaces_follow_the_host(self):
        self.assertEqual(self.ask("80 08 0000 0000 0001").data, b"\x01")
        self.assertEqual(self.ask("81 0A 0000 0001 0001").data, b"\x00")
        self.assertAcked("01 0B 0000 0000 0000")
        self.assertStalls("01 0B 0001 0001 0000")
        self.usb.halted.add(0x81)
        self.assertAcked("00 09 0000 0000 0000")
        self.assertEqual(self.usb.halted, set())
        self.assertEqual(self.ask("80 08 0000 0000 0001").data, b"\x00")
        self.assertStalls("81 0A 0000 0001 0001")
        self.assertStalls("82 00 0000 0083 0002")
        self.assertStalls("21 0A 0000 0001 0000")
        self.assertAcked("00 09 0001 0000 0000")
        self.assertEqual(self.usb.configuration, 1)
        self.assertStalls("00 09 0002 0000 0000")

    def test_a_reset_keeps_the_configuration_as_the_host_kernel_puts_it_back(self):
        self.usb.halted.add(0x83)
        self.usb.idle_rate = 5
        self.usb.reset()
        self.assertEqual((self.usb.configuration, self.usb.alt, self.usb.halted, self.usb.idle_rate),
                         (1, {0: 0, 1: 0}, set(), 0), "docs/usb.md, usbredir: reset; host.c 803-818")
        self.assertEqual(self.ask("80 06 0100 0000 0012").data, self.descriptors.device)

    def test_other_standard_requests_stall(self):
        for request in ["00 07 0100 0000 0012", "82 0C 0000 0083 0002", "00 03 0002 0000 0000",
                        "83 00 0000 0000 0002", "01 01 0000 0001 0000"]:
            self.assertStalls(request)

    def test_interfaces_and_endpoints_are_read_from_the_configuration(self):
        self.assertEqual(self.descriptors.interfaces(), [(0, 0xFF, 0, 0), (1, 3, 0, 0)])
        self.assertEqual(self.descriptors.endpoints(),
                         [(0x81, 2, 0, 0, 64), (0x02, 2, 0, 0, 64), (0x83, 3, 5, 1, 64)])

    def test_setup_is_eight_little_endian_bytes(self):
        self.assertEqual(Setup.parse(bytes.fromhex("A101030301005F06")), Setup(0xA1, 1, 0x0303, 1, 1631))
        with self.assertRaises(ValueError):
            Setup.parse(b"\x80\x06")


if __name__ == "__main__":
    unittest.main()
