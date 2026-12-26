from struct import pack_into

from devices import aquaero5, quadro


def build(firmware=None):
    return aquaero5.aquaero(6, firmware)


def update(status, reports, elapsed_ms):
    aquaero5.update(status, reports, elapsed_ms)


def configure(device, setup):
    data = bytearray(device["settings"])
    data[0x20C + 3 * 20 + 15] = 0
    expansion = quadro.build()
    quadro.configure(expansion, setup)

    def linked(status, reports, elapsed_ms):
        update(status, reports, elapsed_ms)
        pack_into(">8H", status, 0x65, 2461, *([0x7FFF] * 6), 2421)
        pack_into(">H", status, 0xF9, 0)
        for i, rpm in enumerate((4823, 4716, 1476, 0)):
            pack_into(">H", status, 0x167 + 12 * i, rpm)
        for i in range(2):
            pack_into(">HH", status, 0x167 + 12 * i + 6, 0, 0)
        source = bytearray(expansion["status"])
        quadro.linked(source, {3: expansion["settings"]}, elapsed_ms)
        status[0x75:0x7D] = source[0x34:0x3C]
        status[0xFD:0xFF] = source[0x6E:0x70]
        for i in range(4):
            at, dest = 0x70 + 13 * i, 0x197 + 12 * i
            status[dest:dest + 10] = source[at + 8:at + 10] + source[at:at + 8]

    device.update(settings=bytes(data), update=linked, snapshot=True)
