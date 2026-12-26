from struct import pack_into

from devices._reports import empty_led, model, names, pulse, start, temperature, tick
from devices.octo.reports import SAVE_REPORT, i16, sealed, u16


def build(firmware=None):
    settings = bytearray(682)
    pack_into(">BH", settings, 0, 3, 1)
    settings[6] = 10
    pack_into(">H", settings, 9, 0x00FE)
    for i in range(4):
        pack_into(">HH", settings, 0x16 + i * 4, i, 10)
    pack_into(">HB", settings, 0x28, 500, 58)
    pack_into(">10H", settings, 0x45, 200, 300, 500, 700, 1000, 1250, 1500, 2000, 2500, 3000)
    settings[0x59] = 160
    settings[0x28D] = 0xF3
    pack_into(">HH", settings, 0x292, 130, 500)
    pack_into(">B4HBB", settings, 0x29D, 10, 450, 4000, 4500, 3000, 0, 1)
    labels = {0: "high flow NEXT", 1: "Supply", 2: "USB", 16: "Internal",
              17: "External", 18: "Flow", 19: "Conductivity", 20: "Power",
              21: "Volume", 22: "Quality"}
    for i in range(8):
        at = 0x5C + i * 70
        empty_led(settings, at)
        settings[at] = int(i >= 6)
        labels[8 + i] = f"LED controller {i + 1}"
        labels[24 + i] = f"Software sensor {i + 1}"
    device = model("high flow NEXT", 0xF012, 1017, firmware, 164, interface=1,
                   boot_offset=0x18, boot_size=4, settings=sealed(settings), names=names(773, 1, labels),
                   save=SAVE_REPORT, save_kind="output", checksum="crc16_usb")
    device["inventory"] = {(1, 1): 164, (2, 2): 11, (3, 3): 682, (3, 8): 773, (3, 12): 1025}
    return start(device, update)


def update(status, reports, elapsed_ms):
    tick(status, elapsed_ms)
    data = reports[3]
    load = pulse(elapsed_ms)
    internal = temperature(data, 0x2B, 2910 + load)
    external = temperature(data, 0x2D, 2750 + load)
    flow = 1200 + load
    conductivity = max(0, min(65535, 210 + i16(data, 0x290)))
    full, empty = u16(data, 0x292), u16(data, 0x294)
    quality = max(0, min(10000, 10000 * (empty - conductivity) // max(1, empty - full)))
    power = round(flow * (internal - external) * 0.001163)
    pack_into(">8H", status, 0x2F, *([0x7FFF] * 8))
    pack_into(">2H2hHh4H", status, 0x51, flow, flow, internal, external, quality,
              max(-32768, min(32767, power)), 210, conductivity, 500, 500)
    seconds = elapsed_ms // 1000
    pack_into(">3I", status, 0x65, seconds // 30 & 0xFFFFFFFF,
              seconds * 666 // 30 & 0xFFFFFFFF, seconds & 0xFFFFFFFF)
    status[0x79] = data[0x2A7]
    pack_into(">hhHH", status, 0x94, internal, external, 500, 500)


def configure(device, setup):
    fast = setup == "vision-loop"
    data = bytearray(device["settings"])
    data[0x10] = 1 if fast else 2
    data[0x28D] = 0xF3 if fast else 0xD3
    pack_into(">h", data, 0x2B, -140 if fast else 0)
    pack_into(">4H", data, 0x29E, 600 if fast else 450, 4500, 4500, 7000 if fast else 3000)
    device["settings"] = sealed(data)

    def meter(status, reports, elapsed_ms):
        update(status, reports, elapsed_ms)
        load = pulse(elapsed_ms)
        flow = 1787 + load // 4 if fast else 330 + load // 8
        internal = temperature(reports[3], 0x2B, 2469 + load if fast else 3087 - load // 2)
        pack_into(">2H2hHh", status, 0x51, flow, flow, internal, 0x7FFF, 10000, 0)
        pack_into(">H", status, 0x5F, 143 if fast else 425)
        pack_into(">hh", status, 0x94, internal, 0x7FFF)
        seconds = elapsed_ms // 1000
        litres = seconds * (1787 if fast else 330) / 36000
        pack_into(">2I", status, 0x65, int(litres) & 0xFFFFFFFF, int(litres * 666) & 0xFFFFFFFF)

    device["update"] = meter
