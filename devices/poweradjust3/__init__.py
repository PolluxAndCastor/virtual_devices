from struct import pack_into

from devices._reports import model, pulse, start


def build(firmware=None):
    device = model("poweradjust 3", 0xF0BD, 1010, firmware, 49, report_id=3,
                   firmware_offset=0x21, byteorder="little",
                   serial_offset=0x27, serial_size=2, status_feature=True)
    return start(device, update)


def update(status, reports, elapsed_ms):
    load = pulse(elapsed_ms)
    pack_into("<6HB", status, 1, 3710 + load, 2380, 130, 1180, 12100 + load,
              1580 + load, 250)
