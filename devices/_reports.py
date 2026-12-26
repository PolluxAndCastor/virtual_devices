from struct import pack_into

from devices.octo.firmware import on_curve
from devices.octo.reports import i16, sealed, u16


def model(name, pid, default, firmware, length, *, report_id=1, firmware_offset=13,
          serial_offset=3, byteorder="big", **options):
    version = default if firmware is None else firmware
    status = bytearray(length)
    if status:
        status[0] = report_id
    if firmware_offset is not None:
        status[firmware_offset:firmware_offset + 2] = version.to_bytes(2, byteorder)
    if serial_offset is not None:
        size = options.get("serial_size", 4)
        status[serial_offset:serial_offset + 2] = (10000).to_bytes(2, byteorder)
        if size == 4:
            status[serial_offset + 2:serial_offset + 4] = (1).to_bytes(2, byteorder)
    return {
        "name": name, "pid": pid, "firmware": version,
        "firmware_offset": firmware_offset, "serial_offset": serial_offset,
        "byteorder": byteorder, "status": status or b"", "sensor_len": 0,
        "checksum": "none", **options,
    }


def start(device, update):
    reports = {device[k][0]: device[k] for k in ("settings", "names") if k in device}
    update(device["status"], reports, 0)
    device["status"] = bytes(device["status"])
    return device


def identification(name, pid, firmware):
    return model(name, pid, 0, firmware, 0, serial_offset=None,
                 firmware_offset=None, identification_only=True)


def pulse(elapsed_ms):
    phase = elapsed_ms // 1000 % 24
    return min(phase, 24 - phase)


def names(length, structure, labels):
    data = bytearray(length)
    pack_into(">BH", data, 0, 8, structure)
    for slot, label in labels.items():
        pack_into("24s", data, 3 + slot * 24, label.encode("ascii"))
    return sealed(data)


def tick(status, elapsed_ms):
    pack_into(">II", status, 0x14, elapsed_ms // 100 & 0xFFFFFFFF, 1)


def temperature(settings, index, raw):
    return max(-32767, min(raw + i16(settings, index), 32766))


def defaults(data, setup, controller, power, rpm, flags=2):
    pack_into(">B4H", data, setup, flags, 500, 10000, 10000, rpm)
    pack_into(">B10H", data, controller, 0, power, 0, 3500, 1400, 1200, 0, 40, 20, 1, 2500)
    curve(data, controller + 21)


def curve(data, offset):
    for i in range(16):
        pack_into(">H", data, offset + 2 * i, 2000 + 200 * i)
        pack_into(">H", data, offset + 32 + 2 * i, 2500 + 500 * i)


def demand(settings, mode, offset, reading):
    if mode == 1:
        target = i16(settings, offset)
        return max(0, min(10000, 5000 + (reading - target) * 10))
    points = [(i16(settings, x), u16(settings, x + 32)) for x in range(offset, offset + 32, 2)]
    return on_curve(points, reading)


def requested(data, setup, controller, sensors):
    mode = data[controller]
    source = u16(data, controller + 3)
    if mode == 0:
        return u16(data, controller + 1)
    if mode in (1, 2) and source < len(sensors) and sensors[source] not in (-32768, 32767):
        return demand(data, mode, controller + (5 if mode == 1 else 21), sensors[source])
    return u16(data, setup + 5)


def fan(status, offset, data, setup, value, full_rpm, full_ma):
    minimum = min(u16(data, setup + 1), 10000)
    maximum = min(u16(data, setup + 3), 10000)
    power = min(max(value, minimum), maximum) if value or data[setup] & 1 else 0
    current = round(full_ma * power / 10000)
    rpm = round(full_rpm * power / 10000)
    pack_into(">5H", status, offset, power, 1200, current, round(current * 1.2), rpm)


def empty_led(data, offset, brightness=255):
    data[offset + 2] = 1
    pack_into(">HBBHHBBHHBB", data, offset + 6, 0xFFFF, 10, 15,
              0, 100, 1, 100, 0, 100, 0, brightness)
