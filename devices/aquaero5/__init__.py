from struct import pack_into, unpack_from

from devices._reports import curve, demand, model, pulse, start, temperature
from devices.octo.firmware import fitted
from devices.octo.reports import i16, u16


def build(firmware=None):
    return aquaero(5, firmware)


def aquaero(generation, firmware):
    settings = bytearray(2707)
    pack_into(">BH", settings, 0, 11, 1200)
    for i in range(4):
        pack_into(">3H", settings, 0x15B + 7 * i, 0xFFFF, 0xFFFF, 0xFFFF)
        base = 0x61C + 68 * i
        pack_into(">HH", settings, base, i, 2500)
        curve(settings, base + 4)
    for i in range(8):
        pack_into(">BHH", settings, 0x177 + 5 * i, 0, 5000, 300)
        pack_into(">8H", settings, 0x59C + 16 * i, i, 3000, 1400, 1200, 0, 40, 20, 0)
    for i in range(16):
        pack_into(">3H", settings, 0x4FC + 6 * i, i % 8, 3200, 2900)
    pack_into(">H", settings, 0x19F, 169)
    for i in range(32):
        pack_into(">H", settings, 0x55C + 2 * i, 4000 + (i % 8) * 500)
    for i, controller in enumerate((0x5C, 0x5D, 0x40, 0x58)):
        mode = 2 if generation == 6 or i == 3 else 0
        pack_into(">7HBBHH", settings, 0x20C + 20 * i, 300, 2000, 0, 10000,
                  10000, 2, 2, 4, mode, controller, 1000)
    version = 2104 if firmware is None else firmware
    device = model(f"aquaero {generation}", 0xF001, 2104, firmware,
                   903 if version >= 2100 else 871, firmware_offset=11, serial_offset=7,
                   settings=bytes(settings), interface=2, outputs={6: 7})
    if generation == 6 and version == 2104:
        device["inventory"] = {
            (1, 1): 903, (1, 3): 8, (1, 12): 1038, (3, 8): 2113, (3, 11): 2707,
            (2, 4): 2114, (2, 6): 7, (2, 7): 17, (2, 9): 1038, (2, 10): 28,
        }
    pack_into(">H", device["status"], 5, 1200)
    boot, hardware = (102, 5600) if generation == 5 else (200, 6000)
    pack_into(">HH", device["status"], 13, boot, hardware)
    return start(device, update)


def output(data, status, controller):
    if 0x5C <= controller < 0x7C:
        return u16(data, 0x55C + (controller - 0x5C) * 2)
    if 0x40 <= controller < 0x48:
        offset = 0x59C + (controller - 0x40) * 16
        mode = 1
    elif 0x58 <= controller < 0x5C:
        offset = 0x61C + (controller - 0x58) * 68
        mode = 2
    else:
        return 10000
    source = u16(data, offset)
    if source >= 8:
        return 10000
    value = i16(status, 0x65 + source * 2)
    return demand(data, mode, offset + 2 * mode, value)


def update(status, reports, elapsed_ms):
    data = reports[11]
    seconds = elapsed_ms // 1000 & 0xFFFFFFFF
    pack_into(">I", status, 1, (500000000 + seconds) & 0xFFFFFFFF)
    pack_into(">II", status, 0x11, seconds, seconds)
    pack_into(">56H", status, 0x65, *([0x7FFF] * 56))
    for i in range(8):
        raw = 2900 - 50 * i + pulse(elapsed_ms)
        pack_into(">h", status, 0x65 + i * 2, temperature(data, 0xDB + i * 2, raw))
    pack_into(">4H", status, 0xBD, 3410, 3410, 3560, 3560)
    pack_into(">14H", status, 0xF9, 1230, 0, *([0x7FFF] * 12))
    for i in range(4):
        base = 0x20C + i * 20
        request = output(data, status, u16(data, base + 16))
        minimum, maximum = unpack_from(">HH", data, base + 4)
        duty = fitted(min(request, 10000), min(minimum, 10000), min(maximum, 10000))
        voltage = 1200 if data[base + 15] == 2 and duty else round(duty * 0.12)
        current = round(180 * duty / 10000)
        power = round(current * voltage / 1000)
        pack_into(">6H", status, 0x167 + i * 12, round(duty / 5), duty, voltage, current, power, 0)
    for i in range(4, 12):
        pack_into(">H", status, 0x167 + i * 12, 0xFFFF)
    for i in range(6):
        pack_into(">4H", status, 0x1F7 + i * 8, 0x02FF, 0xFFFF, 0xFFFF, 0xFFFF)
    status[0x2DF:0x31F] = data[0x55C:0x59C]
