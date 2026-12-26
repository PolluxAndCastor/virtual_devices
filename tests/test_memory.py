import tempfile
import unittest
from pathlib import Path

from virtual_octo import fixture
from virtual_octo.memory import FACTORY_NAMES, Flash, Memory, Rules, factory_names_report
from virtual_octo.reports import SAVE_REPORT, parse_names, sealed

DUMP_SETTINGS = fixture("feature-03.bin")
DUMP_NAMES = fixture("feature-08.bin")
DUMP_STARTS = 4222
DUMP_OPERATING = 53169021
DUMP_CHECKSUM = 0x119C
PRESET_FAN_8 = 0x2AE
PROFILE = 0x65C
SLOT_FAN_8 = 0x0AB
SECOND = 1000
STEP = 1200 * SECOND


def changed(report: bytes, offset: int, data: bytes) -> bytes:
    edited = bytearray(report)
    edited[offset:offset + len(data)] = data
    return sealed(bytes(edited))


def preset(percent: int) -> bytes:
    return changed(DUMP_SETTINGS, PRESET_FAN_8, (percent * 100).to_bytes(2, "big"))


def crc(report: bytes) -> int:
    return int.from_bytes(report[-2:], "big")


def renamed(text: str) -> bytes:
    return changed(DUMP_NAMES, SLOT_FAN_8, text.encode().ljust(24, b"\0"))


def started(rules: Rules = Rules(), path: Path | None = None) -> Memory:
    memory = Memory(Flash.from_dump(), rules, path)
    memory.power_on(0)
    return memory


def restarted(memory: Memory, at_ms: int, **faults: bool) -> None:
    memory.power_cut(at_ms)
    memory.power_on(at_ms, **faults)


class FactoryStateTest(unittest.TestCase):
    def test_the_dump_is_the_factory_flash(self):
        flash = Flash.from_dump()
        self.assertEqual(flash.settings, DUMP_SETTINGS)
        self.assertEqual(flash.names, DUMP_NAMES)
        self.assertEqual((flash.starts, flash.operating_seconds), (DUMP_STARTS, DUMP_OPERATING))
        self.assertTrue(flash.names_valid)
        self.assertEqual(flash.older, [])

    def test_power_on_serves_the_flash_copy(self):
        memory = started()
        self.assertEqual(memory.settings, DUMP_SETTINGS)
        self.assertEqual(memory.names, DUMP_NAMES)
        self.assertEqual(memory.parsed.raw, DUMP_SETTINGS)
        self.assertEqual(memory.saved_checksum(0), DUMP_CHECKSUM)
        self.assertEqual(memory.profile(), 1)

    def test_factory_names_hold_the_seen_texts(self):
        self.assertEqual(len(FACTORY_NAMES), 42)
        self.assertEqual(FACTORY_NAMES[4:8], ("Fan 5 ", "Fan 6 ", "Fan 7 ", "Fan 8 "))
        self.assertEqual(FACTORY_NAMES[20], "Sensor 1")
        self.assertEqual(FACTORY_NAMES[25], " ")
        report = factory_names_report()
        self.assertEqual(report[:3], DUMP_NAMES[:3])
        self.assertEqual(parse_names(report), list(FACTORY_NAMES))


class RamAndFlashTest(unittest.TestCase):
    def test_a_settings_write_acts_at_once_in_ram_only(self):
        memory = started()
        written = preset(1)
        self.assertTrue(memory.write_settings(written, 100))
        self.assertEqual(memory.settings, written)
        self.assertEqual(memory.parsed.raw, written)
        self.assertEqual(memory.flash.settings, DUMP_SETTINGS)

    def test_a_power_cut_loses_unsaved_settings(self):
        memory = started()
        memory.write_settings(preset(1), 100)
        restarted(memory, 5 * SECOND)
        self.assertEqual(memory.settings, DUMP_SETTINGS)
        self.assertEqual(memory.parsed.raw, DUMP_SETTINGS)

    def test_a_save_keeps_settings_and_names_through_a_power_cut(self):
        memory = started()
        memory.write_settings(preset(1), 100)
        memory.write_names(renamed("Header 8"), 200)
        self.assertTrue(memory.save(SAVE_REPORT, 300))
        restarted(memory, 5 * SECOND)
        self.assertEqual(memory.settings, preset(1))
        self.assertEqual(memory.names, renamed("Header 8"))

    def test_an_unsaved_names_write_leaves_factory_names_after_a_cut(self):
        memory = started()
        memory.write_names(renamed("Saved"), 100)
        memory.save(SAVE_REPORT, 200)
        memory.write_settings(preset(1), 300)
        memory.save(SAVE_REPORT, 400)
        self.assertTrue(memory.write_names(renamed("Unsaved"), 500))
        self.assertEqual(memory.names, renamed("Unsaved"))
        self.assertFalse(memory.flash.names_valid)
        restarted(memory, 5 * SECOND)
        self.assertEqual(memory.names, factory_names_report())
        self.assertEqual(memory.settings, preset(1))
        restarted(memory, 10 * SECOND)
        self.assertEqual(memory.names, factory_names_report())

    def test_a_save_straight_after_a_names_write_keeps_the_names(self):
        memory = started()
        memory.write_names(renamed("Header 8"), 100)
        memory.save(SAVE_REPORT, 100)
        self.assertTrue(memory.flash.names_valid)
        restarted(memory, 5 * SECOND)
        self.assertEqual(memory.names, renamed("Header 8"))

    def test_old_settings_and_factory_names_on_demand(self):
        memory = started()
        memory.write_settings(preset(1), 100)
        memory.save(SAVE_REPORT, 200)
        memory.write_settings(preset(2), 300)
        memory.save(SAVE_REPORT, 400)
        self.assertEqual(memory.flash.older, [DUMP_SETTINGS, preset(1)])
        restarted(memory, 5 * SECOND, old_settings=True, factory_names=True)
        self.assertEqual(memory.settings, preset(1))
        self.assertEqual(memory.names, factory_names_report())
        self.assertEqual(memory.saved_checksum(5 * SECOND), crc(preset(1)))
        self.assertEqual(memory.flash.settings, preset(2))


class RefusalTest(unittest.TestCase):
    def assert_refused(self, memory: Memory, settings: bytes = b"", names: bytes = b"") -> None:
        before = (memory.settings, memory.names, memory.saved_checksum(100), memory.flash.names_valid)
        if settings:
            self.assertFalse(memory.write_settings(settings, 100))
        if names:
            self.assertFalse(memory.write_names(names, 100))
        after = (memory.settings, memory.names, memory.saved_checksum(100), memory.flash.names_valid)
        self.assertEqual(after, before)

    def test_bad_settings_are_refused(self):
        memory = started()
        bad_crc = bytearray(preset(1))
        bad_crc[-1] ^= 0xFF
        self.assert_refused(memory, settings=bytes(bad_crc))
        self.assert_refused(memory, settings=preset(1)[:-1])
        self.assert_refused(memory, settings=changed(DUMP_SETTINGS, 0x01, b"\x00\x03"))
        self.assert_refused(memory, settings=b"\x08" + preset(1)[1:])

    def test_bad_names_are_refused(self):
        memory = started()
        bad_crc = bytearray(renamed("Header 8"))
        bad_crc[-2] ^= 0xFF
        self.assert_refused(memory, names=bytes(bad_crc))
        self.assert_refused(memory, names=renamed("Header 8") + b"\0")

    def test_each_check_can_be_switched_off(self):
        memory = started(Rules(check_checksum=False, check_structure=False))
        bad_crc = bytearray(changed(DUMP_SETTINGS, 0x01, b"\x00\x03"))
        bad_crc[-1] ^= 0xFF
        self.assertTrue(memory.write_settings(bytes(bad_crc), 100))
        self.assertEqual(memory.settings, bytes(bad_crc))
        memory = started(Rules(check_length=False))
        self.assertTrue(memory.write_names(sealed(DUMP_NAMES + b"\0\0"), 100))

    def test_only_the_known_save_bytes_save(self):
        memory = started()
        memory.write_settings(preset(1), 100)
        self.assertFalse(memory.save(sealed(b"\x02\x00\x00\x00\x01\x00\x00\x00\x00\x00\x00"), 200))
        self.assertFalse(memory.save(SAVE_REPORT[:-1] + b"\x00", 200))
        self.assertEqual(memory.flash.settings, DUMP_SETTINGS)
        loose = started(Rules(save_exact=False))
        loose.write_settings(preset(1), 100)
        self.assertTrue(loose.save(SAVE_REPORT[:-1] + b"\x00", 200))
        self.assertEqual(loose.flash.settings, preset(1))


class SavedChecksumTest(unittest.TestCase):
    def test_the_bench_run_b1(self):
        memory = started()
        self.assertEqual([crc(preset(n)) for n in (1, 2, 3)], [0x5C1F, 0x8A9A, 0xEA8A])
        memory.write_settings(preset(1), 100)
        self.assertEqual(memory.saved_checksum(100), DUMP_CHECKSUM, "R:b1 step 1")
        memory.write_settings(preset(2), 200)
        self.assertEqual(memory.saved_checksum(200), 0x5C1F, "R:b1 step 2")
        memory.write_settings(preset(3), 300)
        self.assertEqual(memory.saved_checksum(300), 0x8A9A, "R:b1 step 3")
        memory.write_names(renamed("Fan 8 T"), 400)
        self.assertEqual(memory.saved_checksum(400), 0x8A9A, "R:b1 step 4")
        memory.save(SAVE_REPORT, 1000)
        self.assertEqual(memory.saved_checksum(1020), 0xEA8A, "P:58, first report as early as 20 ms")
        memory.tick(1500)
        self.assertEqual(memory.saved_checksum(1500), 0xEA8A, "R:b1 step 5")
        self.assertEqual(memory.saved_checksum(9999), 0xEA8A)

    def test_the_save_only_rule_keeps_it_until_a_save(self):
        memory = started(Rules(checksum_rule="save-only", checksum_delay_ms=0))
        memory.write_settings(preset(1), 100)
        memory.write_settings(preset(2), 200)
        self.assertEqual(memory.saved_checksum(200), DUMP_CHECKSUM)
        memory.save(SAVE_REPORT, 300)
        self.assertEqual(memory.saved_checksum(300), crc(preset(2)))

    def test_a_start_shows_the_settings_in_force(self):
        memory = started()
        memory.write_settings(preset(1), 100)
        memory.save(SAVE_REPORT, 200)
        memory.write_settings(preset(2), 300)
        restarted(memory, 400)
        self.assertEqual(memory.saved_checksum(400), crc(preset(1)))


class ProfileTest(unittest.TestCase):
    def test_the_profile_is_the_byte_in_force(self):
        memory = started()
        self.assertTrue(memory.write_settings(changed(DUMP_SETTINGS, PROFILE, b"\x03"), 100))
        self.assertEqual(memory.profile(), 3)
        self.assertEqual(memory.parsed.profile, 3)

    def test_a_switch_lasts_only_with_its_save(self):
        memory = started()
        memory.write_settings(changed(DUMP_SETTINGS, PROFILE, b"\x02"), 100)
        restarted(memory, 5 * SECOND)
        self.assertEqual(memory.profile(), 1)
        memory.write_settings(changed(DUMP_SETTINGS, PROFILE, b"\x04"), 6 * SECOND)
        memory.save(SAVE_REPORT, 10 * SECOND)
        restarted(memory, 15 * SECOND)
        self.assertEqual(memory.profile(), 4)


class CountersTest(unittest.TestCase):
    def test_a_start_adds_one_start_and_one_operating_second(self):
        memory = started()
        self.assertEqual(memory.starts(), DUMP_STARTS + 1)
        self.assertEqual(memory.operating_seconds(0), DUMP_OPERATING + 1)
        for _ in range(3):
            restarted(memory, 1000)
            self.assertEqual((memory.operating_seconds(1000) - memory.starts()) % 1200, 1199)
        self.assertEqual(memory.starts(), DUMP_STARTS + 4)

    def test_uptime_counts_tenths_from_each_start(self):
        memory = Memory(Flash.from_dump())
        memory.power_on(5000)
        self.assertEqual(memory.uptime(5000), 0)
        self.assertEqual(memory.uptime(5099), 0)
        self.assertEqual(memory.uptime(5100), 1)
        self.assertEqual(memory.uptime(5000 + 782145 * 100), 782145)
        restarted(memory, 9000)
        self.assertEqual(memory.uptime(9050), 0)

    def test_operating_seconds_step_by_1200_and_lose_the_part_at_a_cut(self):
        memory = started()
        base = DUMP_OPERATING + 1
        self.assertEqual(memory.operating_seconds(STEP - 1), base)
        memory.tick(STEP)
        self.assertEqual(memory.operating_seconds(STEP), base + 1200)
        self.assertEqual(memory.flash.operating_seconds, base + 1200)
        self.assertEqual(memory.operating_seconds(3 * STEP - 25), base + 2400)
        memory.power_cut(3 * STEP - 25)
        self.assertEqual(memory.flash.operating_seconds, base + 2400)
        memory.power_on(3 * STEP + 1_800_000)
        self.assertEqual(memory.operating_seconds(3 * STEP + 1_800_000), base + 2401)


class FlashFileTest(unittest.TestCase):
    def test_the_flash_file_carries_flash_across_launches(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "flash.json"
            memory = started(path=path)
            self.assertEqual(Flash.load(path).starts, DUMP_STARTS + 1)
            memory.write_settings(preset(1), 100)
            memory.save(SAVE_REPORT, 200)
            memory.write_settings(preset(2), 300)
            memory.write_names(renamed("Unsaved"), 400)
            memory.power_cut(500)
            flash = Flash.load(path)
            self.assertEqual(flash, memory.flash)
            self.assertEqual(flash.settings, preset(1))
            self.assertEqual(flash.older, [DUMP_SETTINGS])
            self.assertFalse(flash.names_valid)
            relaunched = Memory(flash, path=path)
            relaunched.power_on(0)
            self.assertEqual(relaunched.settings, preset(1))
            self.assertEqual(relaunched.names, factory_names_report())
            self.assertEqual(relaunched.starts(), DUMP_STARTS + 2)
            self.assertEqual(Flash.load(path), relaunched.flash)


if __name__ == "__main__":
    unittest.main()
