import re
import struct
from dataclasses import dataclass
from typing import Sequence

STATUS_LEN, SETTINGS_LEN, NAMES_LEN, SAVE_LEN = 327, 1631, 1013, 11
SENSORS_LEN, OVERRIDES_LEN, SOUND_LEN, QUERY_ANSWER_LEN = 51, 63, 51, 12
SCREEN_LEN, SCREEN_SLOTS, LED_CONTROLLERS = 364, 90, 12
SAVE_REPORT = bytes.fromhex("02000000020000000034c6")
QUERY = b"\xc8\x64"
NO_VALUE = 0x7FFF
FAN_BASES = (0x7D, 0x8A, 0x97, 0xA4, 0xB1, 0xBE, 0xCB, 0xD8)
CONTROLLERS = 0xE5
FAN_SETUP, FAN_SETUP_LEN, CHANNEL, CHANNEL_LEN = 0x12, 9, 0x5B, 85

STATUS_ID, SETTINGS_ID, NAMES_ID = 0x01, 0x03, 0x08
SENSORS_SELECTOR, OVERRIDES_SELECTOR, SOUND_SELECTOR, SCREEN_SELECTOR = 0x04, 0x0C, 0x0A, 0x0B
QUERY_ANSWER_ID = 0x64
FANS, CHANNELS, CURVE_POINTS = 8, 8, 16
TEMPERATURE_SENSORS, SOFTWARE_SENSORS, OVERRIDE_CHANNELS = 4, 16, 10
NAME_SLOTS, NAME_SLOT_LEN, NAMES_START = 42, 24, 0x003

SETTINGS_PULSES, SETTINGS_FLOW_CORRECTION, SETTINGS_OFFSETS = 0x06, 0x08, 0x0A
SETTINGS_BRIGHTNESS, SETTINGS_STRIP_FLAGS = 0x304, 0x305
SETTINGS_SIGNAL, SETTINGS_ALARMS, SETTINGS_LIMITS = 0x64F, 0x650, 0x652
SETTINGS_FLOW_LIMIT, SETTINGS_PROFILE, SETTINGS_CHECKSUM = 0x65A, 0x65C, 0x65D

STATUS_SERIAL, STATUS_HARDWARE, STATUS_FIRMWARE, STATUS_SAVED = 0x03, 0x07, 0x0D, 0x0F
STATUS_CURRENT_HALVES = 0x21
STATUS_UPTIME, STATUS_STARTS, STATUS_OPERATING = 0x14, 0x18, 0x1C
STATUS_SENSOR1_RAW = 0x31
STATUS_TEMPERATURES, STATUS_SOFTWARE, STATUS_UNITS = 0x3D, 0x45, 0x65
STATUS_SUPPLY, STATUS_CURRENT, STATUS_POWER, STATUS_FLOW = 0x75, 0x77, 0x79, 0x7B
STATUS_ALARMS_NOW, STATUS_ALARMS_SEEN = 0x137, 0x13B


class PacketError(ValueError):
    pass


def _crc_table() -> tuple[int, ...]:
    table = []
    for byte in range(256):
        crc = byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        table.append(crc)
    return tuple(table)


CRC_TABLE = _crc_table()


def crc16_usb(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc = (crc >> 8) ^ CRC_TABLE[(crc ^ byte) & 0xFF]
    return crc ^ 0xFFFF


def checksum_ok(report: bytes) -> bool:
    return len(report) > 3 and crc16_usb(report[1:-2]) == int.from_bytes(report[-2:], "big")


def sealed(report: bytes) -> bytes:
    report = bytearray(report)
    report[-2:] = crc16_usb(report[1:-2]).to_bytes(2, "big")
    return bytes(report)


def u16(data, offset) -> int:
    return int.from_bytes(data[offset:offset + 2], "big")


def i16(data, offset) -> int:
    return int.from_bytes(data[offset:offset + 2], "big", signed=True)


def u32(data, offset) -> int:
    return int.from_bytes(data[offset:offset + 4], "big")


def put16(data: bytearray, offset, value) -> None:
    data[offset:offset + 2] = (int(value) & 0xFFFF).to_bytes(2, "big")


def put32(data: bytearray, offset, value) -> None:
    data[offset:offset + 4] = (int(value) & 0xFFFFFFFF).to_bytes(4, "big")


def serial_halves(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{5})-(\d{5})", text)
    if match is None:
        raise PacketError(f"serial {text!r} is not AAAAA-BBBBB")
    halves = int(match[1]), int(match[2])
    if max(halves) > 0xFFFF:
        raise PacketError(f"serial {text!r} does not fit two 16-bit halves")
    return halves


def _word_or_none(data, offset) -> int | None:
    value = i16(data, offset)
    return None if value == NO_VALUE else value


def _put_word_or_none(data: bytearray, offset, value: int | None) -> None:
    put16(data, offset, NO_VALUE if value is None else value)


def _need(report: bytes, length: int, first: int, what: str) -> None:
    if len(report) < length:
        raise PacketError(f"{what}: {len(report)} bytes, {length} needed")
    if report[0] != first:
        raise PacketError(f"{what}: starts {report[0]:02x}, not {first:02x}")


def _packet(packet: bytes, length: int, selector: int, what: str) -> None:
    if len(packet) != length or packet[0] != selector:
        raise PacketError(f"{what}: not a {length}-byte packet {selector:02x}")
    if not checksum_ok(packet):
        raise PacketError(f"{what}: bad checksum")


@dataclass(frozen=True)
class FanSetup:
    flags: int
    minimum: int
    maximum: int
    fallback: int
    chart_rpm: int
    hold_minimum: bool
    start_boost: bool


@dataclass(frozen=True)
class Channel:
    mode: int
    preset: int
    source: int
    target: int
    p: int
    i: int
    d: int
    reset: int
    hysteresis: int
    unknown: int
    startup: int
    curve: tuple[tuple[int, int], ...]


def _fan_setup(report: bytes, at: int) -> FanSetup:
    flags = report[at]
    return FanSetup(flags, u16(report, at + 1), u16(report, at + 3), u16(report, at + 5),
                    u16(report, at + 7), bool(flags & 1), bool(flags & 2))


def _channel(report: bytes, base: int) -> Channel:
    curve = tuple((i16(report, base + 0x14 + 2 * i), u16(report, base + 0x34 + 2 * i))
                  for i in range(CURVE_POINTS))
    return Channel(report[base - 1], u16(report, base), u16(report, base + 2), i16(report, base + 4),
                   i16(report, base + 6), u16(report, base + 8), u16(report, base + 10),
                   u16(report, base + 12), u16(report, base + 14), u16(report, base + 16),
                   i16(report, base + 18), curve)


@dataclass(frozen=True)
class Settings:
    raw: bytes
    structure: int
    pulses: int
    flow_correction: int
    sensor_offsets: tuple[int, ...]
    fans: tuple[FanSetup, ...]
    channels: tuple[Channel, ...]
    brightness: int
    strip_flags: int
    signal_output: int
    alarm_switches: int
    temperature_limits: tuple[int, ...]
    flow_limit: int
    profile: int
    checksum: int

    @classmethod
    def parse(cls, report: bytes) -> "Settings":
        report = bytes(report)
        if len(report) < SETTINGS_LEN:
            raise PacketError(f"settings: {len(report)} bytes, {SETTINGS_LEN} needed")
        return cls(
            raw=report,
            structure=u16(report, 0x01),
            pulses=u16(report, SETTINGS_PULSES),
            flow_correction=i16(report, SETTINGS_FLOW_CORRECTION),
            sensor_offsets=tuple(i16(report, SETTINGS_OFFSETS + 2 * n) for n in range(TEMPERATURE_SENSORS)),
            fans=tuple(_fan_setup(report, FAN_SETUP + FAN_SETUP_LEN * n) for n in range(FANS)),
            channels=tuple(_channel(report, CHANNEL + CHANNEL_LEN * n) for n in range(CHANNELS)),
            brightness=report[SETTINGS_BRIGHTNESS],
            strip_flags=u16(report, SETTINGS_STRIP_FLAGS),
            signal_output=report[SETTINGS_SIGNAL],
            alarm_switches=u16(report, SETTINGS_ALARMS),
            temperature_limits=tuple(i16(report, SETTINGS_LIMITS + 2 * n) for n in range(TEMPERATURE_SENSORS)),
            flow_limit=u16(report, SETTINGS_FLOW_LIMIT),
            profile=report[SETTINGS_PROFILE],
            checksum=u16(report, SETTINGS_CHECKSUM),
        )


def build_settings(settings: Settings) -> bytes:
    report = bytearray(settings.raw[:SETTINGS_LEN].ljust(SETTINGS_LEN, b"\0"))
    report[0] = SETTINGS_ID
    put16(report, 0x01, settings.structure)
    put16(report, SETTINGS_PULSES, settings.pulses)
    put16(report, SETTINGS_FLOW_CORRECTION, settings.flow_correction)
    for n, offset in enumerate(settings.sensor_offsets):
        put16(report, SETTINGS_OFFSETS + 2 * n, offset)
    for n, fan in enumerate(settings.fans):
        at = FAN_SETUP + FAN_SETUP_LEN * n
        report[at] = (fan.flags & 0xFC) | int(fan.hold_minimum) | int(fan.start_boost) << 1
        for k, value in enumerate((fan.minimum, fan.maximum, fan.fallback, fan.chart_rpm)):
            put16(report, at + 1 + 2 * k, value)
    for n, channel in enumerate(settings.channels):
        base = CHANNEL + CHANNEL_LEN * n
        report[base - 1] = channel.mode & 0xFF
        words = (channel.preset, channel.source, channel.target, channel.p, channel.i, channel.d,
                 channel.reset, channel.hysteresis, channel.unknown, channel.startup)
        for k, value in enumerate(words):
            put16(report, base + 2 * k, value)
        for i, (temperature, power) in enumerate(channel.curve):
            put16(report, base + 0x14 + 2 * i, temperature)
            put16(report, base + 0x34 + 2 * i, power)
    report[SETTINGS_BRIGHTNESS] = settings.brightness & 0xFF
    put16(report, SETTINGS_STRIP_FLAGS, settings.strip_flags)
    report[SETTINGS_SIGNAL] = settings.signal_output & 0xFF
    put16(report, SETTINGS_ALARMS, settings.alarm_switches)
    for n, limit in enumerate(settings.temperature_limits):
        put16(report, SETTINGS_LIMITS + 2 * n, limit)
    put16(report, SETTINGS_FLOW_LIMIT, settings.flow_limit)
    report[SETTINGS_PROFILE] = settings.profile & 0xFF
    return sealed(report)


def parse_names(report: bytes) -> list[str]:
    _need(report, NAMES_LEN, NAMES_ID, "names")
    texts = []
    for k in range(NAME_SLOTS):
        slot = report[NAMES_START + NAME_SLOT_LEN * k:NAMES_START + NAME_SLOT_LEN * (k + 1)]
        texts.append(slot.split(b"\0", 1)[0].decode("latin-1"))
    return texts


def build_names(texts: Sequence[str], template: bytes) -> bytes:
    if len(texts) > NAME_SLOTS:
        raise PacketError(f"names: {len(texts)} texts for {NAME_SLOTS} slots")
    report = bytearray(template[:NAMES_LEN].ljust(NAMES_LEN, b"\0"))
    report[0] = NAMES_ID
    for k, text in enumerate(texts):
        try:
            encoded = text.encode("latin-1")
        except UnicodeEncodeError as error:
            raise PacketError(f"name {text!r}: {error}") from None
        if len(encoded) > NAME_SLOT_LEN:
            raise PacketError(f"name {text!r} is longer than {NAME_SLOT_LEN} bytes")
        at = NAMES_START + NAME_SLOT_LEN * k
        report[at:at + NAME_SLOT_LEN] = encoded.ljust(NAME_SLOT_LEN, b"\0")
    return sealed(report)


@dataclass(frozen=True)
class FanStatus:
    power: int
    voltage: int
    current: int
    electrical: int
    rpm: int
    torque: int
    flags: int


@dataclass(frozen=True)
class ControllerStatus:
    input_offset: int
    output_offset: int
    scale: int
    output: int


@dataclass(frozen=True)
class Status:
    serial: tuple[int, int]
    hardware: int
    firmware: int
    saved_checksum: int
    uptime: int
    starts: int
    operating_seconds: int
    temperatures: tuple[int | None, ...]
    software: tuple[int | None, ...]
    supply: int
    total_current: int
    total_power: int
    flow: int
    fans: tuple[FanStatus, ...]
    controllers: tuple[ControllerStatus, ...]
    alarms_now: int
    alarms_seen: int
    current_halves: tuple[int, ...] = ()
    sensor1_raw: int | None = None
    software_units: tuple[int, ...] = ()


def build_status(status: Status, template: bytes) -> bytes:
    report = bytearray(template[:STATUS_LEN].ljust(STATUS_LEN, b"\0"))
    report[0] = STATUS_ID
    put16(report, STATUS_SERIAL, status.serial[0])
    put16(report, STATUS_SERIAL + 2, status.serial[1])
    put16(report, STATUS_HARDWARE, status.hardware)
    put16(report, STATUS_FIRMWARE, status.firmware)
    put16(report, STATUS_SAVED, status.saved_checksum)
    put32(report, STATUS_UPTIME, status.uptime)
    put32(report, STATUS_STARTS, status.starts)
    put32(report, STATUS_OPERATING, status.operating_seconds)
    for n, value in enumerate(status.current_halves[:FANS]):
        put16(report, STATUS_CURRENT_HALVES + 2 * n, value)
    if status.sensor1_raw is not None:
        put16(report, STATUS_SENSOR1_RAW, status.sensor1_raw)
    for n, unit in enumerate(status.software_units[:SOFTWARE_SENSORS]):
        report[STATUS_UNITS + n] = unit
    for n, value in enumerate(status.temperatures):
        _put_word_or_none(report, STATUS_TEMPERATURES + 2 * n, value)
    for n, value in enumerate(status.software):
        _put_word_or_none(report, STATUS_SOFTWARE + 2 * n, value)
    put16(report, STATUS_SUPPLY, status.supply)
    put16(report, STATUS_CURRENT, status.total_current)
    put16(report, STATUS_POWER, status.total_power)
    put16(report, STATUS_FLOW, status.flow)
    for fan, base in zip(status.fans, FAN_BASES):
        for k, value in enumerate((fan.power, fan.voltage, fan.current, fan.electrical, fan.rpm, fan.torque)):
            put16(report, base + 2 * k, value)
        report[base + 12] = fan.flags & 0xFF
    for n, controller in enumerate(status.controllers):
        at = CONTROLLERS + 8 * n
        words = (controller.input_offset, controller.output_offset, controller.scale, controller.output)
        for k, value in enumerate(words):
            put16(report, at + 2 * k, value)
    put16(report, STATUS_ALARMS_NOW, status.alarms_now)
    put16(report, STATUS_ALARMS_SEEN, status.alarms_seen)
    return bytes(report)


def parse_status(report: bytes) -> Status:
    _need(report, STATUS_LEN, STATUS_ID, "status")
    fans = tuple(FanStatus(*(u16(report, base + 2 * k) for k in range(6)), report[base + 12])
                 for base in FAN_BASES)
    controllers = tuple(ControllerStatus(i16(report, at), i16(report, at + 2), u16(report, at + 4),
                                         u16(report, at + 6))
                        for at in (CONTROLLERS + 8 * n for n in range(OVERRIDE_CHANNELS)))
    return Status(
        serial=(u16(report, STATUS_SERIAL), u16(report, STATUS_SERIAL + 2)),
        hardware=u16(report, STATUS_HARDWARE),
        firmware=u16(report, STATUS_FIRMWARE),
        saved_checksum=u16(report, STATUS_SAVED),
        uptime=u32(report, STATUS_UPTIME),
        starts=u32(report, STATUS_STARTS),
        operating_seconds=u32(report, STATUS_OPERATING),
        sensor1_raw=u16(report, STATUS_SENSOR1_RAW),
        software_units=tuple(report[STATUS_UNITS:STATUS_UNITS + SOFTWARE_SENSORS]),
        temperatures=tuple(_word_or_none(report, STATUS_TEMPERATURES + 2 * n) for n in range(TEMPERATURE_SENSORS)),
        software=tuple(_word_or_none(report, STATUS_SOFTWARE + 2 * n) for n in range(SOFTWARE_SENSORS)),
        supply=u16(report, STATUS_SUPPLY),
        total_current=u16(report, STATUS_CURRENT),
        total_power=u16(report, STATUS_POWER),
        flow=u16(report, STATUS_FLOW),
        fans=fans,
        controllers=controllers,
        alarms_now=u16(report, STATUS_ALARMS_NOW),
        alarms_seen=u16(report, STATUS_ALARMS_SEEN),
        current_halves=tuple(u16(report, STATUS_CURRENT_HALVES + 2 * n) for n in range(FANS)),
    )


@dataclass(frozen=True)
class SoftwareSensorsPacket:
    values: tuple[int | None, ...]
    units: tuple[int, ...]


def parse_software_sensors(packet: bytes) -> SoftwareSensorsPacket:
    _packet(packet, SENSORS_LEN, SENSORS_SELECTOR, "software sensors")
    return SoftwareSensorsPacket(
        tuple(_word_or_none(packet, 1 + 2 * n) for n in range(SOFTWARE_SENSORS)),
        tuple(packet[1 + 2 * SOFTWARE_SENSORS:1 + 3 * SOFTWARE_SENSORS]))


def build_software_sensors(values: Sequence[int | None], units: Sequence[int]) -> bytes:
    if len(values) != SOFTWARE_SENSORS or len(units) != SOFTWARE_SENSORS:
        raise PacketError(f"software sensors: {SOFTWARE_SENSORS} values and units needed")
    packet = bytearray(SENSORS_LEN)
    packet[0] = SENSORS_SELECTOR
    for n, value in enumerate(values):
        _put_word_or_none(packet, 1 + 2 * n, value)
    packet[1 + 2 * SOFTWARE_SENSORS:1 + 3 * SOFTWARE_SENSORS] = bytes(unit & 0xFF for unit in units)
    return sealed(packet)


def parse_overrides(packet: bytes) -> tuple[tuple[int, int, int], ...]:
    _packet(packet, OVERRIDES_LEN, OVERRIDES_SELECTOR, "overrides")
    return tuple(tuple(i16(packet, 1 + 20 * block + 2 * n) for block in range(3))
                 for n in range(OVERRIDE_CHANNELS))


def build_overrides(overrides: Sequence[tuple[int, int, int]]) -> bytes:
    if len(overrides) != OVERRIDE_CHANNELS:
        raise PacketError(f"overrides: {OVERRIDE_CHANNELS} channels needed")
    packet = bytearray(OVERRIDES_LEN)
    packet[0] = OVERRIDES_SELECTOR
    for n, words in enumerate(overrides):
        for block, value in enumerate(words):
            put16(packet, 1 + 20 * block + 2 * n, value)
    return sealed(packet)


def parse_sound(packet: bytes) -> bytes:
    _packet(packet, SOUND_LEN, SOUND_SELECTOR, "sound")
    return bytes(packet[1:-2])


@dataclass(frozen=True)
class ScreenPacket:
    controller: int
    count: int
    raw: bytes


def parse_screen(packet: bytes) -> ScreenPacket:
    packet = bytes(packet)
    if len(packet) != SCREEN_LEN or packet[0] != SCREEN_SELECTOR:
        raise PacketError(f"screen: not a {SCREEN_LEN}-byte packet {SCREEN_SELECTOR:02x}")
    controller, count = packet[1], packet[2]
    if controller >= LED_CONTROLLERS:
        raise PacketError(f"screen: LED controller {controller}, not 0..{LED_CONTROLLERS - 1}")
    if not 1 <= count <= SCREEN_SLOTS:
        raise PacketError(f"screen: {count} LEDs, not 1..{SCREEN_SLOTS}")
    return ScreenPacket(controller, count, packet)


def is_query(packet: bytes) -> bool:
    return bytes(packet) == QUERY


def query_answer(serial: tuple[int, int], hardware: int, firmware: int, profile: int) -> bytes:
    return struct.pack(">BHHHHBH", QUERY_ANSWER_ID, serial[0] & 0xFFFF, serial[1] & 0xFFFF,
                       hardware & 0xFFFF, firmware & 0xFFFF, profile & 0xFF, 0)


def is_save(report: bytes) -> bool:
    return bytes(report) == SAVE_REPORT
