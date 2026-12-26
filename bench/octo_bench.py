#!/usr/bin/env python3
"""Write tests on the OCTO's output 8 over hidraw: a baseline, guarded writes, a restore.

  octo_bench.py baseline           read settings, names and status reports; store them with the
                                   pump's band (reads only)
  octo_bench.py plan [TEST...]     print what each test would write, as byte diffs against the
                                   baseline (reads only the stored baseline)
  octo_bench.py run TEST...        take a fresh baseline, run the tests, restore after each one,
                                   at the end, on an abort and on Ctrl-C
  octo_bench.py restore            put the bytes the last run's tests write back to the baseline, save,
                                   read back, compare byte for byte
  octo_bench.py verify             compare the device with the baseline (reads only)
  octo_bench.py list               list the tests and the questions they answer

Tests: b1 b2 b4 b5 b6 b12 b13 b14 b17 b17-flow b18 b19 b20. See list for the scope of "all".

Every settings write is built from the baseline and passes a guard: only the test's declared
bytes (output 8's setup and channel, the strip flags, LED record 12's effect, the alarm
fields) and the checksum may differ from the baseline, and the device's fresh read must equal
what the harness last wrote. Output 7 (the pump), every other channel, the head, the signal
output and the profile byte must equal the baseline, or nothing is sent. Names writes may
change slot 7 (output 8) only. The save is the known report; only b5 clears its checksum.
No bulk transfer, no profile switch, no structure other than 2. Writers take the Coldplate node lock.

Results go to local/bench/<UTC time>/ beside this folder, or --out DIR.
"""

import argparse
import datetime as dt
import errno
import fcntl
import hashlib
import json
import os
import select
import signal
import struct
import sys
import time
import tomllib
from pathlib import Path

SETTINGS_LEN, NAMES_LEN, STATUS_LEN, SAVE_LEN = 1631, 1013, 327, 11
SAVE = bytes.fromhex("02000000020000000034c6")
SAVE_BAD_CRC = SAVE[:9] + b"\x00\x00"
VENDOR, PRODUCT, FIRMWARE = 0x0C70, 0xF011, 1021
HID_ID = "HID_ID=0003:00000C70:0000F011"
SPACING = 0.2
REFUSED_READ = (errno.EPIPE, errno.EIO, errno.EAGAIN)
REFUSED_WRITE = (errno.EPIPE, errno.EAGAIN)

FAN_SETUP, CHANNEL_MODE, CHANNEL_LEN = 0x12, 0x5A, 85
LED_BASE, LED_LEN = 0x307, 70
SIGNAL, ALARMS, LIMITS, FLOW_LIMIT, PROFILE, SET_CRC = 0x64F, 0x650, 0x652, 0x65A, 0x65C, 0x65D
NAMES_START, SLOT_LEN, NAMES_CRC = 0x003, 24, 0x3F3
TEST_FAN, PUMP_FAN = 7, 6

S_SAVED, S_FIRMWARE, S_UPTIME, S_STARTS = 0x0F, 0x0D, 0x14, 0x18
S_TEMPS, S_SOFT, S_FLOW, S_FANS, S_CTRL = 0x3D, 0x45, 0x7B, 0x7D, 0xE5
S_ALARMS_NOW, S_ALARMS_SEEN = 0x137, 0x13B

BIT_FAN8, BIT_SENSOR1, BIT_SENSOR3, BIT_SENSOR4, BIT_FLOW = 0x0080, 0x0100, 0x0400, 0x0800, 0x1000
ALARM_BITS_ALLOWED = BIT_FAN8 | BIT_SENSOR1 | BIT_SENSOR3 | BIT_SENSOR4 | BIT_FLOW

PUMP_BAND_MARGIN = 200
FAN_NOISE = 150
SENSOR_NOISE = 5
OUTPUT_UNDER_ALARM_NOISE = 50
RPM_FLOOR = 0.7
CLEAR_LIMIT = 60
TIMING_DELAYS, TIMING_TRIES = (100, 50, 10), 3


def setup_range(fan):
    return range(FAN_SETUP + 9 * fan, FAN_SETUP + 9 * fan + 9)


def channel_range(ch):
    return range(CHANNEL_MODE + CHANNEL_LEN * ch, CHANNEL_MODE + CHANNEL_LEN * (ch + 1))


def ch_mode(ch):
    return CHANNEL_MODE + CHANNEL_LEN * ch


def ch_field(ch, offset):
    return CHANNEL_MODE + 1 + CHANNEL_LEN * ch + offset


def slot_range(slot):
    return range(NAMES_START + SLOT_LEN * slot, NAMES_START + SLOT_LEN * (slot + 1))


OUT8_SETUP = set(setup_range(TEST_FAN))
OUT8_CHANNEL = set(channel_range(TEST_FAN))
OUT8 = OUT8_SETUP | OUT8_CHANNEL
STRIPS = set(range(0x304, 0x307))
LED12_EFFECT = LED_BASE + LED_LEN * 11 + 3
ALARM_SWITCHES = {ALARMS, ALARMS + 1}
SENSOR_LIMITS = set(range(LIMITS, LIMITS + 8))
FLOW_LIMITS = {FLOW_LIMIT, FLOW_LIMIT + 1}
SETTINGS_CRC = {SET_CRC, SET_CRC + 1}
SETTINGS_UNIVERSE = OUT8 | STRIPS | {LED12_EFFECT} | ALARM_SWITCHES | SENSOR_LIMITS | FLOW_LIMITS | SETTINGS_CRC
NAMES_UNIVERSE = set(slot_range(TEST_FAN)) | {NAMES_CRC, NAMES_CRC + 1}
NAMES_TESTS = {"b1", "b4", "b20"}
PUMP_BYTES = set(setup_range(PUMP_FAN)) | set(channel_range(PUMP_FAN))
NEVER = (PUMP_BYTES | set(range(0, 0x12)) | {SIGNAL, PROFILE}
         | set().union(*(setup_range(f) for f in range(7)), *(channel_range(c) for c in range(7))))
assert not SETTINGS_UNIVERSE & NEVER
assert LED12_EFFECT == 0x60C and min(OUT8_CHANNEL) == 0x2AD and max(OUT8_CHANNEL) == 0x301
assert min(PUMP_BYTES - set(setup_range(PUMP_FAN))) == 0x258

QUESTIONS = {
    "b1": "The rule for status 0x0F after unsaved settings writes, a names write and a save",
    "b2": "The kernel driver's save: the known save bytes as feature report 2",
    "b4": "A names write with a bad CRC, or 1012 bytes long",
    "b5": "A save with a bad CRC (bytes 1..8 the known save)",
    "b6": "A read 100, 50 and 10 ms after a settings write",
    "b12": "Strip status words 0x125 and 0x12D with the strips switched on",
    "b13": "Output 8's running state on target -> curve, follower -> curve, and with curve points out of order or shared",
    "b14": "P above 32767 and minimum above maximum: stored and echoed, refused, or acted on",
    "b17": "Alarm bits 10, 11 (sensors 3, 4) and bit 7 (output 8 speed) in 0x137 and 0x13B, and their delay",
    "b17-flow": "The flow alarm bit 12 and its delay, with a 1.0 l/h lower limit",
    "b18": "Negative sensor limits read signed; whether an alarm needs > or >=",
    "b19": "Unknown LED effect codes 06, 19 and 20 stored and read back",
    "b20": "Names: a 24-byte slot with no 00, and bytes above 0x7F",
}
ALL = ["b1", "b13", "b14", "b20", "b2"]
LEFT_OUT = {
    "b3": "Settings writes with a bad CRC or length need the owner present (class C); 1632 bytes and structure 3 never run",
    "b7..b11, b15, b16, b12 scale": "Need bulk packets, so the service stopped by the owner (class B)",
    "b14 mode 11+, source 21+, signal output 4, profile 0/5": "Out-of-range indexes could crash the device; profile writes break the owner's rule",
    "b21, b22, d1..d13": "Need a USB reset, suspend, power cuts or bench hardware",
    "b6 write after write, read at 0 ms": "On 12 Dec 2026 firmware 1021 stopped answering feature requests "
                                          "during the second close pair of writes. The service was also reading. "
                                          "A replug cleared it. A read at 0 ms was refused once",
}


class Refused(Exception):
    pass


class Abort(Exception):
    pass


class Transient(Exception):
    pass


class DeviceError(Exception):
    def __init__(self, op, err, detail=None):
        super().__init__(f"{op}: {detail or os.strerror(err)} ({errno.errorcode.get(err, err)})")
        self.op, self.errno = op, err


def u16(data, offset):
    return int.from_bytes(data[offset:offset + 2], "big")


def i16(data, offset):
    return int.from_bytes(data[offset:offset + 2], "big", signed=True)


def u32(data, offset):
    return int.from_bytes(data[offset:offset + 4], "big")


def be16(value):
    return (value & 0xFFFF).to_bytes(2, "big")


def crc16_usb(data):
    crc = 0xFFFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc ^ 0xFFFF


def crc_ok(report):
    return crc16_usb(report[1:-2]) == u16(report, len(report) - 2)


def sealed(report):
    report = bytearray(report)
    report[-2:] = crc16_usb(report[1:-2]).to_bytes(2, "big")
    return bytes(report)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def ioc(direction, nr, size):
    return (direction << 30) | (size << 16) | (ord("H") << 8) | nr


HIDIOCGRAWINFO = ioc(2, 0x03, 8)
assert ioc(3, 0x06, SETTINGS_LEN) == 0xC65F4806 and ioc(3, 0x07, NAMES_LEN) == 0xC3F54807


SETUP_FIELDS = {0: "flags", 1: "minimum", 3: "maximum", 5: "fallback", 7: "chart rpm"}
CHANNEL_FIELDS = {0: "preset", 2: "source", 4: "target", 6: "P", 8: "I", 10: "D", 12: "reset time",
                  14: "hysteresis", 16: "unknown", 18: "startup temperature"}


def output_name(n):
    return f"output {n + 1}" + (" (pump)" if n == PUMP_FAN else "")


def settings_field(offset):
    if offset == 0:
        return "report ID"
    if offset < 0x12:
        heads = {1: "structure", 3: "unknown 0x03", 4: "unknown 0x04", 6: "flow pulses", 8: "flow correction"}
        for start, name in heads.items():
            if start <= offset < start + (1 if start == 3 else 2):
                return name
        return f"sensor {(offset - 0x0A) // 2 + 1} offset"
    if offset < CHANNEL_MODE:
        fan, rel = divmod(offset - FAN_SETUP, 9)
        field = max(k for k in SETUP_FIELDS if k <= rel)
        return f"{output_name(fan)} setup {SETUP_FIELDS[field]}"
    if offset < 0x302:
        ch, rel = divmod(offset - CHANNEL_MODE, CHANNEL_LEN)
        if rel == 0:
            return f"{output_name(ch)} mode"
        rel -= 1
        if rel < 0x14:
            return f"{output_name(ch)} {CHANNEL_FIELDS[rel & ~1]}"
        if rel < 0x34:
            return f"{output_name(ch)} curve point {(rel - 0x14) // 2 + 1} temperature"
        return f"{output_name(ch)} curve point {(rel - 0x34) // 2 + 1} power"
    if offset < 0x304:
        return "unknown 0x302"
    if offset == 0x304:
        return "strip brightness"
    if offset < LED_BASE:
        return "strip flags"
    if offset < SIGNAL:
        rec, rel = divmod(offset - LED_BASE, LED_LEN)
        names = {0: "strip", 1: "first LED", 2: "LED count", 3: "effect", 4: "flags", 6: "source"}
        return f"LED record {rec + 1} " + names.get(rel if rel < 4 else rel & ~1, f"+{rel}")
    if offset == SIGNAL:
        return "signal output"
    if offset in ALARM_SWITCHES:
        return "alarm switches"
    if offset in SENSOR_LIMITS:
        return f"sensor {(offset - LIMITS) // 2 + 1} upper limit"
    if offset in FLOW_LIMITS:
        return "flow lower limit"
    if offset == PROFILE:
        return "profile"
    return "checksum"


def names_field(offset):
    if offset < NAMES_START:
        return "head"
    if offset >= NAMES_CRC:
        return "checksum"
    slot = (offset - NAMES_START) // SLOT_LEN
    return f"name slot {slot}" + (f" ({output_name(slot)})" if slot < 8 else "")


def diff_fields(old, new, namer):
    size = max(len(old), len(new))
    differ = [i for i in range(size) if (old[i] if i < len(old) else None) != (new[i] if i < len(new) else None)]
    spans = []
    for i in differ:
        if spans and spans[-1][1] > i:
            continue
        name, lo, hi = namer(min(i, size - 1)), i, i + 1
        while lo > 0 and namer(lo - 1) == name:
            lo -= 1
        while hi < size and namer(hi) == name:
            hi += 1
        spans.append([lo, hi, name])
    show = lambda data, lo, hi: "".join(f"{data[j]:02x}" if j < len(data) else "--" for j in range(lo, hi))
    return [{"field": name, "start": lo, "end": hi, "old": show(old, lo, hi), "new": show(new, lo, hi)}
            for lo, hi, name in spans]


def diff_text(old, new, namer, indent="    "):
    lines = []
    for d in diff_fields(old, new, namer):
        span = f"0x{d['start']:03X}" + (f"..0x{d['end'] - 1:03X}" if d["end"] - d["start"] > 1 else "")
        lines.append(f"{indent}{span:16} {d['field']}: {d['old']} -> {d['new']}")
    return lines or [f"{indent}(no difference)"]


def guard_settings(new, baseline, allowed, alarm_mask, current=None):
    if len(new) != SETTINGS_LEN or new[0] != 0x03:
        raise Refused(f"bad settings report of {len(new)} bytes")
    if new[1:3] != b"\x00\x02" or new[1:3] != baseline[1:3]:
        raise Refused("structure is not 0x0002")
    if not crc_ok(new):
        raise Refused("settings checksum does not match")
    extra = set(allowed) - SETTINGS_UNIVERSE
    if extra:
        raise Refused(f"test declares bytes outside output 8, strips, LED 12 effect and alarms: {sorted(extra)}")
    for i in range(SETTINGS_LEN):
        if new[i] != baseline[i] and i not in allowed and i not in SETTINGS_CRC:
            raise Refused(f"byte 0x{i:03X} ({settings_field(i)}) would differ from the baseline")
    for i in NEVER:
        if new[i] != baseline[i]:
            raise Refused(f"byte 0x{i:03X} ({settings_field(i)}) is never written")
    changed = u16(new, ALARMS) ^ u16(baseline, ALARMS)
    stray = changed & ~(alarm_mask & ALARM_BITS_ALLOWED)
    if stray:
        raise Refused(f"alarm switch bits {stray:#06x} are not the test's")
    if current is not None:
        guard_current(current, baseline, SETTINGS_UNIVERSE, settings_field, "settings")


def guard_names(new, baseline, current=None):
    if len(new) != NAMES_LEN or new[0] != 0x08 or new[1:3] != baseline[1:3]:
        raise Refused("names report has the wrong length or head")
    if not crc_ok(new):
        raise Refused("names checksum does not match")
    for i in range(NAMES_LEN):
        if new[i] != baseline[i] and i not in NAMES_UNIVERSE:
            raise Refused(f"names byte 0x{i:03X} ({names_field(i)}) would differ from the baseline")
    if current is not None:
        guard_current(current, baseline, NAMES_UNIVERSE, names_field, "names")


def foreign_bytes(current, baseline, universe, mask=None):
    out = [i for i in range(len(baseline)) if current[i] != baseline[i] and i not in universe
           and not (mask is not None and i in ALARM_SWITCHES)]
    stray = (u16(current, ALARMS) ^ u16(baseline, ALARMS)) & ~mask if mask is not None else 0
    return out, stray


def guard_current(current, baseline, universe, namer, what, mask=None):
    out, stray = foreign_bytes(current, baseline, universe, mask)
    if out:
        i = out[0]
        raise Refused(f"the device's {what} differ from the baseline at 0x{i:03X} ({namer(i)}), which this run's "
                      f"tests do not write: something else changed them. Writing would change them back; that is "
                      f"the owner's call")
    if stray:
        raise Refused(f"alarm switch bits {stray:#06x} differ from the baseline, and this run's tests do not switch "
                      f"them: something else changed them; that is the owner's call")


def restore_report(current, baseline, universe, mask=None):
    out = bytearray(current)
    for i in universe:
        if i < len(out) - 2 and not (mask is not None and i in ALARM_SWITCHES):
            out[i] = baseline[i]
    if mask:
        out[ALARMS:ALARMS + 2] = be16((u16(current, ALARMS) & ~mask) | (u16(baseline, ALARMS) & mask))
    return sealed(out)


def guard_restore(new, current, baseline, universe, mask, length, report_id):
    if len(new) != length or new[0] != report_id or len(current) != length or len(baseline) != length:
        raise Refused(f"bad restore report for ID {report_id:#x}")
    if new[1:3] != baseline[1:3] or current[1:3] != baseline[1:3]:
        raise Refused("the restore report's head differs from the baseline's")
    if not crc_ok(new):
        raise Refused("the restore report's checksum does not match")
    crc = {length - 2, length - 1}
    for i in range(length):
        if new[i] != current[i] and i not in universe and i not in crc and not (mask is not None and i in ALARM_SWITCHES):
            raise Refused(f"the restore would change byte 0x{i:03X}, outside the bytes the tests write")
    if report_id == 0x03:
        if any(new[i] != current[i] for i in NEVER):
            raise Refused("the restore would change a byte that is never written")
        if mask is not None and (u16(new, ALARMS) ^ u16(current, ALARMS)) & ~(mask & ALARM_BITS_ALLOWED):
            raise Refused("the restore would change alarm switch bits that no test of this run switches")


def guard_save(report):
    if len(report) != SAVE_LEN or report[:9] != SAVE[:9]:
        raise Refused("save bytes 0..8 differ from the known save")
    if report not in (SAVE, SAVE_BAD_CRC):
        raise Refused("only the known save and b5's cleared checksum are sent")


def find_node():
    found = []
    for uevent in sorted(Path("/sys/class/hidraw").glob("hidraw*/device/uevent")):
        try:
            if HID_ID in uevent.read_text().splitlines():
                found.append(Path("/dev") / uevent.parent.parent.name)
        except OSError:
            continue
    if len(found) != 1:
        raise Refused(f"found {len(found)} OCTO hidraw nodes; name one with --device")
    return str(found[0])


def holders(node):
    out = []
    try:
        target = os.path.realpath(node)
    except OSError:
        return out
    for fd_dir in Path("/proc").glob("[0-9]*/fd"):
        pid = int(fd_dir.parent.name)
        if pid == os.getpid():
            continue
        try:
            for fd in fd_dir.iterdir():
                if os.readlink(fd) == target:
                    out.append({"pid": pid, "name": (fd_dir.parent / "comm").read_text().strip()})
                    break
        except OSError:
            continue
    return out


class Octo:
    def __init__(self, path, log, *, writing):
        self.path, self.log = path, log
        self.fd = os.open(path, (os.O_RDWR if writing else os.O_RDONLY) | os.O_CLOEXEC)
        if writing:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                os.close(self.fd)
                raise Refused(f"cannot lock {path} for exclusive writes: {error}") from error
        self.last = 0.0
        self.requests = []
        self.wrote = False

    def close(self):
        os.close(self.fd)

    def rawinfo(self):
        buf = bytearray(8)
        fcntl.ioctl(self.fd, HIDIOCGRAWINFO, buf, True)
        bus, vendor, product = struct.unpack("<IHH", buf)
        return bus, vendor, product

    def pace(self, spacing=SPACING):
        wait = self.last + spacing - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def _ioctl(self, op, request, buf, want):
        start = time.monotonic()
        got, detail = None, None
        try:
            got = fcntl.ioctl(self.fd, request, buf, True)
            err = 0
        except OSError as e:
            err = e.errno
        self.last = time.monotonic()
        took = round((self.last - start) * 1000, 1)
        if not err and got != want:
            err, detail = errno.EIO, f"{got} of {want} bytes"
        self.requests.append({"op": op, "at": time.time(), "ms": took, "errno": err, "length": got})
        if err:
            raise DeviceError(op, err, detail)
        return took

    def get(self, report_id, length, spacing=SPACING, retry=True):
        self.pace(spacing)
        buf = bytearray(length)
        buf[0] = report_id
        try:
            self._ioctl(f"get {report_id:#04x}", ioc(3, 0x07, length), buf, length)
        except DeviceError as e:
            if not retry or e.errno not in REFUSED_READ:
                raise
            self.log(f"  read {report_id:#04x} refused ({e}); again in 200 ms")
            time.sleep(SPACING)
            buf = bytearray(length)
            buf[0] = report_id
            self._ioctl(f"get {report_id:#04x} again", ioc(3, 0x07, length), buf, length)
        return bytes(buf)

    def set_feature(self, data, retry=True):
        self.pace()
        self.wrote = True
        buf = bytearray(data)
        op = f"set {data[0]:#04x} ({len(data)} bytes)"
        try:
            return self._ioctl(op, ioc(3, 0x06, len(data)), buf, len(data))
        except DeviceError as e:
            if not retry or e.errno not in REFUSED_WRITE:
                raise
            self.log(f"  {op} refused ({e}); again in 200 ms")
            time.sleep(SPACING)
            return self._ioctl(op + " again", ioc(3, 0x06, len(data)), bytearray(data), len(data))

    def write_output(self, data):
        self.pace()
        self.wrote = True
        start = time.monotonic()
        try:
            n = os.write(self.fd, data)
            err = 0 if n == len(data) else errno.EIO
        except OSError as e:
            err = e.errno
        self.last = time.monotonic()
        took = round((self.last - start) * 1000, 1)
        self.requests.append({"op": f"write {data.hex()}", "at": time.time(), "ms": took, "errno": err})
        if err:
            raise DeviceError("output report", err)
        return took

    def settings(self, **kw):
        data = self.get(0x03, SETTINGS_LEN, **kw)
        return data

    def names(self, **kw):
        return self.get(0x08, NAMES_LEN, **kw)

    def drain(self):
        while select.select([self.fd], [], [], 0)[0]:
            try:
                if not os.read(self.fd, 1024):
                    raise Abort("device closed while draining status reports")
            except BlockingIOError:
                break

    def status(self, timeout=5.0, fresh=False):
        if fresh:
            self.drain()
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise Abort(f"no status report within {timeout:.0f} s")
            if not select.select([self.fd], [], [], left)[0]:
                continue
            try:
                data = os.read(self.fd, 1024)
            except OSError as e:
                raise Abort(f"status read failed: {os.strerror(e.errno)}; the device may be gone")
            if len(data) >= STATUS_LEN and data[0] == 0x01:
                return data[:STATUS_LEN]


def words(s):
    fans = [S_FANS + 13 * n for n in range(8)]
    return {
        "uptime": u32(s, S_UPTIME), "starts": u32(s, S_STARTS), "saved": u16(s, S_SAVED),
        "sensor1": i16(s, S_TEMPS), "sensor3": i16(s, S_TEMPS + 4), "sensor4": i16(s, S_TEMPS + 6),
        "soft16": i16(s, S_SOFT + 30), "flow": u16(s, S_FLOW),
        "power": [u16(s, b) for b in fans], "rpm": [u16(s, b + 8) for b in fans],
        "flags": [s[b + 12] for b in fans],
        "out8": {"voltage": u16(s, fans[7] + 2), "current": u16(s, fans[7] + 4)},
        "ctrl": [[i16(s, S_CTRL + 8 * n), i16(s, S_CTRL + 8 * n + 2), u16(s, S_CTRL + 8 * n + 4),
                  u16(s, S_CTRL + 8 * n + 6)] for n in range(10)],
        "alarms_now": u16(s, S_ALARMS_NOW), "alarms_seen": u16(s, S_ALARMS_SEEN),
    }


def identity(st):
    return {"serial": f"{u16(st, 0x03):05d}-{u16(st, 0x05):05d}", "firmware": u16(st, S_FIRMWARE),
            "uptime": u32(st, S_UPTIME), "starts": u32(st, S_STARTS)}


def decode_channels(st):
    out = []
    for ch in range(8):
        out.append({"mode": st[ch_mode(ch)], "preset": u16(st, ch_field(ch, 0)), "source": u16(st, ch_field(ch, 2)),
                    "temps": [i16(st, ch_field(ch, 0x14 + 2 * i)) for i in range(16)],
                    "powers": [u16(st, ch_field(ch, 0x34 + 2 * i)) for i in range(16)],
                    "minimum": u16(st, FAN_SETUP + 9 * ch + 1), "maximum": u16(st, FAN_SETUP + 9 * ch + 3)})
    return out


def follow_chain(channels, ch):
    seen = []
    while 3 <= channels[ch]["mode"] <= 10 and ch not in seen:
        seen.append(ch)
        ch = channels[ch]["mode"] - 3
    return seen + [ch]


def preflight_layout(st):
    problems, notes = [], []
    channels = decode_channels(st)
    for ch in range(7):
        if TEST_FAN in follow_chain(channels, ch)[1:]:
            problems.append(f"{output_name(ch)} follows output 8 (chain {follow_chain(channels, ch)})")
    if TEST_FAN != follow_chain(channels, TEST_FAN)[-1]:
        notes.append("output 8 follows another output in the baseline")
    for ch in range(8):
        if channels[ch]["source"] == 20 and channels[ch]["mode"] in (1, 2):
            notes.append(f"{output_name(ch)} uses software sensor 16")
    for rec in range(12):
        src = u16(st, LED_BASE + LED_LEN * rec + 6)
        if src in (35, 36):
            notes.append(f"LED record {rec + 1} follows output 8")
    pump = channels[PUMP_FAN]
    notes.append(f"pump: mode {pump['mode']}, source {pump['source']:#06x}, preset {pump['preset']}, "
                 f"minimum {pump['minimum']}, maximum {pump['maximum']}")
    return problems, notes


def curve_value(ch, t):
    temps, powers = ch["temps"], ch["powers"]
    if t <= temps[0]:
        return powers[0]
    for i in range(15):
        a, b = temps[i], temps[i + 1]
        if a <= t <= b:
            if b == a:
                return powers[i + 1]
            return powers[i] + (powers[i + 1] - powers[i]) * (t - a) / (b - a)
    return powers[-1]


def pump_model(st):
    ch = decode_channels(st)[PUMP_FAN]
    if ch["mode"] == 0:
        return lambda t: ch["preset"]
    if ch["mode"] == 2 and ch["source"] == 0:
        return lambda t: ch["minimum"] + curve_value(ch, t) * (ch["maximum"] - ch["minimum"]) / 10000
    return None


def make_band(st, samples):
    power = [w["power"][PUMP_FAN] for w in samples]
    rpm = [w["rpm"][PUMP_FAN] for w in samples]
    model = pump_model(st)
    model_ok = False
    if model is not None:
        model_ok = all(abs(model(w["sensor1"]) - w["power"][PUMP_FAN]) <= 100 for w in samples)
    return {"power": [min(power) - PUMP_BAND_MARGIN, max(power) + PUMP_BAND_MARGIN],
            "rpm": [int(min(rpm) * 0.9), int(max(rpm) * 1.1 + 1)], "rpm_floor": int(min(rpm) * RPM_FLOOR),
            "flags": samples[-1]["flags"][PUMP_FAN],
            "echo": [samples[-1]["ctrl"][n][:3] for n in range(8)],
            "sensor1": [min(w["sensor1"] for w in samples), max(w["sensor1"] for w in samples)],
            "model_ok": model_ok, "alarms_now": samples[-1]["alarms_now"],
            "alarms_seen": samples[-1]["alarms_seen"], "starts": samples[-1]["starts"],
            "out8_power": samples[-1]["power"][TEST_FAN], "out8_rpm": samples[-1]["rpm"][TEST_FAN]}


class Watcher:
    def __init__(self, baseline_settings, band):
        self.model = pump_model(baseline_settings) if band.get("model_ok") else None
        self.pump_steady = decode_channels(baseline_settings)[PUMP_FAN]["mode"] in (0, 2)
        self.band = band
        self.ref = None
        self.prev = None
        self.rpm_out = 0
        self.alarm_mask = 0
        self.alarm_ref = None
        self.out8_ref = None

    def new_test(self, mask):
        self.alarm_mask = mask
        self.alarm_ref = self.out8_ref = None

    def rpm_floor(self, t):
        b = self.band
        floor = b.get("rpm_floor", int(b["rpm"][0] / 0.9 * RPM_FLOOR))
        if self.model:
            low = b["power"][0] + PUMP_BAND_MARGIN
            expect = self.model(t)
            if 0 < expect < low:
                floor = int(floor * expect / low)
        return floor

    def compared(self, w, ref, why):
        ctrls = range(PUMP_FAN + 1) if self.pump_steady else range(PUMP_FAN)
        for n in range(PUMP_FAN):
            if abs(w["power"][n] - ref["power"][n]) > FAN_NOISE:
                raise Abort(f"{output_name(n)} power {ref['power'][n]} -> {w['power'][n]} {why}")
        for n in ctrls:
            if abs(w["ctrl"][n][3] - ref["ctrl"][n][3]) > FAN_NOISE:
                raise Abort(f"{output_name(n)} controller output {ref['ctrl'][n][3]} -> {w['ctrl'][n][3]} {why}")

    def check(self, w):
        b = self.band
        if self.prev is not None and (w["uptime"] < self.prev["uptime"] or w["starts"] != self.prev["starts"]):
            raise Abort(f"device restarted: uptime {self.prev['uptime']} -> {w['uptime']}, "
                        f"starts {self.prev['starts']} -> {w['starts']}")
        if w["starts"] != b["starts"]:
            raise Abort(f"device start count {w['starts']} differs from the band's {b['starts']}")
        p, t = w["power"][PUMP_FAN], w["sensor1"]
        in_band = b["power"][0] <= p <= b["power"][1]
        if not in_band and not (self.model and abs(self.model(t) - p) <= PUMP_BAND_MARGIN):
            raise Abort(f"pump power {p} outside its band {b['power']} at sensor 1 = {t / 100:.2f} C")
        lo, hi = b["sensor1"]
        rpm = w["rpm"][PUMP_FAN]
        if lo - 30 <= t <= hi + 30:
            rpm_ok, rule = b["rpm"][0] <= rpm <= b["rpm"][1], f"outside {b['rpm']}"
        else:
            floor = self.rpm_floor(t)
            rpm_ok, rule = rpm >= floor, f"below {floor} (sensor 1 at {t / 100:.2f} C, off the band's range)"
        if rpm_ok:
            self.rpm_out = 0
        else:
            self.rpm_out += 1
            if self.rpm_out >= 2:
                raise Abort(f"pump speed {rpm} rpm {rule} for 2 reports")
        if w["flags"][PUMP_FAN] != b["flags"]:
            raise Abort(f"pump flags {w['flags'][PUMP_FAN]:#04x}, baseline {b['flags']:#04x}")
        for n in range(8):
            if n != TEST_FAN and w["ctrl"][n][:3] != b["echo"][n]:
                raise Abort(f"{output_name(n)} controller echo {w['ctrl'][n][:3]} left {b['echo'][n]}")
        stray = ((w["alarms_now"] & ~b["alarms_now"]) | (w["alarms_seen"] & ~b["alarms_seen"])) & ~self.alarm_mask
        if stray:
            raise Abort(f"alarm bits {stray:#06x} that the test did not switch on")
        raised = w["alarms_now"] & ~b["alarms_now"]
        if raised:
            ref = self.alarm_ref or self.ref
            if ref is not None:
                self.compared(w, ref, f"under alarm bits {raised:#06x}")
                if abs(p - ref["power"][PUMP_FAN]) > OUTPUT_UNDER_ALARM_NOISE:
                    raise Abort(f"pump power moved {ref['power'][PUMP_FAN]} -> {p} under an alarm")
            if self.out8_ref is not None and abs(w["power"][TEST_FAN] - self.out8_ref) > OUTPUT_UNDER_ALARM_NOISE:
                raise Abort(f"output 8 power moved {self.out8_ref} -> {w['power'][TEST_FAN]} under an alarm")
        elif self.ref is None or abs(t - self.ref["sensor1"]) >= SENSOR_NOISE:
            self.ref = w
        else:
            self.compared(w, self.ref, "while sensor 1 held still")
        self.prev = w


def utc_stamp():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def coldplated_pids():
    out = []
    for comm in Path("/proc").glob("[0-9]*/comm"):
        try:
            if comm.read_text().strip() == "coldplated" and int(comm.parent.name) != os.getpid():
                out.append(int(comm.parent.name))
        except (OSError, ValueError):
            continue
    return out


def process_env(pid):
    try:
        raw = Path(f"/proc/{pid}/environ").read_bytes()
    except OSError:
        return None
    return dict(kv.split("=", 1) for kv in raw.decode(errors="replace").split("\0") if "=" in kv)


def user_dirs_documents(config, home):
    try:
        text = (config / "user-dirs.dirs").read_text()
    except OSError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("XDG_DOCUMENTS_DIR="):
            value = line.split("=", 1)[1].strip().strip('"')
            path = home / value[5:].lstrip("/") if value.startswith("$HOME") else Path(value)
            return path if path.is_absolute() and path != home else None
    return None


def engine_candidates(env):
    home = Path(env.get("HOME") or Path.home())

    def base(key, fallback):
        value = env.get(key)
        return Path(value) if value and Path(value).is_absolute() else home / fallback

    config = base("XDG_CONFIG_HOME", ".config")
    out = []
    named = env.get("COLDPLATE_FOLDER")
    if named and Path(named).is_absolute():
        out.append(Path(named) / "settings" / "engine.toml")
    for cfg in (config, home / ".config"):
        docs = user_dirs_documents(cfg, home)
        if docs:
            out.append(docs / "Coldplate" / "settings" / "engine.toml")
        try:
            note = tomllib.loads((cfg / "coldplate" / "folder.toml").read_text())
            if isinstance(note.get("path"), str):
                out.append(Path(note["path"]) / "settings" / "engine.toml")
        except (OSError, tomllib.TOMLDecodeError):
            pass
    out.append(home / "Documents" / "Coldplate" / "settings" / "engine.toml")
    out.append(config / "coldplate" / "engine.toml")
    return out


def age_text(stamp):
    try:
        taken = dt.datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return "of unknown age"
    seconds = int((dt.datetime.now(dt.timezone.utc) - taken).total_seconds())
    if seconds < 3600:
        return f"{seconds // 60} min old"
    if seconds < 2 * 86400:
        return f"{seconds / 3600:.1f} h old"
    return f"{seconds / 86400:.1f} days old"


class Bench:
    def __init__(self, args):
        self.args = args
        self.root = Path(args.out) if args.out else Path(__file__).resolve().parent.parent / "local" / "bench"
        self.root.mkdir(parents=True, exist_ok=True)
        self.dir = None
        self.logfile = None
        self.dev = None
        self.node = None
        self.meta = None
        self.band = None
        self.restore_run = None
        self.pending_journal = None
        self.last_restore = None
        self.restoring = False
        self.interrupted = False
        self.dirty = False
        self.touch_s, self.touch_mask, self.touch_n, self.touched_tests = set(SETTINGS_CRC), 0, False, []

    def log(self, text):
        line = f"{dt.datetime.now().strftime('%H:%M:%S.%f')[:-3]} {text}"
        try:
            print(line, flush=True)
        except (OSError, ValueError):
            pass
        if self.logfile:
            try:
                self.logfile.write(line + "\n")
                self.logfile.flush()
            except OSError:
                if not self.restoring:
                    raise

    def new_dir(self, kind):
        stamp = utc_stamp()
        for n in range(1, 100):
            self.dir = self.root / (f"{stamp}-{kind}" if n == 1 else f"{stamp}.{n}-{kind}")
            try:
                self.dir.mkdir(parents=True)
                break
            except FileExistsError:
                continue
        self.logfile = open(self.dir / "log.txt", "a")
        self.log(f"results in {self.dir}")

    def lock(self):
        self.lockfile = open(self.root / ".bench.lock", "w")
        try:
            fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Refused("another octo_bench.py runs; wait for it")

    def open(self, node=None):
        node = node or self.args.device or find_node()
        writing = self.args.cmd in ("run", "restore")
        dev = Octo(node, self.log, writing=writing)
        try:
            bus, vendor, product = dev.rawinfo()
            if (bus, vendor, product) != (3, VENDOR, PRODUCT):
                raise Refused(f"{node} is {vendor:04x}:{product:04x}, not an OCTO")
            held = holders(node)
            if writing and held:
                raise Refused(f"{node} is in use by " + ", ".join(f"{h['name']} ({h['pid']})" for h in held))
            st = dev.status(fresh=True)
            ident = identity(st)
            if ident["firmware"] != FIRMWARE:
                raise Refused(f"firmware {ident['firmware']}; this harness knows only {FIRMWARE}")
            want = (self.meta or {}).get("serial")
            if want and ident["serial"] != want:
                raise Refused(f"{node} reports another serial number than the baseline's; this baseline belongs "
                              f"to another device")
        except BaseException:
            dev.close()
            raise
        if self.dev is not None:
            self.dirty |= self.dev.wrote
            try:
                self.dev.close()
            except OSError:
                pass
        self.dev, self.node = dev, node
        self.log(f"device {node}: {vendor:04x}:{product:04x}, firmware {ident['firmware']}")
        if held:
            self.log("also holding the node: " + ", ".join(f"{h['name']} ({h['pid']})" for h in held))
        return st

    def reopen(self):
        try:
            if self.dev.rawinfo()[1:] == (VENDOR, PRODUCT):
                return
        except OSError:
            pass
        self.log("  the node is gone or no longer the OCTO; looking for the OCTO again by its HID_ID")
        for _ in range(20):
            time.sleep(1)
            try:
                st = self.open(find_node())
                self.log(f"  found it again at {self.node}; it reports {u32(st, S_STARTS)} starts")
                return
            except (OSError, Refused, Abort):
                continue
        self.log("  the OCTO did not come back within 20 s")

    def engine_files(self):
        if self.args.engine_toml:
            return [Path(self.args.engine_toml)], coldplated_pids()
        envs = [dict(os.environ)]
        if os.environ.get("SUDO_USER"):
            import pwd
            envs.append({"HOME": pwd.getpwnam(os.environ["SUDO_USER"]).pw_dir})
        services = coldplated_pids()
        for pid in services:
            env = process_env(pid)
            if env:
                envs.append(env)
        paths = []
        for env in envs:
            for path in engine_candidates(env):
                if path not in paths:
                    paths.append(path)
        return [p for p in paths if p.is_file()], services

    def check_service(self, what="run"):
        files, services = self.engine_files()
        bad = []
        for path in files:
            try:
                data = tomllib.loads(path.read_text())
            except (OSError, tomllib.TOMLDecodeError) as e:
                bad.append(f"{path} cannot be read ({e})")
                continue
            service = data.get("service")
            restart = service.get("restart", "ask") if isinstance(service, dict) else "ask"
            if restart != "nothing":
                bad.append(f'{path} has restart = "{restart}" in [service]')
            else:
                self.log(f'{path}: restart = "nothing"')
        if not files:
            try:
                node = self.args.device or find_node()
            except Refused:
                node = None
            held = holders(node) if node else []
            if services or held:
                who = [f"coldplated ({pid})" for pid in services] + [f"{h['name']} ({h['pid']})" for h in held]
                bad.append(f"no Coldplate engine.toml found, but {', '.join(sorted(set(who)))} runs or holds the "
                           f"node; name the file with --engine-toml")
            else:
                self.log("no Coldplate engine.toml found, and no coldplated runs or holds the node")
        if not bad:
            return
        text = ("; ".join(bad) + '. The service could write a stored profile, pump settings included, when 0x0F '
                'changes. Its restart setting must be "nothing"')
        if what == "restore" and self.args.any_restart:
            self.log(f"warning: {text}; going on, as --any-restart asks")
            return
        if what == "restore":
            text += ", or pass --any-restart to restore anyway"
        raise Refused(text)

    # -- baseline --

    def record_band(self, s, seconds):
        self.log(f"recording {seconds:.0f} s of status reports for the pump's band")
        samples, raw = [], []
        end = time.monotonic() + seconds
        while time.monotonic() < end or len(samples) < 3:
            st = self.dev.status()
            if raw and (st[3:7] != raw[0][3:7] or u16(st, S_FIRMWARE) != FIRMWARE
                        or u32(st, S_STARTS) != samples[0]["starts"] or u32(st, S_UPTIME) < samples[-1]["uptime"]):
                raise Refused("the device changed or restarted during preflight")
            if u16(st, S_SAVED) != u16(s, SET_CRC):
                raise Refused("the status checksum changed during preflight")
            samples.append(words(st))
            raw.append(st)
        band = make_band(s, samples)
        self.log(f"pump power band {band['power']}, rpm band {band['rpm']} (floor {band['rpm_floor']} off the "
                 f"sensor 1 range {band['sensor1']}), curve model {band['model_ok']}, {band['starts']} starts")
        return band, samples, raw

    def take_baseline(self, seconds):
        st0 = self.open()
        s1, n1 = self.dev.settings(), self.dev.names()
        s2, n2 = self.dev.settings(), self.dev.names()
        if s1 != s2 or n1 != n2:
            raise Refused("two reads of settings or names differ; something is writing the device")
        if not crc_ok(s1) or not crc_ok(n1):
            raise Refused("baseline checksum does not match")
        if s1[1:3] != b"\x00\x02" or len(s1) != SETTINGS_LEN or len(n1) != NAMES_LEN:
            raise Refused("unexpected settings structure or length")
        saved = u16(st0, S_SAVED)
        if saved != u16(s1, SET_CRC):
            raise Refused(f"status 0x0F = {saved:#06x}, settings CRC = {u16(s1, SET_CRC):#06x}: "
                          "the settings may have unsaved changes")
        problems, notes = preflight_layout(s1)
        for n in notes:
            self.log("  " + n)
        if problems:
            raise Refused("; ".join(problems))
        band, samples, raw = self.record_band(s1, seconds)
        soft = [i16(raw[-1], S_SOFT + 2 * n) for n in range(16)]
        if any(v != 0x7FFF for v in soft):
            self.log(f"  note: software sensors in use: {soft}")
        for n in range(10):
            if samples[-1]["ctrl"][n][:3] != [0, 0, 1000]:
                self.log(f"  note: controller {n + 1} echo {samples[-1]['ctrl'][n][:3]} is not neutral")
        ident = identity(st0)
        meta = {"taken": utc_stamp(), "node": self.node, "serial": ident["serial"], "firmware": ident["firmware"],
                "uptime": ident["uptime"], "starts": ident["starts"],
                "settings_sha256": sha(s1), "names_sha256": sha(n1),
                "settings_crc": f"{u16(s1, SET_CRC):04x}", "names_crc": f"{u16(n1, NAMES_CRC):04x}",
                "band": band, "notes": notes, "holders": holders(self.node)}
        refused = None
        try:
            self.compare_previous(s1, n1, meta)
        except Refused as e:
            refused = e
            meta["refused"] = str(e)
        folder = self.dir / ("baseline-refused" if refused else "baseline.partial")
        folder.mkdir()
        (folder / "feature-03.bin").write_bytes(s1)
        (folder / "feature-08.bin").write_bytes(n1)
        (folder / "input-01.bin").write_bytes(raw[-1])
        with open(folder / "status.jsonl", "w") as f:
            for w in samples:
                f.write(json.dumps(w) + "\n")
        (folder / "baseline.json").write_text(json.dumps(meta, indent=1))
        if refused:
            self.log(f"kept for reading only in {folder}: restore, verify and run never take it")
            raise refused
        final = self.dir / "baseline"
        folder.rename(final)
        self.log(f"baseline: settings {meta['settings_crc']}, names {meta['names_crc']}")
        return final

    def compare_previous(self, s_new, n_new, meta):
        prev = []
        for p in sorted(self.root.glob("*/baseline/baseline.json")):
            if self.dir is not None and p.parent.parent == self.dir:
                continue
            try:
                m = json.loads(p.read_text())
            except (OSError, ValueError):
                continue
            if m.get("serial") and m["serial"] != meta.get("serial"):
                continue
            prev.append(p.parent)
        if not prev:
            return
        p = prev[-1]
        s_old, n_old = (p / "feature-03.bin").read_bytes(), (p / "feature-08.bin").read_bytes()
        if s_old == s_new and n_old == n_new:
            self.log(f"same as the previous baseline {p.parent.name}")
            return
        self.log(f"differs from the previous baseline {p.parent.name}:")
        for line in diff_text(s_old, s_new, settings_field) + diff_text(n_old, n_new, names_field):
            self.log(line)
        if any(s_old[i] != s_new[i] for i in PUMP_BYTES):
            self.log("  note: the pump's settings differ from the previous baseline")
        size = min(len(s_old), len(s_new))
        touched = any(i in SETTINGS_UNIVERSE - SETTINGS_CRC for i in range(size) if s_old[i] != s_new[i])
        size = min(len(n_old), len(n_new))
        touched |= any(i in NAMES_UNIVERSE - {NAMES_CRC, NAMES_CRC + 1} for i in range(size) if n_old[i] != n_new[i])
        if touched and not self.args.new_baseline_ok:
            raise Refused("bytes the tests write differ from the previous baseline: a test may have been left on the "
                          "device. Run restore with --baseline of the previous one, or pass --new-baseline-ok")

    def default_baseline(self, purpose):
        if purpose != "restore":
            found = sorted(self.root.glob("*/baseline/baseline.json"))
            if not found:
                raise Refused(f"no baseline under {self.root}; run baseline first")
            return found[-1].parent
        runs = sorted(p for p in self.root.glob("*-run") if p.is_dir())
        if not runs:
            raise Refused(f"no run under {self.root}; name the baseline with --baseline")
        run = runs[-1]
        touched = run / "touched.json"
        if not touched.exists():
            raise Refused(f"the newest run {run.name} wrote nothing; name the baseline with --baseline")
        summary = run / "summary.json"
        if summary.exists() and json.loads(summary.read_text()).get("final_restore") == "OK":
            raise Refused(f"the newest run {run.name} ended with a good restore; name the baseline with --baseline "
                          f"if the device must go back to it")
        self.restore_run = run
        return Path(json.loads(touched.read_text())["baseline"])

    def load_baseline(self, purpose="newest"):
        if self.args.baseline:
            folder = Path(self.args.baseline)
            if (folder / "baseline").is_dir():
                folder = folder / "baseline"
        else:
            folder = self.default_baseline(purpose)
        missing = [f for f in ("baseline.json", "feature-03.bin", "feature-08.bin", "input-01.bin")
                   if not (folder / f).is_file()]
        if missing:
            raise Refused(f"no baseline in {folder}: {', '.join(missing)} missing")
        self.base_dir = folder
        self.base_s = (folder / "feature-03.bin").read_bytes()
        self.base_n = (folder / "feature-08.bin").read_bytes()
        self.base_status = (folder / "input-01.bin").read_bytes()
        self.meta = json.loads((folder / "baseline.json").read_text())
        if self.meta.get("refused"):
            raise Refused(f"the baseline in {folder} was refused when it was taken: {self.meta['refused']}")
        if len(self.base_s) != SETTINGS_LEN or self.base_s[0] != 0x03 or self.base_s[1:3] != b"\x00\x02":
            raise Refused(f"{folder}/feature-03.bin is not a {SETTINGS_LEN}-byte settings report of structure 2")
        if len(self.base_n) != NAMES_LEN or self.base_n[0] != 0x08:
            raise Refused(f"{folder}/feature-08.bin is not a {NAMES_LEN}-byte names report")
        if len(self.base_status) < STATUS_LEN or self.base_status[0] != 0x01:
            raise Refused(f"{folder}/input-01.bin is not a status report")
        if sha(self.base_s) != self.meta["settings_sha256"] or sha(self.base_n) != self.meta["names_sha256"]:
            raise Refused(f"baseline files in {folder} do not match their recorded sha256")
        if not crc_ok(self.base_s) or not crc_ok(self.base_n):
            raise Refused("baseline checksums do not match")
        ident = identity(self.base_status)
        if (not self.meta.get("serial") or self.meta["serial"] != ident["serial"]
                or self.meta.get("firmware") != FIRMWARE or ident["firmware"] != FIRMWARE):
            raise Refused("baseline identity or firmware differs from its status report")
        if self.args.cmd == "run":
            problems, _ = preflight_layout(self.base_s)
            if problems:
                raise Refused("; ".join(problems))
        self.band = self.meta["band"]
        self.log(f"baseline {folder}, taken {self.meta.get('taken')}, {age_text(self.meta.get('taken'))}")

    def load_touched(self, path):
        t = json.loads(path.read_text())
        if Path(t["baseline"]).resolve() != self.base_dir.resolve():
            raise Refused("this run used a different baseline")
        if t.get("restored"):
            raise Refused("this run already restored its last test")
        offsets, mask = set(t["settings"]), int(t["alarm_mask"])
        tests = expand(t["tests"])
        if not tests or offsets - SETTINGS_UNIVERSE or mask & ~ALARM_BITS_ALLOWED:
            raise Refused(f"{path} names bytes or alarm bits no test writes")
        if "restored" not in t:
            pending = []
            for test in tests:
                report = path.parent / test / "report.json"
                if not report.exists() or not json.loads(report.read_text()).get("restore", {}).get("ok"):
                    pending.append(test)
            if not pending:
                raise Refused("the reports show that every test was restored")
            tests = pending
        self.touch_tests(tests)
        self.touch_s &= offsets | SETTINGS_CRC
        self.touch_mask &= mask
        self.touch_n &= bool(t["names_slot7"])
        self.pending_journal = path
        self.log(f"bytes to put back: those of {', '.join(self.touched_tests) or 'no test'} (from {path})")

    def touch_tests(self, names):
        for name in names:
            self.touch_s |= test_fields(name) - ALARM_SWITCHES
            self.touch_mask |= test_alarm_mask(name)
            self.touch_n |= name in NAMES_TESTS
            if name not in self.touched_tests:
                self.touched_tests.append(name)

    def touch(self, settings=None):
        if settings is None:
            self.touch_n = True
        else:
            self.touch_s.update(i for i, (before, after) in enumerate(zip(self.base_s, settings))
                                if before != after and i not in ALARM_SWITCHES)
            self.touch_mask |= u16(self.base_s, ALARMS) ^ u16(settings, ALARMS)
        if self.test_name not in self.touched_tests:
            self.touched_tests.append(self.test_name)
        self.journal(restored=False)

    def journal(self, restored):
        path = self.pending_journal or self.dir / "touched.json"
        tests = self.touched_tests if self.pending_journal else [self.test_name]
        data = {"baseline": str(self.base_dir.resolve()), "tests": tests, "restored": restored,
                "settings": sorted(self.touch_s - SETTINGS_CRC), "alarm_mask": self.touch_mask,
                "names_slot7": self.touch_n}
        partial = path.with_suffix(".json.partial")
        partial.write_text(json.dumps(data, indent=1))
        partial.replace(path)

    def restore_universe(self):
        if self.args.tests:
            self.touch_tests(expand(self.args.tests))
            self.log(f"bytes to put back: those of {', '.join(self.touched_tests)} (--tests)")
            return
        if self.restore_run is not None:
            self.load_touched(self.restore_run / "touched.json")
            return
        want = str(self.base_dir.resolve())
        for path in sorted(self.root.glob("*-run/touched.json"), reverse=True):
            if json.loads(path.read_text()).get("baseline") == want:
                self.load_touched(path)
                return
        raise Refused("no run wrote against this baseline. Name the tests with --tests")

    # -- guarded writes --

    def fresh_check(self, expected_s, expected_n):
        s = self.dev.settings()
        if s != expected_s:
            lines = diff_text(expected_s, s, settings_field)
            raise Abort("settings changed behind the harness:\n" + "\n".join(lines))
        if expected_n is not None:
            n = self.dev.names()
            if n != expected_n:
                raise Abort("names changed behind the harness:\n" + "\n".join(diff_text(expected_n, n, names_field)))
        return s

    def write_settings(self, new, allowed, alarm_mask, rec):
        guard_settings(new, self.base_s, allowed, alarm_mask, current=self.exp_s)
        current = self.fresh_check(self.exp_s, None)
        guard_current(current, self.base_s, self.touch_s, settings_field, "settings", self.touch_mask)
        self.touch(new)
        self.dev.drain()
        try:
            rec["write_ms"] = self.dev.set_feature(new)
            rec["at"] = time.time()
            rec["write"] = "ok"
        except DeviceError as e:
            rec["write"] = f"refused: {e}"
            if e.errno == errno.ETIMEDOUT:
                rec["write"] += " (not sent again)"
            raise Abort(f"settings write refused: {e}")
        self.prev_s, self.exp_s = self.exp_s, new

    def read_back_settings(self, rec, fields, mask):
        rb = self.dev.settings()
        if not crc_ok(rb):
            raise Abort("settings read-back has a bad checksum")
        rec["read_back_equal"] = rb == self.exp_s
        if rb == self.exp_s:
            rec["read_back"] = "as written"
            return rb
        rec["read_back_diff"] = diff_text(self.exp_s, rb, settings_field)
        outside, stray = foreign_bytes(rb, self.exp_s, (fields & self.touch_s) | SETTINGS_CRC,
                                       mask & self.touch_mask)
        if outside or stray:
            raise Abort("settings read-back differs outside the test's fields:\n" + "\n".join(rec["read_back_diff"]))
        rec["read_back"] = ("refused: the device kept the settings it had before the write"
                            if rb == getattr(self, "prev_s", None) else "changed by the device")
        self.log(f"    read back: {rec['read_back']}:\n" + "\n".join(rec["read_back_diff"]))
        self.exp_s = rb
        return rb

    def write_names(self, new, rec, fault=None):
        guard_names(new, self.base_n, current=self.exp_n)
        self.fresh_check(self.exp_s, self.exp_n)
        sent = new
        if fault == "bad-crc":
            sent = new[:-2] + bytes([new[-2] ^ 0xFF, new[-1] ^ 0xFF])
        elif fault == "short":
            sent = new[:-1]
        elif fault is not None:
            raise Refused(f"unknown names fault {fault}")
        rec["sent"] = {"length": len(sent), "crc": sent[-2:].hex() if len(sent) == NAMES_LEN else None}
        self.touch()
        self.dev.drain()
        try:
            rec["write_ms"] = self.dev.set_feature(sent, retry=fault is None)
            rec["at"] = time.time()
            rec["write"] = "ok"
        except DeviceError as e:
            rec["write"] = f"refused: {e}"
            if fault is None:
                raise Abort(f"names write refused: {e}")
        rb = self.dev.names()
        if fault is None and not crc_ok(rb):
            raise Abort("names read-back has a bad checksum")
        r = slot_range(TEST_FAN)
        rec["slot7"] = rb[r.start:r.stop].hex()
        if fault is None and rb == new:
            kind = "as sent"
        elif fault == "bad-crc" and rb == sent:
            kind = "stored as sent, the bad checksum included"
        elif fault is not None and rb == new:
            kind = "content taken, checksum correct"
        elif fault == "short" and rb[:len(sent)] == sent:
            kind = f"the 1012 bytes stored, last byte {rb[-1]:02x}"
        elif rb == self.exp_n:
            kind = "refused: the device kept the names it had before the write"
        else:
            kind = "changed by the device"
        rec["read_back"] = kind
        if rb != new:
            rec["read_back_diff_to_sent"] = diff_text(new, rb, names_field)
        outside, _ = foreign_bytes(rb, self.base_n, NAMES_UNIVERSE)
        if outside:
            raise Abort("names read-back differs from the baseline outside slot 7:\n" +
                        "\n".join(diff_text(self.base_n, rb, names_field)))
        if kind != "as sent":
            self.log(f"    read back: {kind}")
        self.exp_n = rb

    def save(self, rec, kind="output"):
        report = SAVE_BAD_CRC if kind == "bad-crc" else SAVE
        guard_save(report)
        current = self.fresh_check(self.exp_s, self.exp_n)
        guard_current(current, self.base_s, self.touch_s, settings_field, "settings", self.touch_mask)
        rec["save"] = {"kind": kind, "bytes": report.hex()}
        self.dev.drain()
        try:
            if kind == "feature":
                rec["save"]["ms"] = self.dev.set_feature(report, retry=False)
            else:
                rec["save"]["ms"] = self.dev.write_output(report)
            rec["save"]["result"] = "ok"
        except DeviceError as e:
            rec["save"]["result"] = f"refused: {e}"
        rec["save"]["at"] = time.time()
        rec["save"]["ram_crc"] = f"{u16(self.exp_s, SET_CRC):04x}"

    # -- watch --

    def anchor(self, st):
        self.anchor_at = (time.time(), u32(st, S_UPTIME))

    def watch(self, seconds, rec, label, until=None, limit=None):
        log = rec.setdefault("reports", [])
        start = rec.get("save", {}).get("at") or rec.get("at") or rec.get("started", time.time())
        at0, u0 = self.anchor_at
        end = time.monotonic() + seconds
        give_up = time.monotonic() + (limit or seconds)
        met = until is None
        while time.monotonic() < end or not met:
            if not met and time.monotonic() > give_up:
                raise Abort(f"{label}: not reached within {limit:.0f} s")
            st = self.dev.status(timeout=5.0)
            w = words(st)
            w["t"] = round(at0 + (w["uptime"] - u0) / 10 - start, 2)
            w["t_read"] = round(time.time() - start, 2)
            log.append(w)
            self.statusfile.write(json.dumps({"step": label, **w}) + "\n")
            self.watcher.check(w)
            if not met and until(w):
                met = True
                rec["reached_at"] = w["t"]

    # -- restore --

    def restore(self, why):
        self.restoring = True
        result = {"why": why, "started": utc_stamp(), "attempts": [], "tests": list(self.touched_tests),
                  "names_in_flash": "not confirmed: status 0x0F covers the settings only; the names in flash show "
                                    "only after the next device start (run verify then)"}
        try:
            for wait in (0, 0.2, 1, 5):
                time.sleep(wait)
                try:
                    outcome = self._restore_once(result)
                    result["ok"] = outcome == "ok"
                    break
                except (DeviceError, Abort, Transient, OSError) as e:
                    result["attempts"].append(str(e))
                    self.log(f"  restore step failed: {e}")
                    self.reopen()
            else:
                result["ok"] = False
                self.log("RESTORE FAILED after retries. The device may still hold test values. "
                         "Flash contents are unconfirmed. Tell the owner")
        except Refused as e:
            result["ok"] = False
            result["refused"] = str(e)
            self.log(f"RESTORE REFUSED: {e}")
        finally:
            self.restoring = False
        if not result.get("ok"):
            try:
                s, n = self.dev.settings(), self.dev.names()
                result["left"] = ((diff_text(self.base_s, s, settings_field) if s != self.base_s else []) +
                                  (diff_text(self.base_n, n, names_field) if n != self.base_n else []))
                self.log("left in RAM, against the baseline:\n" + "\n".join(result["left"]))
            except (DeviceError, Abort, OSError) as e2:
                self.log(f"cannot read the device: {e2}")
        self.last_restore = result
        if self.dir:
            n = len(list(self.dir.glob("restore-*.json"))) + 1
            (self.dir / f"restore-{n}.json").write_text(json.dumps(result, indent=1))
        if self.interrupted and result.get("ok"):
            self.log("restored after the interrupt")
        return result

    def _restore_once(self, result):
        dev = self.dev
        names_universe = NAMES_UNIVERSE if self.touch_n else set()
        s, n = dev.settings(), dev.names()
        if self.args.cmd == "run" and not (self.dirty or dev.wrote):
            if s != self.base_s or n != self.base_n:
                raise Refused("reports changed without a bench write. Nothing will be overwritten or saved")
            result["nothing_written"] = True
            return "ok"
        bad_names_test = self.test_name == "b4" if self.args.cmd == "run" else "b4" in self.touched_tests
        if not crc_ok(s) or (not crc_ok(n) and not (self.touch_n and bad_names_test)):
            raise Transient("bad checksum on a report read for restore")
        new_s = restore_report(s, self.base_s, self.touch_s, self.touch_mask)
        new_n = restore_report(n, self.base_n, names_universe)
        if not crc_ok(n) and new_n != self.base_n:
            raise Refused("bad names checksum and bytes outside slot 7 differ from the baseline")
        guard_restore(new_s, s, self.base_s, self.touch_s, self.touch_mask, SETTINGS_LEN, 0x03)
        guard_restore(new_n, n, self.base_n, names_universe, None, NAMES_LEN, 0x08)
        if new_s != s and any(s[i] != self.base_s[i] for i in PUMP_BYTES | {PROFILE}):
            raise Refused("the pump settings or profile changed. No settings report sent")
        if new_s != s:
            problems, _ = preflight_layout(new_s)
            if problems:
                raise Refused("; ".join(problems))
        foreign = diff_text(self.base_s, new_s, settings_field) if new_s != self.base_s else []
        foreign += diff_text(self.base_n, new_n, names_field) if new_n != self.base_n else []
        for what, current, new, namer, read in (("settings", s, new_s, settings_field, dev.settings),
                                                ("names", n, new_n, names_field, dev.names)):
            if current == new:
                continue
            result[f"{what}_put_back"] = diff_text(current, new, namer)
            self.log(f"  putting back {what}:\n" + "\n".join(result[f"{what}_put_back"]))
            if read() != current:
                raise Transient(f"the device's {what} changed while the restore read them")
            dev.set_feature(new)
            rb = read()
            if rb != new:
                raise Transient(f"{what} read-back after the restore differs:\n" + "\n".join(diff_text(new, rb, namer)))
        if dev.settings() != new_s or dev.names() != new_n:
            raise Transient("the device changed during the restore")
        self.exp_s, self.exp_n = new_s, new_n
        if foreign:
            result["foreign"] = foreign
            result["unsaved"] = True
            self.log("RESTORE NOT SAVED: the test bytes are back in RAM, but bytes the tests do not write differ from "
                     "the baseline. Something else changed them; they stay as they are and nothing is saved. Saving "
                     "them is the owner's call. Flash contents are unconfirmed:\n" + "\n".join(foreign))
            return "foreign"
        want = u16(self.base_s, SET_CRC)
        guard_save(SAVE)
        pre = dev.status(fresh=True)
        pre_uptime, pre_saved = u32(pre, S_UPTIME), u16(pre, S_SAVED)
        result["saved_before_save"] = f"{pre_saved:04x}"
        if (self.args.cmd == "restore" and not (self.dirty or dev.wrote) and pre_saved == want
                and not (self.pending_journal and self.touch_n)):
            result["nothing_written"] = True
            if self.pending_journal:
                self.journal(restored=True)
            self.log("reports and status already match the baseline. Nothing written")
            return "ok"
        if dev.settings() != new_s or dev.names() != new_n:
            raise Transient("the device changed before the restore save")
        dev.drain()
        dev.write_output(SAVE)
        saved_at = time.time()
        while True:
            st = dev.status(timeout=5.0)
            if u32(st, S_UPTIME) > pre_uptime and u16(st, S_SAVED) == want:
                result["saved_after_s"] = round(time.time() - saved_at, 2)
                break
            if time.time() - saved_at > 5:
                raise Transient(f"status 0x0F = {u16(st, S_SAVED):#06x} 5 s after the save, want {want:#06x}")
        result["save_shown_by_0x0F"] = pre_saved != want
        if pre_saved == want:
            self.log(f"  note: 0x0F showed the baseline checksum {want:#06x} before the save too; it cannot show "
                     f"that this save was taken")
        time.sleep(1)
        s, n = dev.settings(), dev.names()
        result["settings_sha256"], result["names_sha256"] = sha(s), sha(n)
        if sha(s) != self.meta["settings_sha256"] or sha(n) != self.meta["names_sha256"]:
            raise Transient("after the save the device differs from the baseline:\n" +
                            "\n".join(diff_text(self.base_s, s, settings_field) + diff_text(self.base_n, n, names_field)))
        band = self.band
        settled = False
        for _ in range(10):
            w = words(dev.status(timeout=5.0))
            settled = (w["alarms_now"] == band["alarms_now"] and w["alarms_seen"] == band["alarms_seen"]
                       and w["ctrl"][TEST_FAN][:3] == band["echo"][TEST_FAN]
                       and abs(w["power"][TEST_FAN] - band["out8_power"]) <= 10)
            if settled:
                break
        result["status_settled"] = settled
        if not settled:
            self.log(f"  note: status not yet back: alarms {w['alarms_now']:#06x}/{w['alarms_seen']:#06x}, "
                     f"output 8 power {w['power'][TEST_FAN]}")
        if self.args.cmd == "run" or self.pending_journal:
            self.journal(restored=True)
            self.touch_s, self.touch_mask, self.touch_n = set(SETTINGS_CRC), 0, False
        self.dirty = dev.wrote = False
        self.log(f"restored: settings and names in RAM equal the baseline byte for byte; 0x0F shows the baseline's "
                 f"settings checksum {want:#06x} after {result['saved_after_s']} s; names in flash are not confirmed "
                 f"over USB")
        return "ok" if settled else "unsettled"


def edits_settings(base, edits):
    out = bytearray(base)
    for offset, value in edits.items():
        out[offset:offset + len(value)] = value
    return sealed(out)


def edits_names(base, slot, text):
    out = bytearray(base)
    r = slot_range(slot)
    out[r.start:r.stop] = text.ljust(SLOT_LEN, b"\x00")[:SLOT_LEN]
    return sealed(out)


def preset(value):
    return {ch_mode(TEST_FAN): bytes([0]), ch_field(TEST_FAN, 0): be16(value)}


def target_mode(t, p=1400, minimum=None, maximum=None):
    e = {ch_mode(TEST_FAN): bytes([1]), ch_field(TEST_FAN, 0): be16(0), ch_field(TEST_FAN, 2): be16(0),
         ch_field(TEST_FAN, 4): be16(t - 200), ch_field(TEST_FAN, 6): be16(p), ch_field(TEST_FAN, 8): be16(0),
         ch_field(TEST_FAN, 10): be16(0), ch_field(TEST_FAN, 14): be16(0)}
    if minimum is not None:
        e[FAN_SETUP + 9 * TEST_FAN + 1] = be16(minimum)
        e[FAN_SETUP + 9 * TEST_FAN + 3] = be16(maximum)
    return e


def curve_mode(t, swap=False, share=False, mode=2):
    temps = [t - 1000 + 100 * i for i in range(16)]
    powers = [0 if i <= 4 else (i - 4) * 900 for i in range(16)]
    if swap:
        temps[7], temps[8] = temps[8], temps[7]
    if share:
        temps[8] = temps[7]
    e = {ch_mode(TEST_FAN): bytes([mode]), ch_field(TEST_FAN, 0): be16(0), ch_field(TEST_FAN, 2): be16(0),
         ch_field(TEST_FAN, 18): be16(t + 400)}
    for i in range(16):
        e[ch_field(TEST_FAN, 0x14 + 2 * i)] = be16(temps[i])
        e[ch_field(TEST_FAN, 0x34 + 2 * i)] = be16(powers[i])
    return e


def alarms(base, bits, extra=None):
    e = {ALARMS: be16(u16(base, ALARMS) | bits)}
    e.update(extra or {})
    return e


def step(kind, label, watch, **kw):
    return {"kind": kind, "label": label, "watch": watch, **kw}


def test_steps(name, base_s, t):
    p0 = preset(0)
    if name == "b1":
        return [step("settings", "output 8 preset 1 %, unsaved", 5, edits=preset(100)),
                step("settings", "output 8 preset 2 %, unsaved", 5, edits=preset(200)),
                step("settings", "output 8 preset 3 %, unsaved", 5, edits=preset(300)),
                step("names", "slot 7 'Fan 8 T', unsaved", 5, text=b"Fan 8 T"),
                step("save", "the known save, output report", 5, save="output")]
    if name == "b2":
        return [step("settings", "output 8 preset 1 %, unsaved", 3, edits=preset(100)),
                step("save", "the known save bytes as feature report 2", 5, save="feature")]
    if name == "b5":
        return [step("settings", "output 8 preset 1 %, unsaved", 3, edits=preset(100)),
                step("save", "save with checksum 00 00", 5, save="bad-crc")]
    if name == "b4":
        return [step("names", "slot 7 'Fan 8 B', checksum inverted", 3, text=b"Fan 8 B", fault="bad-crc"),
                step("names", "slot 7 'Fan 8 S', 1012 bytes", 3, text=b"Fan 8 S", fault="short")]
    if name == "b6":
        return [step("timing", "read 100, 50, 10 ms after a write", 3)]
    if name == "b12":
        return [step("settings", "strips on, brightness 0x7F", 10,
                     edits={0x304: b"\x7f", 0x305: b"\x00\x00"}, fields=STRIPS)]
    if name == "b13":
        return [step("settings", "target T-2 K on sensor 1, P 1400, I 0, D 0, hysteresis 0", 15, edits=target_mode(t)),
                step("settings", "curve on sensor 1 straight from target, below startup T+4 K", 15,
                     edits=curve_mode(t)),
                step("settings", "preset 0", 3, edits=p0),
                step("settings", "follow output 3", 10, edits={**curve_mode(t), ch_mode(TEST_FAN): bytes([5])}),
                step("settings", "curve straight from follow", 15, edits=curve_mode(t)),
                step("settings", "preset 0", 3, edits=p0),
                step("settings", "curve with points 8 and 9 swapped", 10, edits=curve_mode(t, swap=True)),
                step("settings", "curve with points 8 and 9 at one temperature", 10, edits=curve_mode(t, share=True))]
    if name == "b14":
        return [step("settings", "target mode, P 0x8000", 10, edits=target_mode(t, p=0x8000)),
                step("settings", "target mode, P 0xFFFF", 10, edits=target_mode(t, p=0xFFFF)),
                step("settings", "target mode, minimum 60 % above maximum 40 %", 10,
                     edits=target_mode(t, minimum=6000, maximum=4000))]
    if name == "b17":
        on8 = preset(1000)
        return [step("settings", "sensor 3 alarm on", 10, edits=alarms(base_s, BIT_SENSOR3), alarm=BIT_SENSOR3),
                step("settings", "sensor 3 alarm off", 5, edits={}),
                step("settings", "sensor 4 alarm on", 10, edits=alarms(base_s, BIT_SENSOR4), alarm=BIT_SENSOR4),
                step("settings", "sensor 4 alarm off", 5, edits={}),
                step("settings", "output 8 preset 10 %", 8, edits=on8),
                step("settings", "output 8 speed alarm on", 10, edits=alarms(base_s, BIT_FAN8, on8), alarm=BIT_FAN8),
                step("settings", "output 8 speed alarm off", 5, edits=on8)]
    if name == "b17-flow":
        return [step("settings", "flow alarm on, lower limit 1.0 l/h", 10,
                     edits=alarms(base_s, BIT_FLOW, {FLOW_LIMIT: be16(10)}), alarm=BIT_FLOW),
                step("settings", "flow alarm off", 5, edits={})]
    if name == "b18":
        return [step("settings", "sensor 1 alarm, limit -1.00 C", 10,
                     edits=alarms(base_s, BIT_SENSOR1, {LIMITS: be16(-100)}), alarm=BIT_SENSOR1),
                step("settings", "sensor 1 alarm off; wait until 0x137 bit 8 clears", 5, edits={},
                     wait_clear=BIT_SENSOR1),
                step("settings", "sensor 1 alarm, limit = the reading", 10,
                     edits=alarms(base_s, BIT_SENSOR1, {LIMITS: be16(t)}), alarm=BIT_SENSOR1, live_limit=True),
                step("settings", "sensor 1 alarm off", 5, edits={})]
    if name == "b19":
        return [step("settings", f"LED record 12 effect {code:02x}", 3, edits={LED12_EFFECT: bytes([code])},
                     fields={LED12_EFFECT}) for code in (0x06, 0x19, 0x20)]
    if name == "b20":
        return [step("names", "slot 7: 24 letters, no 00", 3, text=b"ABCDEFGHIJKLMNOPQRSTUVWX"),
                step("names", "slot 7: 'Fan 8 ' + C3 A4", 3, text=b"Fan 8 \xc3\xa4")]
    raise Refused(f"no test {name}")


def test_fields(name):
    fields = set()
    for st in test_steps(name, bytes(SETTINGS_LEN), 3000):
        edits = preset(100) if st["kind"] == "timing" else st.get("edits", {})
        for offset, value in edits.items():
            fields.update(range(offset, offset + len(value)))
    return fields


def test_alarm_mask(name):
    return {"b17": BIT_SENSOR3 | BIT_SENSOR4 | BIT_FAN8, "b17-flow": BIT_FLOW, "b18": BIT_SENSOR1}.get(name, 0)


def plan(bench, tests):
    bench.load_baseline()
    base_s, base_n = bench.base_s, bench.base_n
    t = i16(bench.base_status, S_TEMPS)
    print(f"baseline {bench.base_dir}; sensor 1 = {t / 100:.2f} C (tests read it again before they write)")
    for name in tests:
        print(f"\n== {name}: {QUESTIONS[name]}")
        fields, mask = test_fields(name), test_alarm_mask(name)
        for st in test_steps(name, base_s, t):
            print(f"  -- {st['label']} (watch {st['watch']} s)")
            if st["kind"] == "settings":
                new = edits_settings(base_s, st["edits"])
                guard_settings(new, base_s, fields, mask)
                print("\n".join(diff_text(base_s, new, settings_field)))
                print("    guard: passes" + (" (limit taken from the live reading)" if st.get("live_limit") else ""))
                if st.get("wait_clear"):
                    print(f"    then watch until 0x137 bit {st['wait_clear']:#06x} clears; stop after {CLEAR_LIMIT} s")
            elif st["kind"] == "names":
                new = edits_names(base_n, TEST_FAN, st["text"])
                guard_names(new, base_n)
                print("\n".join(diff_text(base_n, new, names_field)))
                if st.get("fault") == "bad-crc":
                    print(f"    sent with checksum {new[-2] ^ 0xFF:02x}{new[-1] ^ 0xFF:02x} instead of {new[-2:].hex()}")
                if st.get("fault") == "short":
                    print("    sent as 1012 bytes: the last checksum byte cut")
                print("    guard: passes")
            elif st["kind"] == "save":
                report = SAVE_BAD_CRC if st["save"] == "bad-crc" else SAVE
                guard_save(report)
                how = "HIDIOCSFEATURE(11)" if st["save"] == "feature" else "write() as an output report"
                print(f"    {report.hex(' ')} via {how}")
            elif st["kind"] == "timing":
                for d in TIMING_DELAYS:
                    print(f"    {TIMING_TRIES} times: an output 8 preset, then a settings read {d} ms later")
                print(f"    presets 1 % to {len(TIMING_DELAYS) * TIMING_TRIES} %, each new")
        print("  -- restore: the test bytes back to the baseline, the known save, read back")


def summarize(name, steps, base_s):
    lines = []
    crcs = {u16(base_s, SET_CRC): "baseline"}
    for i, st in enumerate(steps):
        if "ram_crc" in st:
            crcs.setdefault(int(st["ram_crc"], 16), f"step {i + 1}")
        for label, crc in st.get("crcs", {}).items():
            crcs.setdefault(int(crc, 16), label)
    for i, st in enumerate(steps):
        lines.append(f"step {i + 1}: {st['label']}")
        if "write" in st:
            lines.append(f"  write: {st['write']}" + (f" in {st['write_ms']} ms" if st.get("write_ms") else ""))
        if "read_back" in st:
            slot7 = f"; slot 7 = {bytes.fromhex(st['slot7'])!r}" if st.get("slot7") else ""
            lines.append(f"  read back: {st['read_back']}{slot7}")
            for d in st.get("read_back_diff", []):
                lines.append("  " + d)
        if "save" in st:
            sv = st["save"]
            lines.append(f"  save {sv['kind']} {sv['bytes']}: {sv['result']}; RAM checksum {sv['ram_crc']}")
        if "timing" in st:
            for t in st["timing"]:
                lines.append("  " + t)
        reps = st.get("reports", [])
        if not reps:
            continue
        for key, fmt in (("saved", lambda v: f"{v:#06x} ({crcs.get(v, '?')})"),
                         ("alarms_now", lambda v: f"{v:#06x}"), ("alarms_seen", lambda v: f"{v:#06x}")):
            seq, last = [], None
            for r in reps:
                if r[key] != last:
                    seq.append(f"{fmt(r[key])} at {r['t']} s")
                    last = r[key]
            lines.append(f"  {key}: " + ", then ".join(seq))
        o = [(r["t"], r["power"][TEST_FAN], r["ctrl"][TEST_FAN][3]) for r in reps]
        lines.append(f"  output 8 power/controller: first {o[0][1]}/{o[0][2]} at {o[0][0]} s, "
                     f"last {o[-1][1]}/{o[-1][2]} at {o[-1][0]} s, "
                     f"range {min(x[1] for x in o)}..{max(x[1] for x in o)} / {min(x[2] for x in o)}..{max(x[2] for x in o)}")
        if name == "b12":
            lines.append(f"  strip controllers 0x125/0x12D: {reps[0]['ctrl'][8]} / {reps[0]['ctrl'][9]} -> "
                         f"{reps[-1]['ctrl'][8]} / {reps[-1]['ctrl'][9]}")
        if name in ("b13", "b14", "b18"):
            lines.append(f"  sensor 1: {reps[0]['sensor1'] / 100:.2f} .. {reps[-1]['sensor1'] / 100:.2f} C")
    lines.append("answer:")
    lines += answer(name, steps, crcs)
    return lines


def first_time(reps, pred):
    for r in reps:
        if pred(r):
            return r["t"]
    return None


def answer(name, steps, crcs):
    out = []
    if name in ("b1", "b2", "b5"):
        for st in steps:
            reps = st.get("reports", [])
            if not reps:
                continue
            shown = sorted({crcs.get(r["saved"], f"{r['saved']:#06x}") for r in reps})
            out.append(f"  after '{st['label']}': 0x0F shows {', '.join(shown)}")
            if "save" in st:
                ram = int(st["save"]["ram_crc"], 16)
                t = first_time(reps, lambda r: r["saved"] == ram)
                out.append(f"  0x0F showed the RAM checksum {ram:#06x} after {t} s" if t is not None
                           else "  0x0F never showed the RAM checksum")
    elif name == "b4":
        for st in steps:
            out.append(f"  {st['label']}: request {st.get('write')}; read back: {st.get('read_back', 'not reached')}")
    elif name == "b20":
        for st in steps:
            out.append(f"  {st['label']}: read back {st.get('read_back')}")
    elif name in ("b13", "b14", "b19"):
        for st in steps:
            out.append(f"  {st['label']}: read back {st.get('read_back', 'not reached')}")
        if name == "b13":
            out.append("  see the status lines above for output 8's running state")
    elif name in ("b17", "b17-flow", "b18"):
        for st in steps:
            if st.get("wait_clear"):
                out.append(f"  {st['label']}: bit {st['wait_clear']:#06x} clear in 0x137 at {st.get('reached_at')} s")
            if not st.get("alarm"):
                continue
            reps = st.get("reports", [])
            bit = st["alarm"]
            t_now = first_time(reps, lambda r: r["alarms_now"] & bit)
            t_seen = first_time(reps, lambda r: r["alarms_seen"] & bit)
            when = lambda t: "never" if t is None else f"at {t} s"
            out.append(f"  {st['label']}: bit {bit:#06x} in 0x137 {when(t_now)}, in 0x13B {when(t_seen)}")
            after = [r for r in reps if r["t"] >= 0]
            if after:
                out.append(f"    at the first report after the write ({after[0]['t']} s) the bit was "
                           f"{'raised' if after[0]['alarms_now'] & bit else 'clear'} in 0x137")
            if "limit" in st:
                limit = st["limit"]
                for rel, test in (("below", lambda v: v < limit), ("equal to", lambda v: v == limit),
                                  ("above", lambda v: v > limit)):
                    hits = [r for r in reps if test(r["sensor1"])]
                    if hits:
                        raised = sum(1 for r in hits if r["alarms_now"] & bit)
                        out.append(f"    reading {rel} the limit {limit / 100:.2f} C: {len(hits)} reports, "
                                   f"{raised} with the bit raised")
                out.append("    A single reading at the limit cannot settle > or >= because the alarm is delayed.")
    elif name == "b6":
        out += ["  see the timing lines above"]
    else:
        out.append("  see the status lines above")
    return out


def run_test(bench, name):
    folder = bench.dir / name
    folder.mkdir()
    st0 = bench.dev.status(fresh=True)
    t = i16(st0, S_TEMPS)
    if t == 0x7FFF:
        raise Abort("sensor 1 reads no value")
    fields, mask = test_fields(name), test_alarm_mask(name)
    bench.test_name = name
    bench.watcher.new_test(mask)
    bench.watcher.check(words(st0))
    steps = test_steps(name, bench.base_s, t)
    done = []
    report = {"test": name, "question": QUESTIONS[name], "sensor1_at_start": t, "steps": done, "aborted": None}
    bench.log(f"== {name}: {QUESTIONS[name]}")
    bench.statusfile = open(folder / "status.jsonl", "w")
    try:
        for st in steps:
            rec = {"label": st["label"], "kind": st["kind"], "started": time.time()}
            done.append(rec)
            bench.log(f"  {st['label']}")
            if st["kind"] == "settings":
                edits = st["edits"]
                if st.get("live_limit"):
                    now_t = i16(bench.dev.status(fresh=True), S_TEMPS)
                    if now_t == 0x7FFF:
                        raise Abort("sensor 1 vanished before the alarm test")
                    edits = alarms(bench.base_s, BIT_SENSOR1, {LIMITS: be16(now_t)})
                    rec["limit"] = now_t
                new = edits_settings(bench.base_s, edits)
                rec["alarm"] = st.get("alarm", 0)
                rec["wait_clear"] = st.get("wait_clear", 0)
            prior = bench.dev.status(fresh=True)
            bench.watcher.check(words(prior))
            bench.anchor(prior)
            if st["kind"] == "settings":
                prior_w = words(prior)
                raised = prior_w["alarms_now"] & ~bench.band["alarms_now"]
                moves_out8 = any(new[i] != bench.exp_s[i] for i in OUT8)
                if rec["alarm"]:
                    if bench.watcher.alarm_ref is None or not raised:
                        bench.watcher.alarm_ref = prior_w
                    bench.watcher.out8_ref = None if moves_out8 else prior_w["power"][TEST_FAN]
                elif moves_out8:
                    bench.watcher.out8_ref = None
                bench.write_settings(new, st.get("fields", fields), mask, rec)
                rec["diff"] = diff_text(bench.base_s, new, settings_field)
                bench.read_back_settings(rec, st.get("fields", fields), mask)
                rec["ram_crc"] = f"{u16(bench.exp_s, SET_CRC):04x}"
            elif st["kind"] == "names":
                new = edits_names(bench.base_n, TEST_FAN, st["text"])
                bench.write_names(new, rec, fault=st.get("fault"))
            elif st["kind"] == "save":
                bench.save(rec, st["save"])
            elif st["kind"] == "timing":
                timing(bench, rec)
            bit = st.get("wait_clear")
            if bit:
                bench.watch(st["watch"], rec, st["label"], until=lambda w, bit=bit: not w["alarms_now"] & bit,
                            limit=CLEAR_LIMIT)
            else:
                bench.watch(st["watch"], rec, st["label"])
    except Exception as e:
        report["aborted"] = str(e) if isinstance(e, Abort) else f"{type(e).__name__}: {e}"
        bench.log(f"ABORT in {name}: {report['aborted']}")
    finally:
        bench.statusfile.close()
        r = bench.restore(f"after {name}")
        report["restore"] = r
        text = [f"{name}: {QUESTIONS[name]}", f"sensor 1 at start {t / 100:.2f} C"]
        try:
            text += summarize(name, done, bench.base_s)
        except Exception as e:
            text.append(f"(the summary failed: {type(e).__name__}: {e}; report.json holds every record)")
        if r.get("status_settled") is False:
            text.append("restore: reports match, but status did not settle")
        else:
            text.append(f"restore: {'OK' if r.get('ok') else 'FAILED ' + str(r.get('refused') or r.get('foreign') or r.get('attempts'))}")
        if report["aborted"]:
            text.append(f"ABORTED: {report['aborted']}")
        for path, body in ((folder / "report.json", lambda: json.dumps(report, indent=1, default=str)),
                           (folder / "report.txt", lambda: "\n".join(text) + "\n")):
            try:
                path.write_text(body())
            except Exception as e:
                bench.log(f"cannot write {path}: {type(e).__name__}: {e}")
        for line in text[2:]:
            bench.log("  | " + line)
    if report["aborted"] or not report["restore"].get("ok"):
        raise Abort(report["aborted"] or "restore failed")


def timing(bench, rec):
    lines = rec["timing"] = []
    crcs = rec["crcs"] = {}
    samples = rec["samples"] = []
    fields, mask = test_fields("b6"), 0
    held = holders(bench.node)
    rec["holders"] = held
    if held:
        raise Abort("another process holds the node during the timing test")
    value = 0

    def next_preset():
        nonlocal value
        value += 100
        new = edits_settings(bench.base_s, preset(value))
        crcs[f"preset {value // 100} %"] = f"{u16(new, SET_CRC):04x}"
        return new

    for _ in range(TIMING_TRIES):
        for delay in TIMING_DELAYS:
            bench.watcher.check(words(bench.dev.status(fresh=True)))
            new = next_preset()
            bench.write_settings(new, fields, mask, {})
            before = bench.prev_s
            time.sleep(delay / 1000)
            t0 = time.monotonic()
            sample = {"delay_ms": delay}
            try:
                rb = bench.dev.get(0x03, SETTINGS_LEN, spacing=0, retry=False)
                sample["state"] = "new" if rb == new else "old" if rb == before else "other"
            except DeviceError as e:
                sample["error"] = str(e)
                if e.errno not in REFUSED_READ:
                    samples.append(sample)
                    raise Abort(f"timing read failed: {e}") from e
            sample["ms"] = round((time.monotonic() - t0) * 1000, 1)
            sample["length"] = bench.dev.requests[-1].get("length")
            samples.append(sample)
            bench.log(f"    read {delay} ms after a write: {sample}")
            if sample.get("state") == "other":
                raise Abort("the timing read matched neither the old nor the new settings")
            bench.read_back_settings({}, fields, mask)
    for delay in TIMING_DELAYS:
        got = [x for x in samples if x["delay_ms"] == delay]
        ok = sorted(x["ms"] for x in got if "error" not in x)
        states = {k: sum(1 for x in got if x.get("state") == k) for k in ("new", "old", "other")}
        speed = f"ok in {ok[0]} ms min, {ok[len(ok) // 2]} ms median" if ok else "never ok"
        lines.append(f"read {delay} ms after a write, {len(got)} tries: {len(got) - len(ok)} refused; {speed}; "
                     f"showed the new settings {states['new']}, the old {states['old']}, other {states['other']}")
        bench.log("    " + lines[-1])
    rec["at"] = time.time()
    bench.dev.drain()


def cmd_baseline(bench):
    bench.lock()
    bench.new_dir("baseline")
    bench.check_service()
    bench.take_baseline(bench.args.seconds)


def cmd_plan(bench):
    tests = expand(bench.args.tests or list(QUESTIONS))
    plan(bench, tests)


def cmd_verify(bench):
    bench.load_baseline()
    bench.open()
    s, n = bench.dev.settings(), bench.dev.names()
    st = bench.dev.status(fresh=True)
    ok = s == bench.base_s and n == bench.base_n and u16(st, S_SAVED) == u16(bench.base_s, SET_CRC)
    print(f"settings {'equal' if s == bench.base_s else 'DIFFER'}; names {'equal' if n == bench.base_n else 'DIFFER'}; "
          f"status 0x0F {u16(st, S_SAVED):#06x} (baseline {u16(bench.base_s, SET_CRC):#06x})")
    for line in (diff_text(bench.base_s, s, settings_field) if s != bench.base_s else []):
        print(line)
    for line in (diff_text(bench.base_n, n, names_field) if n != bench.base_n else []):
        print(line)
    print("VERIFY OK" if ok else "VERIFY DIFFERS")
    return 0 if ok else 1


def cmd_restore(bench):
    bench.lock()
    bench.new_dir("restore")
    bench.load_baseline("restore")
    bench.check_service("restore")
    bench.open()
    bench.restore_universe()
    r = bench.restore("restore command")
    print("RESTORE OK" if r.get("ok") else "RESTORE NOT SAVED" if r.get("unsaved") else "RESTORE FAILED")
    return 0 if r.get("ok") else 1


def cmd_run(bench):
    tests = expand(bench.args.tests)
    bench.lock()
    bench.new_dir("run")
    bench.check_service()
    if bench.args.baseline:
        bench.load_baseline()
        bench.open()
        s, n = bench.dev.settings(), bench.dev.names()
        st = bench.dev.status(fresh=True)
        if s != bench.base_s or n != bench.base_n or u16(st, S_SAVED) != u16(bench.base_s, SET_CRC):
            raise Refused("the device does not equal the given baseline; run verify")
        bench.log("device equals the given baseline; the pump's band is recorded afresh")
        bench.band, _, _ = bench.record_band(bench.base_s, bench.args.preflight)
        (bench.dir / "band.json").write_text(json.dumps(bench.band, indent=1))
    else:
        bench.take_baseline(bench.args.preflight)
        bench.args.baseline = str(bench.dir / "baseline")
        bench.load_baseline()
    bench.exp_s, bench.exp_n = bench.base_s, bench.base_n
    for name in tests:
        if test_alarm_mask(name) & u16(bench.base_s, ALARMS):
            raise Refused(f"{name} needs its alarm switches off in the baseline")
    bench.watcher = Watcher(bench.base_s, bench.band)
    results = {}
    aborted = None
    try:
        for name in tests:
            if bench.interrupted:
                raise KeyboardInterrupt
            try:
                run_test(bench, name)
                results[name] = "done"
            except Abort as e:
                results[name] = f"aborted: {e}"
                aborted = e
                break
    except KeyboardInterrupt:
        bench.log("interrupted; restoring")
        aborted = "interrupted"
        results["interrupted"] = True
    finally:
        final = bench.last_restore
        if final is None or final.get("ok"):
            final = bench.restore("end of run")
        results["final_restore"] = "OK" if final.get("ok") else "NOT SAVED" if final.get("unsaved") else "FAILED"
        if set(bench.touched_tests) & NAMES_TESTS:
            results["todo"] = ("after the next start of the device, run verify (reads only): the names in flash "
                               "cannot be confirmed over USB")
        (bench.dir / "summary.json").write_text(json.dumps(results, indent=1))
        bench.log(f"summary: {results}")
    return 1 if aborted or not final.get("ok") else 0


def expand(tests):
    out = []
    for t in tests:
        out += ALL if t == "all" else [t]
    for t in out:
        if t not in QUESTIONS:
            raise Refused(f"no test {t}; see list")
    return list(dict.fromkeys(out))


def cmd_list(_):
    print("all: " + " ".join(ALL) + ". Name other tests explicitly.\n")
    for name in QUESTIONS:
        print(f"{name:9} {QUESTIONS[name]}")
    print("\nleft out:")
    for k, v in LEFT_OUT.items():
        print(f"  {k}: {v}")


def main():
    os.umask(0o077)
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--device", "--hidraw", dest="device", metavar="PATH",
                    help="hidraw node; default: the one whose HID_ID is the OCTO's")
    ap.add_argument("--out", metavar="DIR", help="results folder (default: local/bench beside this folder)")
    ap.add_argument("--baseline", metavar="DIR", help="baseline folder (default: the newest under the results folder)")
    ap.add_argument("--engine-toml", metavar="FILE", help="the Coldplate service's engine.toml to check")
    ap.add_argument("--new-baseline-ok", action="store_true",
                    help="accept a baseline whose test bytes differ from the previous baseline")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("baseline")
    p.add_argument("--seconds", type=float, default=60, help="status reports to record for the pump's band")
    p = sub.add_parser("plan")
    p.add_argument("tests", nargs="*")
    p = sub.add_parser("run")
    p.add_argument("tests", nargs="+")
    p.add_argument("--preflight", type=float, default=60, help="seconds of status reports before the first write")
    p = sub.add_parser("restore")
    p.add_argument("--tests", nargs="+", metavar="TEST",
                   help="put back the bytes of these tests (default: those the run that used the baseline wrote)")
    p.add_argument("--any-restart", action="store_true",
                   help="restore even though the service's restart setting is not \"nothing\"")
    sub.add_parser("verify")
    sub.add_parser("list")
    args = ap.parse_args()
    bench = Bench(args)

    def on_signal(signum, _frame):
        if bench.restoring:
            bench.interrupted = True
            try:
                print("restoring; wait", flush=True)
            except (OSError, ValueError):
                pass
            return
        raise KeyboardInterrupt

    for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
        if signum != signal.SIGHUP or signal.getsignal(signum) != signal.SIG_IGN:
            signal.signal(signum, on_signal)
    commands = {"baseline": cmd_baseline, "plan": cmd_plan, "run": cmd_run, "restore": cmd_restore,
                "verify": cmd_verify, "list": cmd_list}
    try:
        return commands[args.cmd](bench) or 0
    except (Refused, Abort, Transient, DeviceError, OSError) as e:
        if bench.logfile:
            bench.log(f"refused: {e}")
        else:
            print(f"refused: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        bench.log("interrupted")
        return 130


if __name__ == "__main__":
    sys.exit(main())
