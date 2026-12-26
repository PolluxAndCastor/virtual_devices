import fcntl
import json
import threading
from contextlib import ExitStack, contextmanager

from .clock import RealClock
from .control import ControlServer, Simulator
from .models import create
from .setups import REPORTED, specs as setup_specs
from .usbip import UsbipServer
from .usbredir import UsbredirServer


def port_at(first, index):
    if first == 0:
        return 0
    if not 1 <= first <= first + index <= 65535:
        raise ValueError("ports must be 0 or in the range 1 to 65535")
    return first + index


def parse(spec):
    """MODEL[:FIRMWARE[:UNIT]]. A recorded firmware plays the recording with the lowest number unless UNIT names another."""
    key, *numbers = spec.split(":")
    if len(numbers) > 2 or not all(number.isdecimal() for number in numbers):
        raise ValueError(f"{spec!r} is not MODEL[:FIRMWARE[:UNIT]]")
    firmware, unit = [*map(int, numbers), None, None][:2]
    return key, firmware, unit


@contextmanager
def lab(directory, specs, usbredir=0, usbip=None, stopping=None, setup=None, fitted=False):
    if setup:
        if specs:
            raise ValueError("choose either a setup or individual models")
        specs = setup_specs(setup)
    if not specs or (usbredir is None and usbip is None):
        raise ValueError("choose devices and at least one transport")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    ready = directory / "ready.json"
    stopping = stopping or threading.Event()
    with ExitStack() as stack:
        lock = stack.enter_context((directory / ".lock").open("a"))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ready.unlink(missing_ok=True)
        records = []
        for index, spec in enumerate(specs):
            key, firmware, unit = parse(spec)
            stem = f"{index + 1:02}-{key}"
            if setup in REPORTED:
                stem = f"{setup}-{stem}"
            clock = RealClock()
            device = create(clock, key, index + 1, firmware, directory / f"{stem}.json", setup, unit, fitted)
            stack.callback(device.close)
            clock.start()
            stack.callback(clock.stop)
            sim = Simulator(device, clock, stopping=stopping)
            sock = directory / f"{stem}.sock"
            record = {"model": key, "serial": device.options.serial, "firmware": device.options.firmware,
                      "control": str(sock)}
            if "folder" in getattr(device, "model", {}):
                record["recording"] = device.model["folder"].name
                if device.model["fit"]:
                    record["fitted"] = True
            for transport, base in ((UsbredirServer, usbredir), (UsbipServer, usbip)):
                if base is not None:
                    server = transport(device, clock, port_at(base, index))
                    server.start()
                    stack.callback(server.stop)
                    sim.transports.append(server)
                    record[server.name] = server.port
            control = ControlServer(sim, sock)
            control.start()
            stack.callback(control.stop)
            records.append(record)
        if fitted and not any("fitted" in record for record in records):
            raise ValueError("none of these recordings has a fit.json, see python3 -m virtual_devices fit")
        temp = ready.with_suffix(".tmp")
        temp.write_text(json.dumps(records, indent=2) + "\n")
        temp.replace(ready)
        stack.callback(ready.unlink, missing_ok=True)
        yield records
