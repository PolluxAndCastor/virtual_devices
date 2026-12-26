from struct import pack_into, unpack_from

from devices._reports import defaults, empty_led, fan, model, names, pulse, requested, start, temperature, tick
from devices.octo.reports import SAVE_REPORT, sealed


def build(firmware=None):
    settings = bytearray(961)
    pack_into(">BHBBBH", settings, 0, 3, 3, 28, 0, 0, 169)
    settings[0x18A] = 160
    settings[0x3BD] = 1
    labels = {16: "Flow", 23: "Strip"}
    for i in range(4):
        defaults(settings, 0x12 + 9 * i, 0x36 + 85 * i, 4000 + 500 * i, 2000)
        labels[i] = f"Fan {i + 1}"
        labels[17 + i] = f"Sensor {i + 1}"
    for i in range(8):
        empty_led(settings, 0x18D + 70 * i, brightness=100)
        labels[8 + i] = f"LED controller {i + 1}"
    for i in range(16):
        labels[24 + i] = f"Software sensor {i + 1}"
    device = model("QUADRO", 0xF00D, 1034, firmware, 188 if firmware == 1028 else 220,
                   interface=1, boot_offset=0x18, boot_size=4,
                   settings=sealed(settings), names=names(1013, 3, labels),
                   save=SAVE_REPORT, save_kind="feature", sensor_len=67, checksum="crc16_usb")
    pack_into(">H", device["status"], 1, 3)
    if device["firmware"] == 1034:
        device["inventory"] = {(1, 1): 220, (2, 2): 11, (3, 3): 961, (3, 8): 1013}
        device["save_kinds"] = "feature", "output"
    return start(device, update)


def update(status, reports, elapsed_ms):
    tick(status, elapsed_ms)
    data = reports[3]
    load = pulse(elapsed_ms)
    inputs = (2800 + load, 2530, 2850, 2410)
    sensors = [temperature(data, 10 + 2 * i, t) for i, t in enumerate(inputs)]
    pack_into(">4h", status, 0x34, *sensors)
    feed = reports.get(4)
    if feed:
        status[0x3C:0x6C] = feed[1:49]
    else:
        pack_into(">16H16x", status, 0x3C, *([0x7FFF] * 16))
    flow = 1250 + load
    pack_into(">HH", status, 0x6C, 1200, flow)
    sensors.extend([flow, *unpack_from(">16h", status, 0x3C)])
    for i in range(4):
        source = i
        seen = set()
        while source not in seen:
            seen.add(source)
            mode = data[0x36 + source * 85]
            if not 3 <= mode <= 6:
                break
            source = mode - 3
        value = requested(data, 0x12 + 9 * source, 0x36 + 85 * source, sensors)
        fan(status, 0x70 + 13 * i, data, 0x12 + 9 * i, value, 2000, 180)
        if len(status) == 220:
            pack_into(">H", status, 0xAA + i * 8, value)
    if len(status) == 220:
        status[0xDB] = data[0x3BD]


def configure(device, setup):
    data = bytearray(device["settings"])
    pack_into(">H", data, 6, 522)
    for i, power in enumerate((0, 2000, 5020, 2000)):
        pack_into(">HH", data, 0x37 + 85 * i, power, 0xFFFF)
    device.update(settings=sealed(data), update=linked, snapshot=True)


def linked(status, reports, elapsed_ms):
    update(status, reports, elapsed_ms)
    pack_into(">4H", status, 0x34, 0x7FFF, 0x7FFF, 2419, 2478)
    pack_into(">H", status, 0x6E, 0)
    pack_into(">H", status, 0x76, 9)
    pack_into(">H", status, 0x83, 0)
    for i, rpm in enumerate((745, 0, 0, 1493)):
        pack_into(">H", status, 0x78 + 13 * i, rpm)
