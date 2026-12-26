from struct import pack_into

from devices._reports import model, pulse, start


def build(firmware=None):
    return start(model("AMPINEL", 0xF015, 0, firmware, 544,
                       firmware_offset=None, interface=1), update)


def update(status, reports, elapsed_ms):
    currents = [3200 + 40 * n + pulse(elapsed_ms) * 10 for n in range(6)]
    pack_into(">6H", status, 0x6F, *currents)
    pack_into(">HH", status, 0xC7, round(sum(currents) * 0.12), sum(currents) // 10)
    pack_into(">H", status, 0xCF, 12000)
    pack_into(">H", status, 0xE1, 4250 + pulse(elapsed_ms))
