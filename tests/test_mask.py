"""The recorder follows the shared rules in tests/vectors/mask.json. All serial numbers and names there are made up."""

import json
import unittest
from pathlib import Path

from recorder.mask import Mask, Place, readable, stops
from virtual_devices.recorded import FIXTURES

VECTORS = json.loads((Path(__file__).parent / "vectors/mask.json").read_text())


class Vectors(unittest.TestCase):
    def test_every_case_gives_the_same_bytes_places_and_reason(self):
        for case in VECTORS["cases"]:
            with self.subTest(case["name"]):
                mask = Mask(case["serials"], case["unit"])
                data = [bytes.fromhex(report) for report in case["input"]]
                if case["what"] in ("status", "feature"):
                    made, changed, kept = mask.reports(data, [Place(**place) for place in case["places"]], case["what"] == "status")
                else:
                    made, changed, kept = [mask.usb_serial(d) if case["what"] == "usb-serial" else mask.file(d) for d in data], [], None
                self.assertEqual([made and [report.hex() for report in made], changed, kept],
                                 [case["expected"], case["changed"], case["kept_back"]])

    def test_words_of_this_computer_and_mail_addresses_are_found(self):
        for stop in VECTORS["stops"]:
            with self.subTest(stop["name"]):
                self.assertEqual(stops(bytes.fromhex(stop["input"]), stop["words"].values()), stop["stops"])

    def test_a_short_accented_or_foreign_name_is_listed_for_the_owner(self):
        for name, *codes in (("Jan", "utf-8"), ("J\u00f6rg", "utf-8", "iso-8859-15", "utf-16-le"), ("Zo\u00eb PC", "utf-8", "utf-16-be"),
                             ("\u0415\u0432\u0430 \u0421\u043c\u0438\u0440\u043d\u043e\u0432\u0430", "utf-8", "utf-16-le"),
                             ("\u0395\u03c5\u03b1", "utf-8")):
            for code in codes:
                with self.subTest(name, code=code):
                    self.assertIn(name, readable(b"\5" + bytes(20) + name.encode(code) + bytes(20)))

    def test_the_values_of_recorded_settings_do_not_look_like_names(self):
        for folder in ("highflow-1017", "octo-1020", "vision-1018"):
            self.assertEqual(readable((FIXTURES / folder / "feature-03.bin").read_bytes()), set())


if __name__ == "__main__":
    unittest.main()
