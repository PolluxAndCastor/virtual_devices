from struct import pack_into

from devices._reports import defaults, empty_led, fan, model, pulse, requested, start, temperature, tick
from devices.octo.reports import SAVE_REPORT, sealed, u16


def build(firmware=None):
    settings = bytearray(809)
    pack_into(">BH", settings, 0, 3, 3)
    defaults(settings, 0x2F, 0x41, 5000, 2000)
    defaults(settings, 0x38, 0x96, 7500, 4800, flags=0)
    settings[0xED] = 160
    for i in range(8):
        empty_led(settings, 0xF0 + 70 * i)
    pack_into(">HB", settings, 0x324, 4500, 1)
    device = model("D5 NEXT", 0xF00E, 1019, firmware, 158, interface=1,
                   boot_offset=0x18, boot_size=4, settings=sealed(settings), save=SAVE_REPORT, save_kind="feature",
                   checksum="crc16_usb")
    return start(device, update)


def update(status, reports, elapsed_ms):
    tick(status, elapsed_ms)
    data = reports[3]
    coolant = temperature(data, 0x2D, 2850 + pulse(elapsed_ms))
    pack_into(">2H", status, 0x37, 1200, 500)
    pack_into(">8H", status, 0x3F, *([0x7FFF] * 8))
    pack_into(">h", status, 0x57, coolant)
    for offset, setup, controller, rpm, current in (
        (0x5F, 0x2F, 0x41, 2000, 180), (0x6C, 0x38, 0x96, 4800, 1500)
    ):
        value = requested(data, setup, controller, [coolant])
        fan(status, offset, data, setup, value, rpm, current)
    pack_into(">H", status, 0x59, u16(status, 0x74) // 3)


def configure(device, setup):
    device["status"] += bytes(4)
    device["inventory"] = {(1, 1): 162, (2, 2): 11, (3, 3): 809, (3, 8): 773, (3, 12): 1025}
