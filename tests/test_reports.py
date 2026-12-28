import dataclasses
import json
import unittest
from pathlib import Path

from virtual_octo import SERIAL, fixture
from virtual_octo.reports import (
    FAN_BASES, NAMES_LEN, FanStatus, QUERY, SAVE_REPORT, SCREEN_LEN, SETTINGS_LEN, STATUS_LEN, PacketError,
    ScreenPacket, Settings, build_names, build_overrides, build_settings, build_software_sensors, build_status,
    checksum_ok, crc16_usb, i16, is_query, is_save, parse_names, parse_overrides, parse_screen,
    parse_software_sensors, parse_sound, parse_status, query_answer, sealed, serial_halves, u16,
)

VECTORS = json.loads((Path(__file__).resolve().parent.parent / "fixtures" / "golden" / "vectors.json")
                     .read_text())["vectors"]
F03, F08, IN01 = fixture("feature-03.bin"), fixture("feature-08.bin"), fixture("input-01.bin")
NEUTRAL = ((0, 0, 1000),) * 10
LED_RECORDS, LED_RECORD_LEN = 0x307, 70

STATUS_UNKNOWN = {*range(0x01, 0x03), *range(0x09, 0x0D), *range(0x11, 0x14), 0x20, *range(0x33, 0x3D),
                  *range(0x135, 0x137), *range(0x139, 0x13B), *range(0x13D, 0x147)}

SETTINGS_FIELDS = {
    "settings-fan8-preset": ("channels.7.preset", 3700),
    "settings-fan8-mode-follow": ("channels.7.mode", 9),
    "settings-fan8-mode-curve": ("channels.7.mode", 2),
    "settings-fan8-min": ("fans.7.minimum", 1000),
    "settings-fan8-max": ("fans.7.maximum", 9000),
    "settings-fan8-fallback": ("fans.7.fallback", 5000),
    "settings-fan8-chart-max": ("fans.7.chart_rpm", 2100),
    "settings-fan8-hold-min": ("fans.7.hold_minimum", True),
    "settings-fan8-start-boost": ("fans.7.start_boost", True),
    "settings-fan8-source-none": ("channels.7.source", 0xFFFF),
    "settings-fan8-target": ("channels.7.target", 3550),
    "settings-fan8-p": ("channels.7.p", 1234),
    "settings-fan8-i": ("channels.7.i", 987),
    "settings-fan8-d": ("channels.7.d", 123),
    "settings-fan8-reset": ("channels.7.reset", 125),
    "settings-fan8-hysteresis": ("channels.7.hysteresis", 50),
    "settings-fan8-startup": ("channels.7.startup", 2750),
    "settings-fan8-p1-temp": ("channels.7.curve.0", (2730, 0)),
    "settings-fan8-p1-power": ("channels.7.curve.0", (0, 350)),
    "settings-fan8-p16-temp": ("channels.7.curve.15", (4440, 0)),
    "settings-fan8-p16-power": ("channels.7.curve.15", (0, 9900)),
    "settings-sensor2-offset": ("sensor_offsets.1", -250),
    "settings-flow-correction": ("flow_correction", -500),
    "settings-pulses-10": ("pulses", 10),
    "settings-pulses-1000": ("pulses", 1000),
    "settings-sensor1-offset-min": ("sensor_offsets.0", -1500),
    "settings-strips-off": ("strip_flags", 2),
    "settings-led6-first": None,
    "settings-led12-colour6-value": None,
    "settings-signal-output": ("signal_output", 2),
    "settings-alarm-temp1": ("alarm_switches", 0x0100),
    "settings-alarm-fan2": ("alarm_switches", 0x0002),
    "settings-alarm-flow": ("alarm_switches", 0x1000),
    "settings-alarm-limit-temp2": ("temperature_limits.1", 4500),
    "settings-alarm-limit-flow": ("flow_limit", 400),
    "settings-profile": ("profile", 2),
    "settings-alarms-all": ("alarm_switches", 0x1FFF),
    "settings-alarm-fan8": ("alarm_switches", 0x0080),
    "brightness-0_0": ("brightness", 0),
    "brightness-10_0": ("brightness", 26),
    "brightness-30_0": ("brightness", 76),
    "brightness-50_0": ("brightness", 127),
    "brightness-99_5": ("brightness", 254),
    "brightness-100_0": ("brightness", 255),
}
PULSES = {1: (144, 148, 147, 151), 2: (164, 173, 167, 177), 3: (153, 159, 157, 163),
          4: (256, 256, 262, 262), 5: (509, 509, 522, 522)}
SETTINGS_FIELDS.update({f"settings-pulses-{s}-{c}": ("pulses", PULSES[s][c - 1])
                        for s in PULSES for c in range(1, 5)})

SOFTWARE_SENSOR_WORDS = {
    "bulk-sw-03": ((12, 123), (4, 6)),
    "bulk-sw-04": ((-32766, 32766), (0, 0)),
    "sw-value-01": ((2550,), (3,)), "sw-value-02": ((32766,), (3,)), "sw-value-03": ((-32766,), (3,)),
    "sw-value-04": ((123,), (3,)), "sw-value-05": ((29,), (3,)), "sw-value-06": ((-4525,), (3,)),
    "sw-value-07": ((3538,), (5,)), "sw-value-08": ((12,), (7,)), "sw-value-09": ((26,), (0,)),
    "sw-value-10": ((123,), (6,)), "sw-value-11": ((7404,), (6,)), "sw-value-12": ((467,), (6,)),
    "sw-value-13": ((28027,), (6,)), "sw-value-14": ((3777,), (3,)), "sw-value-15": ((4444,), (3,)),
    "sw-value-16": ((2685,), (3,)),
    "bulk-sw-01": ((3538,), (5,)),
    "bulk-sw-02": ((123, 26, 12), (3, 0, 7)),
}
OVERRIDES = {
    "bulk-ov-01": {},
    "bulk-ov-02": {7: (100, 0, 1000)},
    "bulk-ov-03": {7: (100, 100, 2000)},
    "bulk-ov-04": {8: (0, 0, 1235)},
    "bulk-ov-05": {7: (150, -1000, 1200)},
    "bulk-ov-06": {9: (0, 0, 500)},
    "bulk-ov-07": {7: (2080, 2080, 208), 8: (0, 0, 208)},
}


def vectors(*kinds: str) -> list[dict]:
    return [v for v in VECTORS if v["kind"] in kinds]


def raw(text: str) -> bytes:
    return bytes.fromhex(text)


def offset(text: str) -> int:
    return int(text, 16) if text.startswith("0x") else int(text)


def laid_over(base: bytes, fields: list[dict], seal: bool = True) -> bytes:
    report = bytearray(base)
    for item in fields:
        at = offset(item["offset"])
        report[at:at + len(raw(item["hex"]))] = raw(item["hex"])
    return sealed(report) if seal else bytes(report)


def blank_settings(profile: int = 0) -> bytes:
    report = bytearray(SETTINGS_LEN)
    report[0], report[2], report[0x65C] = 0x03, 0x02, profile
    return sealed(report)


def settings_base(vector: dict) -> bytes:
    if vector["base"].startswith("the device's settings"):
        return F03
    if vector["base"].startswith("session.rs FakePort"):
        return blank_settings(profile=1)
    return blank_settings()


def path_get(value, path: str):
    for part in path.split("."):
        value = value[int(part)] if part.isdigit() else getattr(value, part)
    return value


def path_replaced(value, path: str, new):
    head, _, rest = path.partition(".")
    inner = path_get(value, head)
    new = path_replaced(inner, rest, new) if rest else new
    if head.isdigit():
        items = list(value)
        items[int(head)] = new
        return tuple(items)
    return dataclasses.replace(value, **{head: new})


class ChecksumTest(unittest.TestCase):
    def test_crc16_usb_has_the_check_value(self):
        self.assertEqual(crc16_usb(b"123456789"), 0xB4C8)

    def test_the_dump_and_the_recorded_packets_carry_their_checksums(self):
        self.assertEqual(crc16_usb(F03[1:-2]), 0x119C)
        self.assertEqual(crc16_usb(F08[1:-2]), 0xF3A4)
        self.assertEqual(SAVE_REPORT[-2:], b"\x34\xC6")
        self.assertTrue(all(checksum_ok(packet) for packet in (F03, F08, SAVE_REPORT)))
        self.assertEqual(sealed(F03), F03)
        self.assertEqual(build_overrides(NEUTRAL)[-2:], b"\x18\x0A")

    def test_the_status_report_carries_no_checksum(self):
        self.assertEqual(crc16_usb(IN01[1:0x145]), 0x1732)
        self.assertFalse(checksum_ok(IN01))

    def test_serial_halves_take_only_two_16_bit_numbers(self):
        self.assertEqual(serial_halves(SERIAL), (10000, 1))
        self.assertEqual(serial_halves("12345-00042"), (12345, 42))
        for text in ("99999-00001", "1234-00001", "10000_00001", "10000-00001 "):
            with self.assertRaises(PacketError):
                serial_halves(text)


class SettingsTest(unittest.TestCase):
    def test_the_dump_parses_and_builds_back_byte_for_byte(self):
        settings = Settings.parse(F03)
        self.assertEqual(build_settings(settings), F03)

    def test_every_field_is_written_from_its_value(self):
        settings = Settings.parse(F03)
        bare = build_settings(dataclasses.replace(settings, raw=bytes(SETTINGS_LEN)))
        unknown = {*range(0x03, 0x06), 0x302, 0x303, *range(LED_RECORDS, 0x64F), 0x65D, 0x65E}
        for at in range(SETTINGS_LEN):
            if at not in unknown:
                self.assertEqual(bare[at], F03[at], hex(at))

    def test_the_dump_reads_as_the_protocol_notes_say(self):
        settings = Settings.parse(F03)
        self.assertEqual((settings.structure, settings.pulses, settings.flow_correction), (2, 169, 0))
        self.assertEqual(settings.sensor_offsets, (0, 0, 0, 0))
        self.assertEqual([fan.fallback for fan in settings.fans], [10000, 3007, 3000] + [10000] * 5)
        self.assertEqual(settings.fans[2].chart_rpm, 1400)
        self.assertEqual({(f.flags, f.minimum, f.maximum) for f in settings.fans}, {(0, 300, 10000)})
        self.assertEqual([c.mode for c in settings.channels], [5, 5, 2, 5, 5, 5, 2, 0])
        self.assertEqual([c.preset for c in settings.channels], [9020, 0, 10000, 0, 2947, 762, 10000, 0])
        self.assertEqual([c.source for c in settings.channels], [8, 0, 0, 0, 0xFFFF, 0xFFFF, 0, 0xFFFF])
        first = settings.channels[0]
        self.assertEqual((first.target, first.p, first.i, first.d, first.reset, first.hysteresis,
                          first.unknown, first.startup), (3500, 1400, 1200, 0, 40, 20, 1, 2800))
        self.assertEqual(first.curve[6], (3229, 1680))
        self.assertEqual(settings.channels[6].curve[15], (4500, 9000))
        self.assertEqual((settings.brightness, settings.strip_flags, settings.signal_output), (255, 2, 1))
        self.assertEqual((settings.alarm_switches, settings.temperature_limits, settings.flow_limit),
                         (0, (5000,) * 4, 350))
        self.assertEqual((settings.profile, settings.checksum), (1, 0x119C))

    def test_every_golden_settings_vector_is_built_from_its_field(self):
        golden = vectors("settings")
        self.assertEqual({v["id"] for v in golden}, set(SETTINGS_FIELDS))
        for vector in golden:
            with self.subTest(vector["id"]):
                base = settings_base(vector)
                expected = laid_over(base, vector["fields"])
                parsed = Settings.parse(expected)
                self.assertEqual(build_settings(parsed), expected)
                field = SETTINGS_FIELDS[vector["id"]]
                if field is None:
                    self.assertEqual(parsed, dataclasses.replace(Settings.parse(base), raw=expected,
                                                                 checksum=parsed.checksum))
                    continue
                path, value = field
                self.assertEqual(path_get(parsed, path), value)
                self.assertEqual(build_settings(path_replaced(Settings.parse(base), path, value)), expected)

    def test_led_records_are_kept_as_written(self):
        for vector in vectors("settings-led-record", "settings-led-colour"):
            with self.subTest(vector["id"]):
                piece = raw(vector["fields"][0]["hex"])
                inside = {"settings-led-record": 0, "settings-led-colour": 46}[vector["kind"]]
                if "+28" in vector["fields"][0]["offset"]:
                    inside = 28
                for record in (0, 11):
                    at = LED_RECORDS + LED_RECORD_LEN * record + inside
                    report = sealed(F03[:at] + piece + F03[at + len(piece):])
                    self.assertEqual(build_settings(Settings.parse(report)), report)

    def test_the_factory_colour_sequence_is_record_two_of_the_dump(self):
        record = raw(next(v for v in VECTORS if v["id"] == "led-factory-colour-sequence")["fields"][0]["hex"])
        second = LED_RECORDS + 2 * LED_RECORD_LEN
        eighth = LED_RECORDS + 8 * LED_RECORD_LEN
        self.assertEqual(F03[second:second + LED_RECORD_LEN], record)
        self.assertEqual(F03[eighth:eighth + LED_RECORD_LEN], b"\x01" + record[1:])

    def test_a_short_settings_report_does_not_parse(self):
        with self.assertRaises(PacketError):
            Settings.parse(F03[:-1])


class NamesTest(unittest.TestCase):
    def test_the_dump_parses_and_builds_back_byte_for_byte(self):
        texts = parse_names(F08)
        self.assertEqual(len(texts), 42)
        self.assertEqual(build_names(texts, F08[:3] + bytes(NAMES_LEN - 3)), F08)

    def test_the_dump_holds_the_names_the_protocol_notes_list(self):
        texts = parse_names(F08)
        self.assertEqual(texts[:8], ["Fan 1", "Fan 2", "Fan 3", "Fan 4", "Fan 5", "Fan 6", "Pump", "Fan 8"])
        self.assertEqual(texts[8], "LED Controller 1")
        self.assertEqual(texts[19], "LED Controller 12")
        self.assertEqual(texts[20:25], ["Water Temperature", "Sensor 2", "Sensor 3", "Sensor 4", "Flow"])
        self.assertEqual(texts[25], "")
        self.assertEqual((texts[26], texts[41]), ("Soft. Sensor 1", "Soft. Sensor 16"))

    def test_the_golden_names_vector_is_built_from_its_text(self):
        vector = next(v for v in vectors("names"))
        blank = sealed(b"\x08" + bytes(NAMES_LEN - 1))
        expected = laid_over(blank, vector["fields"])
        self.assertEqual(build_names([""] * 7 + ["Header 8 xy"], blank), expected)
        self.assertEqual(parse_names(expected)[7], "Header 8 xy")

    def test_a_name_longer_than_its_slot_is_refused(self):
        with self.assertRaises(PacketError):
            build_names(["x" * 25], F08)
        with self.assertRaises(PacketError):
            build_names([""] * 43, F08)


class StatusTest(unittest.TestCase):
    def test_the_dump_parses_and_builds_back_byte_for_byte(self):
        self.assertEqual(build_status(parse_status(IN01), IN01), IN01)

    def test_unknown_bytes_come_from_the_template_and_the_rest_from_the_status(self):
        built = build_status(parse_status(IN01), bytes(STATUS_LEN))
        for at in range(STATUS_LEN):
            self.assertEqual(built[at], 0 if at in STATUS_UNKNOWN else IN01[at], hex(at))

    def test_the_dump_reads_as_the_protocol_notes_say(self):
        status = parse_status(IN01)
        self.assertEqual((status.serial, status.hardware, status.firmware, status.saved_checksum),
                         ((10000, 1), 1000, 1021, 0x119C))
        self.assertEqual((status.uptime, status.starts, status.operating_seconds), (782145, 4222, 53169021))
        self.assertEqual(status.temperatures, (3387, None, None, None))
        self.assertEqual(status.software, (None,) * 16)
        self.assertEqual((status.supply, status.total_current, status.total_power, status.flow), (1216, 30, 32, 0))
        self.assertEqual(status.fans[0], FanStatus(3287, 1216, 13, 15, 558, 25, 0))
        self.assertEqual(status.fans[6], FanStatus(3323, 1216, 0, 0, 929, 0, 0))
        self.assertEqual(status.fans[7], FanStatus(0, 0, 0, 0, 0, 0, 0))
        self.assertEqual([c.output for c in status.controllers], [3080] * 6 + [3117, 0, 10000, 10000])
        self.assertEqual({(c.input_offset, c.output_offset, c.scale) for c in status.controllers}, {(0, 0, 1000)})
        self.assertEqual((status.alarms_now, status.alarms_seen), (0, 0))
        self.assertEqual(status.current_halves, (27, 6, 6, 8, 8, 7, 0, 0), "fidelity.md, Status bytes")

    def test_recorded_status_vectors_parse_to_their_values_and_build_back(self):
        for vector in vectors("status"):
            if not vector["whole"]:
                continue
            with self.subTest(vector["id"]):
                report, values = raw(vector["hex"]), vector["values"]
                status = parse_status(report)
                self.assertEqual(status.serial, serial_halves(values["serial"]))
                self.assertEqual((status.hardware, status.firmware, status.saved_checksum),
                                 (values["hardware"], values["firmware"], int(values["settings_checksum"], 16)))
                self.assertEqual((status.uptime, status.starts, status.operating_seconds),
                                 (values["uptime_deciseconds"], values["starts"], values["operating_seconds"]))
                self.assertEqual(list(status.temperatures), values["temperatures_centi_c"])
                self.assertEqual((status.supply, status.total_current, status.total_power, status.flow),
                                 (values["supply_centivolts"], values["total_current_ma"],
                                  values["total_power_centiwatts"], values["flow"]))
                for key, attribute in (("fans_power_centipercent", "power"), ("fans_voltage_centivolts", "voltage"),
                                       ("fans_current_ma", "current"), ("fans_power_centiwatts", "electrical"),
                                       ("fans_rpm", "rpm"), ("fans_torque_centi_ncm", "torque"),
                                       ("fans_flags", "flags")):
                    if key in values:
                        self.assertEqual([getattr(fan, attribute) for fan in status.fans], values[key], key)
                self.assertEqual(build_status(status, report), report)
                built = build_status(status, IN01)
                for at in range(STATUS_LEN):
                    self.assertEqual(built[at], (IN01 if at in STATUS_UNKNOWN else report)[at], hex(at))
                renamed = dataclasses.replace(status, serial=serial_halves(SERIAL))
                self.assertEqual(build_status(renamed, report), raw(vector["simulator_hex"]))

    def test_current_words_halve_to_the_fan_currents_in_the_recorded_reports(self):
        reports = [IN01] + [raw(v["hex"]) for v in vectors("status") if v["whole"]]
        hits = slots = 0
        for report in reports:
            status = parse_status(report)
            for fan, halves in zip(status.fans, status.current_halves):
                if fan.voltage:
                    slots += 1
                    hits += halves // 2 == fan.current
                    self.assertLessEqual(abs(halves // 2 - fan.current), 1, "fidelity.md, Status bytes")
                else:
                    self.assertEqual(halves, 0)
        self.assertGreaterEqual(hits, slots - 2, "fidelity.md, Status bytes: 30 of 32 in four reports")

    def test_made_up_status_vectors_parse_to_their_fields(self):
        base = bytearray(STATUS_LEN)
        base[0], base[0x0D:0x0F] = 0x01, (1021).to_bytes(2, "big")
        alarm = laid_over(base, next(v for v in VECTORS if v["id"] == "status-alarm-01")["fields"], seal=False)
        temps = laid_over(base, next(v for v in VECTORS if v["id"] == "status-temps-01")["fields"], seal=False)
        self.assertEqual((parse_status(alarm).alarms_now, parse_status(alarm).alarms_seen), (0, 0x80))
        self.assertEqual(parse_status(temps).temperatures, (3400, None, None, None))
        for report in (alarm, temps):
            self.assertEqual(build_status(parse_status(report), bytes(STATUS_LEN)), report)

    def test_a_short_or_foreign_status_report_does_not_parse(self):
        with self.assertRaises(PacketError):
            parse_status(IN01[:226])
        with self.assertRaises(PacketError):
            parse_status(b"\x02" + IN01[1:])

    def test_fan_records_sit_at_their_bases(self):
        self.assertEqual(FAN_BASES, tuple(0x7D + 13 * n for n in range(8)))
        self.assertEqual(u16(IN01, FAN_BASES[6] + 8), 929)


class BulkTest(unittest.TestCase):
    def test_every_software_sensor_vector_parses_and_builds_back(self):
        neutral = build_software_sensors([None] * 16, [0] * 16)
        self.assertEqual({v["id"] for v in vectors("bulk-software-sensors")}, set(SOFTWARE_SENSOR_WORDS))
        for vector in vectors("bulk-software-sensors"):
            with self.subTest(vector["id"]):
                packet = raw(vector["hex"]) if vector["whole"] else laid_over(neutral, vector["fields"])
                parsed = parse_software_sensors(packet)
                words, units = SOFTWARE_SENSOR_WORDS[vector["id"]]
                self.assertEqual(parsed.values, words + (None,) * (16 - len(words)))
                self.assertEqual(parsed.units, units + (0,) * (16 - len(units)))
                self.assertEqual(build_software_sensors(parsed.values, parsed.units), packet)

    def test_the_recorded_software_sensor_checksums_hold(self):
        self.assertEqual(build_software_sensors([3538] + [None] * 15, [5] + [0] * 15)[-2:], b"\x62\x3E")
        self.assertEqual(build_software_sensors([123, 26, 12] + [None] * 13, [3, 0, 7] + [0] * 13)[-2:],
                         b"\xA8\x09")

    def test_every_override_vector_parses_and_builds_back(self):
        self.assertEqual({v["id"] for v in vectors("bulk-overrides")}, set(OVERRIDES))
        for vector in vectors("bulk-overrides"):
            with self.subTest(vector["id"]):
                packet = raw(vector["hex"])
                expected = list(NEUTRAL)
                for channel, words in OVERRIDES[vector["id"]].items():
                    expected[channel] = words
                self.assertEqual(parse_overrides(packet), tuple(expected))
                self.assertEqual(build_overrides(expected), packet)
                self.assertTrue(checksum_ok(packet))

    def test_bad_packets_do_not_parse(self):
        good_sensors = raw(next(v for v in VECTORS if v["id"] == "bulk-sw-01")["hex"])
        good_overrides = build_overrides(NEUTRAL)
        for parse, packet in ((parse_software_sensors, good_sensors[:-3] + good_sensors[-2:]),
                              (parse_software_sensors, good_sensors[:-1] + b"\x00"),
                              (parse_software_sensors, b"\x0c" + good_sensors[1:]),
                              (parse_overrides, good_overrides + b"\x00"),
                              (parse_overrides, good_overrides[:-1] + b"\x00"),
                              (parse_sound, good_sensors)):
            with self.assertRaises(PacketError):
                parse(packet)

    def test_a_screen_packet_names_its_led_controller_and_count(self):
        packet = bytes.fromhex("0b061800 00131311").ljust(SCREEN_LEN, b"\0")
        self.assertEqual(parse_screen(packet), ScreenPacket(6, 24, packet), "W, record 6, 12 Dec 2026")
        for bad in (packet[:256], packet + b"\0", b"\x0a" + packet[1:], packet[:1] + b"\x0c" + packet[2:],
                    packet[:2] + b"\0" + packet[3:], packet[:2] + b"\x5b" + packet[3:]):
            with self.assertRaises(PacketError):
                parse_screen(bad)
        widest = parse_screen(packet[:1] + b"\x0b\x5a" + packet[3:])
        self.assertEqual((widest.controller, widest.count), (11, 90))

    def test_a_sound_packet_carries_48_data_bytes(self):
        packet = sealed(b"\x0a" + bytes(range(48)) + b"\0\0")
        self.assertEqual(parse_sound(packet), bytes(range(48)))

    def test_the_query_and_its_answer(self):
        self.assertTrue(is_query(raw(next(v for v in VECTORS if v["id"] == "query-01")["hex"])))
        self.assertFalse(is_query(QUERY + b"\x00"))
        vector = next(v for v in VECTORS if v["id"] == "query-answer-01")
        self.assertEqual(query_answer((12345, 42), 1000, 1021, 2), raw(vector["hex"]))
        self.assertEqual(query_answer(serial_halves(SERIAL), 1000, 1021, 2), raw(vector["simulator_hex"]))
        self.assertEqual(query_answer(serial_halves(SERIAL), 1000, 1021, F03[0x65C]),
                         raw("64 27 10 00 01 03 E8 03 FD 01 00 00"))

    def test_only_the_recorded_save_is_a_save(self):
        vector = next(v for v in VECTORS if v["id"] == "save-01")
        self.assertTrue(is_save(raw(vector["hex"])))
        self.assertEqual(sealed(SAVE_REPORT), SAVE_REPORT)
        self.assertFalse(is_save(SAVE_REPORT[:4] + b"\x03" + SAVE_REPORT[5:]))
        self.assertFalse(is_save(SAVE_REPORT + b"\x00"))

    def test_signed_words_read_back_signed(self):
        packet = build_overrides(((0, -1000, 1000),) + NEUTRAL[1:])
        self.assertEqual(i16(packet, 21), -1000)


if __name__ == "__main__":
    unittest.main()
