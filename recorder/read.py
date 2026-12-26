"""Reads everything a device tells about itself: descriptors, reports and a stretch of status."""

import json
import time

from virtual_devices.families import family, model_of
from . import Stop
from .usbfs import FEATURE

STATUS_SECONDS = 120
POLL_S = 1.0


def main_interface(source, known):
    """The interface with the device's own reports. Keyboards, mice and media keys have a usage page below 0xFF00."""
    own = [number for number, raw in source.hid.items() if raw[:1] == b"\x06" and int.from_bytes(raw[1:3], "little") >= 0xFF00]
    return max(own, key=lambda number: (known.status in source.map[number], max(source.map[number].values(), default=0)), default=None)


def left_out(known, id_):
    """Why a listed feature report is not asked for, or None."""
    if known.save and id_ == known.save[1][0]:
        return "save command"
    return "picture" if id_ in known.pictures else None


def read(source, found, folder, seconds=STATUS_SECONDS):
    """Write the raw recording into `folder`. It holds the real serial number, so it stays private."""
    known = family(model_of(found.product, found.name))
    interface = main_interface(source, known)
    if interface is None:
        raise Stop(f"{found.name} has no reports of its own on USB, so there is nothing to record.")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "usb-descriptors.bin").write_bytes(source.usb.device + source.usb.configuration)
    for index, data in source.strings.items():
        (folder / f"string{index}.bin").write_bytes(data)
    for name, data in source.platform.items():
        (folder / name).write_bytes(data)
    for number, data in source.hid.items():
        (folder / f"hid-report-descriptor-{number}.bin").write_bytes(data)
    missing = []
    for number, id_, length in source.features():
        if (FEATURE, id_) == known.status and number == interface:
            continue
        why = left_out(known, id_) if number == interface else f"on interface {number}"
        if not why:
            try:
                data = source.report(FEATURE, id_, number, length)
                if id_ in (known.settings, known.names) and data != source.report(FEATURE, id_, number, length):
                    raise Stop(f"{found.name} gave two answers to report {id_}. Close other programs that use it, then run this again.")
                (folder / f"feature-{id_:02x}.bin").write_bytes(data)
            except OSError as error:
                why = "the device refused it" if error.errno == 32 else f"not readable: {error.strerror}"
        if why:
            missing.append({"what": f"feature 0x{id_:02x}", "why": why})
    kind, status = known.status
    lines = polled(source, interface, status, seconds) if kind == FEATURE else sent(source, interface, seconds)
    if not any(data[0] == status for _, data in lines):
        raise Stop(f"{found.name} sent no status report. Unplug it from USB for a moment, plug it in and run this again.")
    (folder / "input.jsonl").write_text("".join(json.dumps([at, data.hex()]) + "\n" for at, data in lines))
    about = {"name": found.name, "product": found.product, "interface": interface, "statuses": len(lines), "missing": missing,
             "reports": {str(number): [[kind, id_, size] for (kind, id_), size in sorted(got.items())]
                         for number, got in source.map.items()}}
    (folder / "read.json").write_text(json.dumps(about, indent=2) + "\n")
    return about


def sent(source, interface, seconds):
    """The input reports a device sends by itself. The first one may have waited in the device, so it does not count."""
    endpoint = next(((address, size) for address, number, size in source.interrupts() if number == interface), None)
    lines, waited = [], endpoint and source.usb.receive(*endpoint)
    start = time.monotonic()
    while waited and time.monotonic() < start + seconds:
        if data := source.usb.receive(*endpoint):
            lines.append((round((time.monotonic() - start) * 1000), data))
    return lines


def polled(source, interface, id_, seconds):
    """The status of a device that only answers, asked for once a second."""
    lines, start = [], time.monotonic()
    while (now := time.monotonic() - start) < seconds:
        if (FEATURE, id_) not in source.map[interface]:
            break
        lines.append((round(now * 1000), source.report(FEATURE, id_, interface, source.map[interface][FEATURE, id_])))
        time.sleep(max(0.0, start + len(lines) * POLL_S - time.monotonic()))
    return lines
