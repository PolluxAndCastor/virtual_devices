"""Where each model keeps what a recording and its player need. Offsets count from the report ID.

The sources are the protocol notes in Coldplate's `docs/devices/`. `docs/models.md` marks what is **assumed**.
"""

import re
from dataclasses import dataclass, field
from functools import cache

from devices.octo.reports import SAVE_REPORT, STATUS_SAVED, u16

INPUT, OUTPUT, FEATURE = 1, 2, 3
DISPLAY = 0x0C
MISSING = b"\x7f\xff"
UPTIME = (0x14, 4, 100)
NAME = 24
NAMES = {1013: (3, 42), 773: (3, 32), 3091: (1, 40)}
PICTURES = {3091: (961, 2128)}


@dataclass(frozen=True)
class Feed:
    """A packet of software sensor values: words from byte 1 on, and where the status shows them for how long."""

    status: tuple
    units: int | None = None
    kept_ms: int = 15_000


@dataclass(frozen=True)
class Family:
    status: tuple = (INPUT, 1)
    settings: int | None = 3
    names: int | None = 8
    save: tuple = (OUTPUT, SAVE_REPORT)
    firmware: int | None = 13
    serial: int = 3
    serial_size: int = 4
    byteorder: str = "big"
    key: tuple | None = None
    saved: int | None = None
    pictures: tuple = (DISPLAY,)
    counters: tuple = (UPTIME,)
    packets: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    feeds: dict = field(default_factory=dict)


def row(first, count):
    return tuple(range(first, first + 2 * count, 2))


BY_FEATURE = (FEATURE, SAVE_REPORT)
AQUAERO = Family(settings=11, names=None, save=None, firmware=11, serial=7,
                 counters=((1, 4, 1000), (0x11, 4, 1000), (0x15, 4, 1000)), outputs={7: 17}, pictures=(DISPLAY, 8))
POLLED = Family(status=(FEATURE, 2), settings=None, names=None, save=None, firmware=3, serial=9, serial_size=2,
                byteorder="little", key=(11, 6), counters=())
FAMILIES = {
    "octo": Family(saved=STATUS_SAVED, packets={4: 51, 12: 63, 10: 51, 11: 364}, feeds={4: Feed(row(0x45, 16), 0x65)}),
    "quadro": Family(save=BY_FEATURE, packets={4: 67}, feeds={4: Feed(row(0x3C, 16), 0x5C, 10_000)}),
    "d5next": Family(save=BY_FEATURE),
    "highflow": Family(counters=(UPTIME, (0x20, 2, None), (0x65, 4, None), (0x69, 4, None), (0x6D, 4, 1000))),
    "vision": Family(pictures=(DISPLAY, 5), counters=(UPTIME, (0x20, 2, None), (0x23, 4, 1000))),
    "leakshield": Family(pictures=(DISPLAY, 5), packets={4: 51}, feeds={4: Feed((101, 111), None, 300_000)}),
    "farbwerk_usb": Family(firmware=21),
    "ampinel": Family(firmware=None),
    "aquaero5": AQUAERO,
    "aquaero6": AQUAERO,
    "highflow_usb": POLLED,
    "mps": POLLED,
    "poweradjust3": Family(status=(FEATURE, 3), settings=4, names=None, save=(FEATURE, bytes.fromhex("010200000000")),
                           firmware=0x21, serial=0x27, serial_size=2, byteorder="little", key=(0x29, 6), counters=()),
    "aquastream_xt": Family(status=(FEATURE, 4), settings=6, names=None, save=(FEATURE, bytes.fromhex("02050000")),
                            firmware=0x32, serial=0x3A, serial_size=2, byteorder="little", key=(0x3C, 6), counters=()),
}


def family(key):
    return FAMILIES.get(key, Family())


@cache
def models(product):
    from .models import CATALOG, profile
    return [key for key in CATALOG if profile(key)["pid"] == product]


def model_of(product, name="", status=b""):
    """The key in `CATALOG`, or None. Two product IDs stand for two models each: the aquaero says which it is in its
    status, the meters in their name."""
    found = models(product)
    if len(found) > 1 and found[0] == "aquaero5":
        return "aquaero5" if len(status) > 16 and u16(status, 15) == 5600 else "aquaero6"
    if len(found) > 1:
        return "mps" if re.search(r"\bmps\b", name, re.I) else found[0]
    return found[0] if found else None


def counted(stream, offset, size, byteorder="big"):
    """How far a field counts on over these status reports [(ms, report)]. None if it goes back or is not there."""
    values = [int.from_bytes(data[offset:offset + size], byteorder) for _, data in stream if len(data) >= offset + size]
    steps = [(new - old) % (1 << 8 * size) for old, new in zip(values, values[1:])]
    return None if len(values) < len(stream) or any(step >> 8 * size - 1 for step in steps) else sum(steps)


def keeps_pace(steps, step_ms, time):
    """Whether that many steps fit the time. A report may arrive late by one status period."""
    return steps is not None and abs(steps * step_ms - time) <= time / 50 + 2 * step_ms + 1100


def counters(key, stream):
    """The fields that count on by themselves in these status reports, with the ms of one step.

    A field with a known step has to keep it in the recording, else this unit has something else there. A field without
    one gets the average of the recording, such as the litres of a flow meter."""
    found, time = [], stream[-1][0] - stream[0][0] if stream else 0
    for offset, size, step in family(key).counters:
        steps = counted(stream, offset, size)
        if step is None and steps:
            step = round(time / steps, 1)
            step = int(step) if step == int(step) else step
        if stream and step and keeps_pace(steps, step, time):
            found.append({"offset": offset, "size": size, "step_ms": step})
    return found
