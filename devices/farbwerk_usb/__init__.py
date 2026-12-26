from struct import pack_into

from devices._reports import model, pulse, start


def build(firmware=None):
    device = model("farbwerk", 0xF00A, 1009, firmware, 140, firmware_offset=0x15)
    pack_into(">H", device["status"], 1, 4)
    return start(device, update)


def update(status, reports, elapsed_ms):
    pack_into(">4H", status, 0x2F, 2540 + pulse(elapsed_ms), 2870, 3050, 0x7FFF)
    for channel in range(4):
        pack_into(">3H", status, 0x43 + channel * 6, 1024 * channel, 2048, 6144)
