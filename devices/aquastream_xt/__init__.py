from struct import pack_into

from devices._reports import model, pulse, start


def build(firmware=None):
    settings = bytearray(52)
    settings[:4] = bytes((6, 10, 0, 4))
    pack_into("<H", settings, 8, 11250)
    pack_into("<HHBBHB", settings, 0x16, 4800, 4800, 1, 153, 100, 2)
    pack_into("<6HBB", settings, 0x1F, 3500, 100, 100, 100, 2400, 4100, 76, 255)
    device = model("aquastream XT", 0xF0B6, 1017, firmware, 66, report_id=4,
                   firmware_offset=0x32, byteorder="little",
                   serial_offset=0x3A, serial_size=2, status_feature=True,
                   settings=bytes(settings), save=bytes((2, 5, 0, 0)), save_kind="feature")
    return start(device, update)


def update(status, reports, elapsed_ms):
    duty = reports[6][0x1B]
    load = pulse(elapsed_ms)
    pack_into("<8H", status, 7, round(756 * duty / 255), 732, 310, 3650 + load,
              2350, 2850 + load, 11250, 7500)
    rpm = round(2100 * duty / 255)
    period = min(65535, round(5646000 / rpm)) if rpm else 0
    pack_into("<HHB", status, 0x1B, period, 0 if rpm else 4, duty)
