from struct import pack_into

from devices._reports import model, pulse, start, temperature, tick
from devices.octo.reports import SAVE_REPORT, sealed


def build(firmware=None):
    settings = bytearray(1666)
    pack_into(">BHBH", settings, 0, 3, 1, 2, 169)
    settings[0x10] = 160
    for i in range(4):
        at = 0x13 + i * 70
        pack_into(">BBB3xHBB", settings, at, 15, 1, 240, 0xFFFF, 10, 15)
        for j in range(6):
            pack_into(">4B", settings, at + 46 + j * 4, 255, 0, 255, 0)
        pack_into(">3B", settings, 0x58B + i * 3, i + 1, i, 0)
    device = model("farbwerk 360", 0xF010, 1025, firmware, 182, interface=1,
                   boot_offset=0x18, boot_size=4, settings=sealed(settings), save=SAVE_REPORT, save_kind="output",
                   checksum="crc16_usb")
    return start(device, update)


def update(status, reports, elapsed_ms):
    tick(status, elapsed_ms)
    inputs = (2780 + pulse(elapsed_ms), 2530, 2950, 2410)
    for i, raw in enumerate(inputs):
        pack_into(">h", status, 0x32 + i * 2, temperature(reports[3], 8 + i * 2, raw))
    pack_into(">16H", status, 0x3A, *([0x7FFF] * 16))
