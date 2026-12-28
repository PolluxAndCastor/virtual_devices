import json
import struct
import tempfile
import unittest
from pathlib import Path

from virtual_octo import fixture
from virtual_octo.clock import ManualClock
from virtual_octo.descriptors import BABBLE, DROP, ERROR, HANG, OK, STALL
from virtual_octo.device import Device, Options
from virtual_octo.memory import Rules
from virtual_octo.reports import SCREEN_LEN, crc16_usb, parse_names, sealed

VECTORS = {v["id"]: v for v in json.loads(
    (Path(__file__).resolve().parent.parent / "fixtures/golden/vectors.json").read_text())["vectors"]}
DUMP_SETTINGS = fixture("feature-03.bin")
DUMP_NAMES = fixture("feature-08.bin")
GET_SETTINGS = bytes.fromhex("a101030301005f06")
SET_SETTINGS = bytes.fromhex("2109030301005f06")
GET_NAMES = bytes.fromhex("a10108030100f503")
SET_NAMES = bytes.fromhex("210908030100f503")
SAVE_OUTPUT = bytes.fromhex("2109020201000b00")
SAVE_FEATURE = bytes.fromhex("2109020301000b00")
PRESET_FAN_8 = 0x2AE
SLOT_FAN_8 = 0x0AB
SCREEN_TICK = (
    "0b000f00 00121210 0010110e 0011110f 000f100e 000f0f0d 000e0f0d 000e0e0d 000d0e0c 0010100e 0010110f"
    " 000c0d0b 000c0d0b 000c0d0b 000d0e0b 0031342c",
    "0b010f00 00121310 0011120e 000e0c0d 000e090e 000c0e08 000b0c08 00090908 00090908 00090908 00090908"
    " 00090908 00090908 00090a09 000b0b0b 000a0a0a",
    "0b061800 00131311 0011120f 0010110e 000e0f0c 00100b0f 000e090e 000d0c0a 000c0e08 000c0e08 00090908"
    " 00090908 00090908 00090908 00090908 00090908 00090908 00090908 00090908 00090908 00080908 000a0a09"
    " 000c0c0b 000b0a0b 000a0a0a",
)


def vector(name: str) -> bytes:
    return bytes.fromhex(VECTORS[name]["hex"])


def screen(text: str) -> bytes:
    return bytes.fromhex(text).ljust(SCREEN_LEN, b"\0")


def with_vector(report: bytes, name: str) -> bytes:
    changed = bytearray(report)
    for item in VECTORS[name]["fields"]:
        offset, value = int(item["offset"], 16), bytes.fromhex(item["hex"])
        changed[offset:offset + len(value)] = value
    return sealed(bytes(changed))


def edited(report: bytes, offset: int, data: bytes) -> bytes:
    changed = bytearray(report)
    changed[offset:offset + len(data)] = data
    return sealed(bytes(changed))


def setup(request_type, request, value, index, length) -> bytes:
    return struct.pack("<BBHHH", request_type, request, value, index, length)


def u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 2], "big")


def u32(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 4], "big")


class Host:
    def __init__(self, device: Device):
        self.device = device
        self.ready: list[int] = []
        self.powers: list[bool] = []
        device.add_listener(self)

    def in_ready(self, endpoint: int) -> None:
        self.ready.append(endpoint)

    def power(self, on: bool) -> None:
        self.powers.append(on)

    def get(self, request_type, request, value, index, length):
        return self.device.control(setup(request_type, request, value, index, length))

    def status_packets(self) -> list[bytes]:
        packets = []
        while True:
            reply = self.device.interrupt_in(0x83, 64)
            if reply is None:
                return packets
            packets.append(reply.data)
            if len(reply.data) < 64:
                return packets

    def status(self) -> bytes:
        return b"".join(self.status_packets())


class DeviceCase(unittest.TestCase):
    def make(self, **options) -> tuple[ManualClock, Device, Host]:
        clock = ManualClock()
        options.setdefault("status_period_ms", 1000)
        device = Device(clock, Options(**options))
        self.addCleanup(device.close)
        return clock, device, Host(device)


class Enumeration(DeviceCase):
    def test_linux_plug_in_as_in_usb_md(self):
        clock, device, host = self.make()
        descriptors = fixture("usb-descriptors.bin")
        self.assertEqual(host.get(0x80, 6, 0x0100, 0, 64).data, descriptors[:18], "docs/usb.md, Linux, desc")
        self.assertEqual(host.get(0x80, 6, 0x0100, 0, 18).data, descriptors[:18], "docs/usb.md, Linux, desc")
        self.assertEqual(host.get(0x80, 6, 0x0F00, 0, 5).data, fixture("descriptors/bos.bin")[:5], "docs/usb.md, Linux")
        self.assertEqual(host.get(0x80, 6, 0x0F00, 0, 33).data, fixture("descriptors/bos.bin"), "docs/usb.md, Linux")
        for _ in range(3):
            self.assertEqual(host.get(0x80, 6, 0x0600, 0, 10).kind, STALL, "docs/usb.md, Linux, descriptors/README")
        self.assertEqual(host.get(0x80, 6, 0x0200, 0, 9).data, descriptors[18:27], "docs/usb.md, Linux")
        self.assertEqual(host.get(0x80, 6, 0x0200, 0, 65).data, descriptors[18:83], "docs/usb.md, Linux")
        self.assertEqual(host.get(0x80, 6, 0x0300, 0, 255).data, fixture("descriptors/string0.bin"))
        self.assertEqual(host.get(0x80, 6, 0x0302, 0x0409, 255).data, fixture("descriptors/string2.bin"))
        self.assertEqual(host.get(0x80, 6, 0x0301, 0x0409, 255).data, fixture("descriptors/string1.bin"))
        self.assertEqual(host.get(0x80, 6, 0x0303, 0x0409, 255).data, b"\x18\x03" + "10000-00001".encode("utf-16-le"))
        self.assertEqual(host.get(0x00, 9, 1, 0, 0).kind, OK, "docs/usb.md, Linux")
        self.assertEqual(host.get(0x21, 0x0A, 0, 1, 0).kind, OK, "docs/usb.md, Linux")
        self.assertEqual(host.get(0x81, 6, 0x2200, 1, 60).data, fixture("hid-report-descriptor-hidraw5.bin"))
        self.assertEqual(device.get_configuration(), 1)

    def test_windows_requests_as_in_usb_md(self):
        clock, device, host = self.make()
        self.assertEqual(host.get(0x80, 6, 0x03EE, 0, 0x12).data, fixture("descriptors/string0xEE.bin")[:0x12])
        self.assertEqual(host.get(0xC0, 7, 0, 7, 178).data, fixture("descriptors/msos20.bin"))
        self.assertEqual(host.get(0x81, 6, 0x2200, 1, 124).data, fixture("hid-report-descriptor-hidraw5.bin"))
        self.assertEqual(host.get(0x80, 0, 0, 0, 2).data, fixture("descriptors/status-device.bin"))

    def test_configuration_and_alt_settings(self):
        clock, device, host = self.make()
        device.reset()
        self.assertEqual(device.get_configuration(), 1)
        self.assertTrue(device.set_configuration(0))
        self.assertEqual(device.get_configuration(), 0)
        self.assertTrue(device.set_configuration(1))
        self.assertEqual(device.get_configuration(), 1)
        self.assertTrue(device.set_alt_setting(0, 0))
        self.assertFalse(device.set_alt_setting(0, 1))
        self.assertEqual(device.get_alt_setting(1), 0)
        self.assertIsNone(device.get_alt_setting(5))
        self.assertFalse(device.set_configuration(2))


class StatusReports(DeviceCase):
    def test_sensor_word_in_physical_recordings(self):
        clock, device, host = self.make()
        for temperature, word in [(32.13, 38056), (33.35, 37347), (33.87, 37039), (47, 37039)]:
            device.plant.set_environment({"water": temperature})
            clock.advance(1000)
            self.assertEqual(u16(b"".join(host.status_packets()), 0x31), word)

    def test_first_report_one_period_after_power_on_in_six_packets(self):
        clock, device, host = self.make()
        clock.advance(975)
        self.assertIsNone(device.interrupt_in(0x83, 64))
        clock.advance(25)
        self.assertEqual(host.ready, [0x83])
        packets = host.status_packets()
        self.assertEqual([len(p) for p in packets], [64, 64, 64, 64, 64, 7])
        report = b"".join(packets)
        self.assertEqual(report[0], 0x01)
        self.assertEqual(report[3:7], bytes.fromhex("27100001"), "fidelity.md, USB identity: serial halves")
        self.assertEqual(u16(report, 0x07), 1000)
        self.assertEqual(u16(report, 0x0D), 1021)
        self.assertEqual(u16(report, 0x0F), 0x119C, "fidelity.md, Settings, save and power: dump settings checksum")
        self.assertEqual(u32(report, 0x14), 10)
        dumped = fixture("input-01.bin")
        self.assertEqual(report[0x20], dumped[0x20], "fidelity.md, Status bytes: replayed")
        self.assertEqual(report[0x33:0x3D], dumped[0x33:0x3D], "fidelity.md, Status bytes: replayed")
        halves = [u16(report, 0x21 + 2 * n) for n in range(8)]
        currents = [u16(report, base + 4) for base in (0x7D, 0x8A, 0x97, 0xA4, 0xB1, 0xBE, 0xCB, 0xD8)]
        self.assertEqual([h // 2 for h in halves], currents, "fidelity.md, Status bytes: words follow fan current")
        self.assertIsNone(device.interrupt_in(0x83, 64))

    def test_current_words_follow_the_fans_and_drop_to_0_with_them(self):
        clock, device, host = self.make()
        settings = bytearray(DUMP_SETTINGS)
        for n in range(8):
            settings[0x5A + 85 * n] = 0
            settings[0x5B + 85 * n:0x5D + 85 * n] = bytes(2)
        device.control(SET_SETTINGS, sealed(bytes(settings)))
        clock.advance(10_000)
        report = host.status()
        self.assertEqual([u16(report, 0x21 + 2 * n) for n in range(8)], [0] * 8)
        settings[0x5B:0x5D] = (6000).to_bytes(2, "big")
        device.control(SET_SETTINGS, sealed(bytes(settings)))
        clock.advance(10_000)
        host.status()
        clock.advance(1000)
        report = host.status()
        halves = u16(report, 0x21)
        self.assertGreater(halves, 0)
        self.assertEqual(halves // 2, u16(report, 0x7D + 4))
        self.assertEqual([u16(report, 0x23 + 2 * n) for n in range(7)], [0] * 7)

    def test_latency_delays_a_whole_report_once(self):
        clock, device, host = self.make()
        device.faults.set("latency", targets=["status"], count=1, value=300)
        clock.advance(1000)
        replies = [device.interrupt_in(0x83, 64) for _ in range(6)]
        self.assertEqual([reply.delay_ms for reply in replies], [300] * 6)
        self.assertNotIn("latency", device.faults.active())
        clock.advance(1000)
        self.assertEqual({device.interrupt_in(0x83, 64).delay_ms for _ in range(6)}, {0})

    def test_one_report_a_second(self):
        clock, device, host = self.make()
        clock.advance(10_000)
        self.assertEqual(host.ready.count(0x83), 10)

    def test_period_option(self):
        clock, device, host = self.make(status_period_ms=500)
        clock.advance(2000)
        self.assertEqual(host.ready.count(0x83), 4)

    def test_linux_urb_takes_the_whole_report_and_no_more(self):
        clock, device, host = self.make()
        clock.advance(2000)
        reply = device.interrupt_in(0x83, 4096)
        self.assertEqual(len(reply.data), 327)
        self.assertEqual(u32(reply.data, 0x14), 20)
        self.assertIsNone(device.interrupt_in(0x83, 4096))

    def test_a_started_report_finishes_before_the_newest(self):
        clock, device, host = self.make()
        clock.advance(1000)
        first = device.interrupt_in(0x83, 64).data
        clock.advance(3000)
        rest = host.status()
        self.assertEqual(u32(first + rest, 0x14), 10)
        self.assertEqual(len(first + rest), 327)
        self.assertEqual(u32(host.status(), 0x14), 40)
        self.assertIsNone(device.interrupt_in(0x83, 64))

    def test_get_report_input_answers_a_fresh_status(self):
        clock, device, host = self.make()
        clock.advance(500)
        reply = host.get(0xA1, 1, 0x0101, 1, 327)
        self.assertEqual(len(reply.data), 327)
        self.assertEqual(u32(reply.data, 0x14), 5)

    def test_report_counts_and_fans_sum(self):
        clock, device, host = self.make()
        clock.advance(5000)
        report = host.status()
        bases = (0x7D, 0x8A, 0x97, 0xA4, 0xB1, 0xBE, 0xCB, 0xD8)
        self.assertEqual(u16(report, 0x77), sum(u16(report, b + 4) for b in bases))
        self.assertEqual(u16(report, 0x79), sum(u16(report, b + 6) for b in bases))


class Reports(DeviceCase):
    def test_settings_and_names_read_as_the_dump(self):
        clock, device, host = self.make()
        self.assertEqual(device.control(GET_SETTINGS).data, DUMP_SETTINGS, "f03")
        self.assertEqual(device.control(GET_NAMES).data, DUMP_NAMES, "f08")
        self.assertEqual(host.get(0xA1, 1, 0x0303, 1, 64).data, DUMP_SETTINGS[:64])

    def test_settings_write_read_back_and_save(self):
        clock, device, host = self.make()
        written = with_vector(DUMP_SETTINGS, "settings-fan8-preset")
        reply = device.control(SET_SETTINGS, written)
        self.assertEqual((reply.kind, reply.actual), (OK, 1631))
        clock.advance(200)
        self.assertEqual(device.control(GET_SETTINGS).data, written)
        clock.advance(800)
        self.assertEqual(u16(host.status(), 0x0F), 0x119C, "fidelity.md, Settings, save and power: checksum before the write")
        clock.advance(2800)
        self.assertEqual(device.control(SAVE_OUTPUT, vector("save-01")).kind, OK)
        clock.advance(1000)
        host.status()
        clock.advance(1000)
        self.assertEqual(u16(host.status(), 0x0F), crc16_usb(written[1:-2]))
        self.assertEqual(device.memory.flash.settings, written)
        self.assertEqual(device.counters["write-settings"], 1)
        self.assertEqual(device.counters["save"], 1)

    def test_kernel_save_as_feature_two(self):
        clock, device, host = self.make()
        written = edited(DUMP_SETTINGS, PRESET_FAN_8, (100).to_bytes(2, "big"))
        device.control(SET_SETTINGS, written)
        clock.advance(400)
        self.assertEqual(device.control(SAVE_FEATURE, vector("save-01")).kind, OK)
        self.assertEqual(device.memory.flash.settings, written)
        clock.advance(600)
        self.assertEqual(u16(host.status(), 0x0F), 0x5C1F, "R:b2: the RAM checksum by the next report")

    def test_feature_two_stalls_when_ruled_out(self):
        clock, device, host = self.make(rules=Rules(feature_save=False))
        self.assertEqual(device.control(SAVE_FEATURE, vector("save-01")).kind, STALL)

    def test_names_write(self):
        clock, device, host = self.make()
        written = with_vector(DUMP_NAMES, "names-fan8")
        self.assertEqual(device.control(SET_NAMES, written).kind, OK)
        self.assertEqual(device.control(GET_NAMES).data, written)
        self.assertEqual(parse_names(written)[7], "Header 8 xy")

    def test_names_are_kept_as_sent(self):
        clock, device, host = self.make()
        for slot, text in ((b"ABCDEFGHIJKLMNOPQRSTUVWX", "ABCDEFGHIJKLMNOPQRSTUVWX"),
                           (b"Fan 8 \xc3\xa4".ljust(24, b"\0"), "Fan 8 \xc3\xa4")):
            written = edited(DUMP_NAMES, SLOT_FAN_8, slot)
            self.assertEqual(device.control(SET_NAMES, written).kind, OK)
            self.assertEqual(device.control(GET_NAMES).data, written, "R:b20")
            self.assertEqual(parse_names(written)[7], text)

    def test_refused_write_is_acknowledged_and_kept_out(self):
        clock, device, host = self.make()
        broken = bytearray(with_vector(DUMP_SETTINGS, "settings-fan8-preset"))
        broken[-1] ^= 1
        self.assertEqual(device.control(SET_SETTINGS, bytes(broken)).kind, OK)
        self.assertEqual(device.memory.settings, DUMP_SETTINGS)
        self.assertEqual(device.counters["refused"], 1)

    def test_refused_write_can_stall(self):
        clock, device, host = self.make(refused_writes="stall")
        self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS[:-1]).kind, STALL)

    def test_undeclared_reports_stall(self):
        clock, device, host = self.make()
        self.assertEqual(host.get(0xA1, 1, 0x0301, 1, 327).kind, STALL)
        self.assertEqual(device.control(setup(0x21, 9, 0x0304, 1, 4), b"\x04abc").kind, STALL)


class Bulk(DeviceCase):
    def test_query_answer_from_the_dump(self):
        clock, device, host = self.make()
        self.assertIsNone(device.bulk_in(0x81, 64))
        reply = device.bulk_out(0x02, vector("query-01"))
        self.assertEqual((reply.kind, reply.actual), (OK, 2))
        self.assertEqual(host.ready, [0x81])
        self.assertEqual(device.bulk_in(0x81, 64).data, bytes.fromhex("642710000103e803fd010000"), "octo-protocol.md: query answer")
        self.assertIsNone(device.bulk_in(0x81, 64))

    def test_queries_queue_and_short_reads_babble(self):
        clock, device, host = self.make()
        device.bulk_out(0x02, vector("query-01"))
        device.bulk_out(0x02, vector("query-01"))
        reply = device.bulk_in(0x81, 8)
        self.assertEqual((reply.kind, len(reply.data)), (BABBLE, 8))
        self.assertEqual(len(device.bulk_in(0x81, 64).data), 12)
        self.assertEqual(device.counters["query"], 2)

    def test_software_sensor_shows_then_lapses_after_15_s(self):
        clock, device, host = self.make()
        self.assertEqual(device.bulk_out(0x02, vector("bulk-sw-01")).actual, 51)
        clock.advance(1000)
        self.assertEqual(u16(host.status(), 0x45), 0x0DD2)
        clock.advance(13_000)
        self.assertEqual(u16(host.status(), 0x45), 0x0DD2)
        clock.advance(1000)
        self.assertEqual(u16(host.status(), 0x45), 0x7FFF)

    def test_software_sensor_kept_15_s_from_arrival_not_from_the_tick_before(self):
        clock, device, host = self.make()
        clock.run_until(1010)
        device.bulk_out(0x02, vector("bulk-sw-01"))
        clock.run_until(16_000)
        self.assertEqual(u16(host.status(), 0x45), 0x0DD2, "14.99 s after the packet; octo-protocol.md: 15.0-15.1 s")
        self.assertEqual(device.firmware.sensed.software[0], 0x0DD2)
        clock.run_until(16_025)
        self.assertIsNone(device.firmware.sensed.software[0], "first tick at or after arrival + 15000")

    def test_overrides_echo(self):
        clock, device, host = self.make()
        device.bulk_out(0x02, vector("bulk-ov-03"))
        clock.advance(1000)
        self.assertEqual(host.status()[0x11D:0x123], bytes.fromhex("0064006407d0"))
        self.assertEqual(device.state()["overrides"][7], [100, 100, 2000])

    def test_windows_sound_payload_and_rejected_crc(self):
        clock, device, host = self.make()
        packet = b"\x0a\xe1" + bytes(47) + b"\xad\x67"
        self.assertIsNone(device.state()["last-sound"])
        self.assertEqual(device.bulk_out(2, packet).kind, OK)
        device.bulk_out(2, packet[:-1] + b"\0")
        self.assertEqual(device.state()["last-sound"], [225] + [0] * 47, "W, volume left, 12 Dec 2026")
        self.assertEqual(device.counters["sound"], 1)
        stereo = bytes.fromhex(
            "0a e1000000 e1000000 00000000 ec000000 ec000000 00000000"
            " e1000000 00000000 00000000 00000000 00000000 00000000 72ff"
        )
        self.assertEqual(device.bulk_out(2, stereo).kind, OK)
        self.assertEqual(device.state()["last-sound"], list(stereo[1:-2]), "W, stereo 1 kHz, 12 Dec 2026")
        device.restart()
        self.assertIsNone(device.state()["last-sound"])

    def test_windows_flash_slider_and_shift_keep_all_four_bytes_each(self):
        _, device, _ = self.make()
        for groups, crc in (("ff000000 000000ff 0000ffe1", "7b82"),
                            ("baffffff ffffffba ffd0ff6b", "b1b7")):
            payload = bytes.fromhex(groups) + bytes(36)
            packet = b"\x0a" + payload + bytes.fromhex(crc)
            self.assertEqual(device.bulk_out(2, packet).kind, OK)
            self.assertEqual(device.state()["last-sound"], list(payload), "W, three effects, 13 Dec 2026")

    def test_sound_unknown_and_bad_packets(self):
        clock, device, host = self.make()
        self.assertEqual(device.bulk_out(0x02, sealed(b"\x0a" + bytes(50))).kind, OK)
        self.assertEqual(device.bulk_out(0x02, b"\x55\x01\x02").kind, OK)
        broken = bytearray(vector("bulk-sw-01"))
        broken[-1] ^= 1
        self.assertEqual(device.bulk_out(0x02, bytes(broken)).kind, OK)
        self.assertEqual(device.counters["sound"], 1)
        self.assertEqual(device.counters["unknown"], 1)
        self.assertEqual(device.counters["refused"], 1)
        self.assertEqual(device.firmware.software.values(device.now_ms)[0], None)
        self.assertEqual(device.bulk_out(0x01, b"\x04").kind, STALL)

    def test_windows_screen_packets_kept_per_led_controller(self):
        clock, device, host = self.make()
        self.assertEqual(device.state()["last-screen"], [None] * 12)
        self.assertEqual(device.bulk_out(2, screen("0b000f00")).actual, 364, "W, first packet after AMBIENTpx")
        tick = [screen(text) for text in SCREEN_TICK]
        for packet in tick:
            self.assertEqual(device.bulk_out(2, packet).actual, 364)
        kept = device.state()["last-screen"]
        self.assertEqual([kept[0], kept[1], kept[6]], [packet.hex() for packet in tick],
                         "W, records 0, 1 and 6, packets 50441-50443 of 12 Dec 2026")
        self.assertEqual([n for n, raw in enumerate(kept) if raw is not None], [0, 1, 6])
        self.assertEqual(device.counters["screen"], 4)
        self.assertNotIn("unknown", device.counters)
        device.restart()
        self.assertEqual(device.state()["last-screen"], [None] * 12)

    def test_a_cut_or_impossible_screen_packet_is_acknowledged_and_ignored(self):
        clock, device, host = self.make()
        packet = screen(SCREEN_TICK[2])
        bad = (packet[:256], packet + b"\0", packet[:1] + b"\x0c" + packet[2:],
               packet[:2] + b"\0" + packet[3:], packet[:2] + b"\x5b" + packet[3:])
        for data in bad:
            self.assertEqual(device.bulk_out(2, data).kind, OK)
        self.assertEqual(device.counters["refused"], len(bad), "256 bytes: what QEMU's capture keeps")
        self.assertNotIn("screen", device.counters)
        self.assertEqual(device.state()["last-screen"], [None] * 12)


class Faults(DeviceCase):
    def test_read_faults(self):
        clock, device, host = self.make()
        device.faults.set("checksum", count=1)
        data = device.control(GET_SETTINGS).data
        self.assertEqual(data[-2:], bytes([DUMP_SETTINGS[-2] ^ 0x5A, DUMP_SETTINGS[-1] ^ 0xA5]))
        device.faults.set("garbage", targets=["names"], count=1)
        data = device.control(GET_NAMES).data
        self.assertEqual(len(data), 1013)
        self.assertNotEqual(data, DUMP_NAMES)
        device.faults.set("slow", targets=["settings"])
        self.assertEqual(device.control(GET_SETTINGS).delay_ms, 1500)

    def test_write_faults_apply_nothing(self):
        clock, device, host = self.make()
        written = with_vector(DUMP_SETTINGS, "settings-fan8-preset")
        for name, kind in (("stall", STALL), ("hang", HANG), ("disconnect", DROP)):
            device.faults.set(name, targets=["write-settings"], count=1)
            self.assertEqual(device.control(SET_SETTINGS, written).kind, kind)
        device.faults.set("reject", targets=["write-settings"], count=1)
        self.assertEqual(device.control(SET_SETTINGS, written).kind, OK)
        self.assertEqual(device.memory.settings, DUMP_SETTINGS)
        self.assertEqual(device.counters["rejected"], 1)
        self.assertEqual(device.counters["disconnect"], 1)
        self.assertEqual(device.control(SET_SETTINGS, written).kind, OK)
        self.assertEqual(device.memory.settings, written)

    def test_write_faults_reach_screen_packets(self):
        clock, device, host = self.make()
        packet = screen(SCREEN_TICK[0])
        for name, kind in (("stall", STALL), ("hang", HANG), ("disconnect", DROP)):
            device.faults.set(name, count=1)
            self.assertEqual(device.bulk_out(2, packet).kind, kind)
        device.faults.set("reject", targets=["screen"], count=1)
        self.assertEqual(device.bulk_out(2, packet).kind, OK)
        self.assertEqual(device.counters["rejected"], 1)
        self.assertIsNone(device.state()["last-screen"][0])
        device.faults.set("stall", targets=["sound", "unknown"])
        device.faults.set("slow", targets=["screen"], value=40, count=1)
        self.assertEqual(device.bulk_out(2, packet).delay_ms, 40)
        self.assertEqual(device.state()["last-screen"][0], packet.hex())

    def test_disconnect_defaults_to_once(self):
        clock, device, host = self.make()
        device.faults.set("disconnect")
        self.assertEqual(device.bulk_out(0x02, vector("bulk-ov-01")).kind, DROP)
        self.assertEqual(device.bulk_out(0x02, vector("bulk-ov-01")).kind, OK)

    def test_firmware_fault_leaves_bcd_device(self):
        clock, device, host = self.make(faults=[("firmware", None)])
        clock.advance(1000)
        self.assertEqual(u16(host.status(), 0x0D), 9999)
        device.bulk_out(0x02, vector("query-01"))
        self.assertEqual(u16(device.bulk_in(0x81, 64).data, 7), 9999)
        self.assertEqual(host.get(0x80, 6, 0x0100, 0, 18).data[12:14], b"\x00\x01")

    def test_status_faults(self):
        clock, device, host = self.make()
        device.faults.set("silent", count=1)
        clock.advance(1000)
        self.assertIsNone(device.interrupt_in(0x83, 64))
        clock.advance(1000)
        good = host.status()
        device.faults.set("stale", count=1)
        clock.advance(1000)
        self.assertEqual(host.status(), good)
        device.faults.set("serial", count=1)
        clock.advance(1000)
        self.assertEqual(host.status()[3:7], bytes.fromhex("27100002"))
        device.faults.set("short", count=1)
        clock.advance(1000)
        self.assertEqual(len(device.interrupt_in(0x83, 4096).data), 300)
        device.faults.set("long", value=400, count=1)
        clock.advance(1000)
        self.assertEqual(len(device.interrupt_in(0x83, 4096).data), 400)
        device.faults.set("garbage", targets=["status"], count=1)
        clock.advance(1000)
        report = host.status()
        self.assertEqual((report[0], len(report)), (1, 327))

    def test_halt_until_clear_feature(self):
        clock, device, host = self.make()
        device.faults.set("halt", targets=["status"], count=1)
        clock.advance(1000)
        self.assertEqual(device.interrupt_in(0x83, 64).kind, STALL)
        self.assertEqual(device.interrupt_in(0x83, 64).kind, STALL)
        self.assertEqual(host.get(0x82, 0, 0, 0x83, 2).data, b"\x01\x00")
        self.assertEqual(host.get(0x02, 1, 0, 0x83, 0).kind, OK)
        self.assertEqual(len(host.status()), 327)

    def test_eproto_after_a_bulk_packet(self):
        clock, device, host = self.make(faults=[("eproto", None)])
        self.assertEqual(device.control(GET_SETTINGS).kind, OK)
        device.bulk_out(0x02, vector("query-01"))
        self.assertEqual(device.control(GET_SETTINGS).kind, ERROR)
        clock.advance(525)
        self.assertEqual(device.control(GET_SETTINGS).kind, OK)

    def test_busy_refuses_a_read_straight_after_a_settings_write(self):
        clock, device, host = self.make(faults=[("busy", None)])
        written = edited(DUMP_SETTINGS, PRESET_FAN_8, (100).to_bytes(2, "big"))
        self.assertEqual(device.control(GET_SETTINGS).kind, OK)
        write = device.control(SET_SETTINGS, written)
        self.assertEqual(write.kind, OK)
        clock.advance(write.delay_ms)
        self.assertEqual(device.control(GET_SETTINGS).kind, STALL, "R:b6: 0 ms refused")
        clock.advance(10)
        self.assertEqual(device.control(GET_SETTINGS).data, written, "R:b6: 10 ms answered")

    def test_rejected_and_invalid_writes_do_not_count_towards_busy_or_wedge(self):
        clock, device, host = self.make(faults=[("busy", None), ("wedge", None)])
        device.faults.set("reject", count=1)
        bad = DUMP_SETTINGS[:-1] + bytes([DUMP_SETTINGS[-1] ^ 1])
        for data in (DUMP_SETTINGS, bad):
            self.assertEqual(device.control(SET_SETTINGS, data).kind, OK)
            self.assertEqual(device.control(GET_SETTINGS).data, DUMP_SETTINGS)
        for _ in range(2):
            self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, OK)
        self.assertEqual(device.control(SET_SETTINGS, bad).kind, OK)
        self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, HANG)

    def test_reset_and_release_start_new_write_intervals(self):
        for reset in (True, False):
            clock, device, host = self.make(faults=[("busy", None), ("wedge", None)])
            owner = object()
            device.claim(owner)
            for _ in range(2):
                device.control(SET_SETTINGS, DUMP_SETTINGS)
            if reset:
                device.reset()
            else:
                device.release(owner)
            self.assertEqual(device.control(GET_SETTINGS).data, DUMP_SETTINGS)
            for _ in range(2):
                self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, OK)
            self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, HANG)

    def test_rearming_wedge_does_not_reuse_an_old_write_or_cancel_busy(self):
        clock, device, host = self.make(faults=[("busy", None), ("wedge", None)])
        device.control(SET_SETTINGS, DUMP_SETTINGS)
        device.faults.set("wedge", on=False)
        device.faults.set("wedge")
        self.assertEqual(device.control(GET_SETTINGS).kind, STALL)
        for _ in range(2):
            self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, OK)
        self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, HANG)

    def test_wedge_on_the_second_close_pair_until_a_reset(self):
        clock, device, host = self.make(faults=[("wedge", None)])
        p13, p14, p15, p16 = (edited(DUMP_SETTINGS, PRESET_FAN_8, (n * 100).to_bytes(2, "big"))
                              for n in (13, 14, 15, 16))
        self.assertEqual(device.control(SET_SETTINGS, p14).kind, OK)
        clock.advance(200)
        self.assertEqual(device.control(SET_SETTINGS, p16).kind, OK, "200 ms apart, as hosts space them")
        clock.advance(200)
        self.assertEqual(device.control(SET_SETTINGS, p13).kind, OK)
        clock.advance(56)
        self.assertEqual(device.control(SET_SETTINGS, p14).kind, OK, "R:b6: the first pair, 56 ms apart")
        clock.advance(200)
        self.assertEqual(device.control(GET_SETTINGS).data, p14, "R:b6: the read 200 ms later")
        clock.advance(200)
        self.assertEqual(device.control(GET_SETTINGS).data, p14, "R:b6: the next pair's check")
        clock.advance(200)
        self.assertEqual(device.control(SET_SETTINGS, p15).kind, OK, "R:b6: 15 % taken")
        self.assertFalse(device.state()["wedged"])
        clock.advance(56)
        self.assertEqual(device.control(SET_SETTINGS, p16).kind, HANG, "R:b6: the second close pair")
        for request, data in ((GET_SETTINGS, b""), (GET_NAMES, b""), (SET_SETTINGS, p16),
                              (SET_NAMES, DUMP_NAMES), (SAVE_OUTPUT, vector("save-01")),
                              (SAVE_FEATURE, vector("save-01"))):
            self.assertEqual(device.control(request, data).kind, STALL, request.hex())
        self.assertEqual(device.memory.settings, p15, "R:b6: after-replug-03.bin, checksum 2B45")
        clock.advance(1000)
        self.assertEqual(len(host.status()), 327)
        self.assertTrue(device.state()["wedged"])
        device.reset()
        self.assertEqual(device.control(GET_SETTINGS).data, p15)
        self.assertFalse(device.state()["wedged"])
        self.assertEqual((device.counters["wedge"], device.counters["unwedge"]), (1, 1))

    def wedged(self, faults=(("wedge", 100),)):
        clock, device, host = self.make(faults=list(faults))
        for _ in range(2):
            device.control(SET_SETTINGS, DUMP_SETTINGS)
        self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, HANG)
        self.assertEqual(device.control(GET_NAMES).kind, STALL)
        return device

    def test_wedge_clears_when_the_transport_lets_go(self):
        clock, device, host = self.make(faults=[("wedge", 100)])
        owner = object()
        device.claim(owner)
        for _ in range(2):
            device.control(SET_SETTINGS, DUMP_SETTINGS)
        self.assertEqual(device.control(SET_SETTINGS, DUMP_SETTINGS).kind, HANG)
        self.assertEqual(device.control(GET_NAMES).kind, STALL)
        device.release(owner)
        self.assertEqual(device.control(GET_NAMES).data, DUMP_NAMES)

    def test_wedge_clears_when_the_fault_is_switched_off(self):
        device = self.wedged()
        device.faults.clear()
        self.assertEqual(device.control(GET_NAMES).data, DUMP_NAMES)
        self.assertFalse(device.state()["wedged"])
        device = self.wedged()
        device.faults.set("wedge", on=False)
        self.assertEqual(device.control(GET_NAMES).data, DUMP_NAMES)

    def test_slow_query_answer_and_latency(self):
        clock, device, host = self.make()
        device.faults.set("slow", targets=["query"], count=1)
        device.bulk_out(0x02, vector("query-01"))
        clock.advance(1475)
        self.assertIsNone(device.bulk_in(0x81, 64))
        clock.advance(25)
        self.assertEqual(len(device.bulk_in(0x81, 64).data), 12)
        device.faults.set("latency", value=20)
        self.assertEqual(host.get(0x80, 6, 0x0100, 0, 18).delay_ms, 26)

    def test_old_settings_and_factory_names_at_power_on(self):
        clock, device, host = self.make()
        written = with_vector(DUMP_SETTINGS, "settings-fan8-preset")
        device.control(SET_SETTINGS, written)
        device.control(SAVE_OUTPUT, vector("save-01"))
        device.faults.set("old-settings")
        device.faults.set("factory-names")
        device.restart()
        self.assertEqual(device.memory.settings, DUMP_SETTINGS)
        self.assertEqual(parse_names(device.memory.names)[4], "Fan 5 ", "fidelity.md: factory names")
        self.assertEqual(device.faults.active(), {})

    def test_unknown_fault_or_target(self):
        clock, device, host = self.make()
        with self.assertRaises(ValueError):
            device.faults.set("melt")
        with self.assertRaises(ValueError):
            device.faults.set("stall", targets=["nowhere"])
        device.faults.set("stall", targets=["writes"])
        self.assertIn("overrides", device.faults.active()["stall"]["targets"])


class Power(DeviceCase):
    def test_restart_loses_unsaved_writes_and_counts_a_start(self):
        clock, device, host = self.make()
        starts = device.memory.starts()
        device.control(SET_SETTINGS, with_vector(DUMP_SETTINGS, "settings-fan8-preset"))
        device.bulk_out(0x02, vector("bulk-ov-03"))
        clock.advance(3000)
        device.restart(off_ms=2000)
        self.assertEqual(host.powers, [False])
        self.assertEqual(device.control(GET_SETTINGS).kind, ERROR)
        self.assertEqual(device.interrupt_in(0x83, 64).kind, ERROR)
        self.assertEqual(device.bulk_out(0x02, b"\xc8\x64").kind, ERROR)
        clock.advance(2000)
        self.assertEqual(host.powers, [False, True])
        self.assertEqual(device.control(GET_SETTINGS).data, DUMP_SETTINGS)
        clock.advance(1000)
        report = host.status()
        self.assertEqual(u32(report, 0x14), 10)
        self.assertEqual(u32(report, 0x18), starts + 1)
        self.assertEqual(report[0x11D:0x123], bytes.fromhex("0000000003e8"))

    def test_usb_reset_keeps_state_and_clears_buffers(self):
        clock, device, host = self.make()
        written = with_vector(DUMP_SETTINGS, "settings-fan8-preset")
        device.control(SET_SETTINGS, written)
        device.bulk_out(0x02, vector("bulk-ov-03"))
        device.bulk_out(0x02, vector("query-01"))
        clock.advance(1000)
        device.reset()
        self.assertIsNone(device.interrupt_in(0x83, 64))
        self.assertIsNone(device.bulk_in(0x81, 64))
        self.assertEqual(device.memory.settings, written)
        self.assertEqual(device.state()["overrides"][7], [100, 100, 2000])

    def test_flash_file_across_launches(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "flash.json"
        clock, device, host = self.make(state_path=path)
        written = with_vector(DUMP_SETTINGS, "settings-fan8-preset")
        device.control(SET_SETTINGS, written)
        device.control(SAVE_OUTPUT, vector("save-01"))
        starts = device.memory.starts()
        device.close()
        self.assertTrue(path.exists())
        clock, again, host = self.make(state_path=path)
        self.assertEqual(again.memory.settings, written)
        self.assertEqual(again.memory.starts(), starts + 1)

    def test_state_keys(self):
        clock, device, host = self.make()
        clock.advance(1000)
        state = json.loads(json.dumps(device.state()))
        for key in ("serial", "firmware", "settings", "names", "saved-settings", "saved-names", "overrides",
                    "software", "drive", "temperatures", "flow", "alarms", "faults", "counters", "starts",
                    "environment", "uptime", "saved-checksum", "profile", "signal", "flags", "time-ms",
                    "last-screen"):
            self.assertIn(key, state)
        self.assertEqual(state["time-ms"], 1000)
        self.assertEqual(len(state["drive"]), 8)
        self.assertTrue(any(line.startswith("0 power:") for line in device.events))


class Sessions(DeviceCase):
    def test_coldplate_service_session(self):
        clock, device, host = self.make()
        clock.advance(1000)
        self.assertEqual(len(host.status()), 327)
        device.bulk_out(0x02, vector("query-01"))
        self.assertEqual(device.bulk_in(0x81, 64).data[0], 0x64)
        clock.advance(200)
        self.assertEqual(device.control(GET_SETTINGS).data, DUMP_SETTINGS)
        clock.advance(200)
        self.assertEqual(device.control(GET_NAMES).data, DUMP_NAMES)
        packet = vector("bulk-sw-01")
        for _ in range(3):
            clock.advance(600)
            host.status()
            device.bulk_out(0x02, packet)
            device.bulk_out(0x02, vector("bulk-ov-01"))
        clock.advance(1000)
        self.assertEqual(u16(host.status(), 0x45), 0x0DD2)
        written = with_vector(DUMP_SETTINGS, "settings-profile")
        device.control(SET_SETTINGS, written)
        clock.advance(200)
        self.assertEqual(device.control(GET_SETTINGS).data, written)
        clock.advance(3600)
        device.control(SAVE_OUTPUT, vector("save-01"))
        saved = crc16_usb(written[1:-2])
        seen = []
        for _ in range(3):
            clock.advance(1000)
            seen.append(u16(host.status(), 0x0F))
        self.assertIn(saved, seen[:2], "octo-protocol.md: within 1.04 s")
        device.bulk_out(0x02, vector("query-01"))
        self.assertEqual(device.bulk_in(0x81, 64).data[9], 2)


class BenchTiming(unittest.TestCase):
    def setUp(self):
        self.clock = ManualClock()
        self.device = Device(self.clock)
        self.addCleanup(self.device.close)
        self.host = Host(self.device)

    def test_physical_cadence_independent_of_the_controller_tick(self):
        # R:b1–b20 and the 300-report passive capture on 12 December 2026.
        for i in range(1, 11):
            self.clock.run_until(1010 * i - 1)
            self.assertEqual(self.host.status(), b"")
            self.clock.advance(1)
            self.assertEqual(u32(self.host.status(), 0x14), 1010 * i // 100)
        self.clock.advance(1000)
        self.device.restart()
        self.clock.advance(1009)
        self.assertEqual(self.host.status(), b"")
        self.clock.advance(1)
        self.assertEqual(u32(self.host.status(), 0x14), 10)

    def test_measured_report_latencies_and_the_first_report_after_a_save(self):
        written = edited(DUMP_SETTINGS, PRESET_FAN_8, (100).to_bytes(2, "big"))
        for request, packet, ms in ((GET_SETTINGS, b"", 55), (GET_NAMES, b"", 35),
                                    (SET_NAMES, DUMP_NAMES, 35), (SET_SETTINGS, written, 55)):
            reply = self.device.control(request, packet)
            self.assertEqual((reply.kind, reply.delay_ms), (OK, ms), "R:b1, R:b6, passive reads")
            self.clock.advance(ms)
        self.clock.run_until(990)
        self.assertEqual(self.device.control(SAVE_OUTPUT, vector("save-01")).delay_ms, 5)
        self.clock.run_until(1010)
        self.assertEqual(u16(self.host.status(), 0x0F), 0x5C1F, "P:58, R:b2")

    def test_windows_descriptor_delays(self):
        for args, expected in (((0x80, 6, 0x0100, 0, 64), 6), ((0x80, 6, 0x0200, 0, 255), 8),
                               ((0xC0, 7, 0, 7, 178), 10), ((0x80, 6, 0x0600, 0, 10), 4)):
            self.assertEqual(self.host.get(*args).delay_ms, expected, "Windows physical capture, 12 Dec 2026")

    def test_unpaced_and_fault_latencies(self):
        self.device.faults.set("latency", targets=["settings"], value=7, count=1)
        self.assertEqual(self.device.control(GET_SETTINGS).delay_ms, 62)
        self.device.options.paced = False
        self.assertEqual(self.device.control(GET_SETTINGS).delay_ms, 0)


if __name__ == "__main__":
    unittest.main()
