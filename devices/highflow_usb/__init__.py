from struct import pack_into

from devices._reports import model, pulse, start


def build(firmware=None):
    device = model("high flow USB", 0xF003, 1012, firmware, 50, report_id=2,
                   firmware_offset=3, byteorder="little",
                   serial_offset=9, serial_size=2, status_feature=True)
    return start(device, update)


def update(status, reports, elapsed_ms):
    load = pulse(elapsed_ms)
    pack_into("<H", status, 0x23, 912 + load)
    pack_into("<HH", status, 0x2B, 2380, 2970 + load)
