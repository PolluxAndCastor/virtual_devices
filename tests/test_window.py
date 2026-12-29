import unittest

from virtual_octo import fixture
from virtual_octo.descriptors import OK, STALL
from virtual_octo.reports import SAVE_REPORT
from vm.window import compare_windows, patched, verified_transfer


class WindowTransfers(unittest.TestCase):
    # Preset and flow edits as X.96 made them on the virtual OCTO 1021 (docs/usb.md, The Windows software).
    def setUp(self):
        self.preset = patched(fixture("feature-03.bin"), 686, b"\x0e\x74")
        self.write = (b"\x21\x09\x03", self.preset, OK)
        self.read = (b"\xa1\x01\x03", self.preset, OK)
        self.save = (b"\x21\x09\x02", SAVE_REPORT, OK)

    def test_confirmation_must_come_between_the_write_and_save(self):
        verified_transfer([self.write, self.read, self.save], self.preset)
        for bad in (
            [self.write, self.save, self.read],
            [self.read, self.write, self.save],
            [self.write, self.read],
            [self.write, self.read, self.save, self.save],
            [self.write, (self.read[0], self.preset, STALL), self.save],
            [self.write, (self.read[0], fixture("feature-03.bin"), OK), self.save],
            [self.write, self.read, (self.save[0], SAVE_REPORT, STALL)],
        ):
            with self.subTest(count=len(bad)), self.assertRaises(ValueError):
                verified_transfer(bad, self.preset)

    def test_only_observed_windows_side_effects_are_allowed(self):
        # X.96 preset edit on the virtual OCTO, documented in docs/usb.md.
        recorded = self.preset
        for offset in [25, 34, 52, 61, 70]:
            recorded = patched(recorded, offset, b"\x05\x78")
        recorded = patched(patched(recorded, 335, b"\x0e\xee"), 341, b"\x1f\x89")
        compare_windows("power", self.preset, recorded)
        for other in (self.preset, patched(recorded, 10, b"\xff\xce"),
                      patched(recorded, 686, b"\x00\x00")):
            with self.assertRaises(ValueError):
                compare_windows("power", self.preset, other)

        correction = patched(fixture("feature-03.bin"), 8, b"\xff\xce")
        flow = patched(recorded, 686, correction[686:688])
        flow = patched(patched(flow, 8, b"\xff\xce"), 6, b"\x00\xa7")
        compare_windows("flow", correction, flow)
        with self.assertRaises(ValueError):
            compare_windows("flow", patched(correction, 6, b"\x00\xa7"), flow)
