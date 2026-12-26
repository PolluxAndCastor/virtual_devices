from struct import pack_into

from devices._reports import model, pulse, start


def build(firmware=None):
    return start(model("aquastream ULTIMATE", 0xF00B, 1011, firmware, 104), update)


def update(status, reports, elapsed_ms):
    load = pulse(elapsed_ms)
    pack_into(">HH", status, 0x2D, 2930 + load, 2330)
    pack_into(">H", status, 0x37, 1190 + load)
    pack_into(">H", status, 0x3D, 1200)
    pack_into(">6H", status, 0x41, 100, 1200, 120, 900 + load, 0, 4500)
    pack_into(">4H", status, 0x51, 4100 + load, 550, 660, 245)
