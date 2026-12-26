import argparse
import json
import os
import signal
import sys
from pathlib import Path
from typing import Sequence

from devices.octo import SERIAL
from virtual_devices.clock import RealClock
from virtual_devices.control import ControlServer, Simulator, control, parse_words
from devices.octo.device import STATUS_PERIOD_MS, Device, Options
from devices.octo.reports import PacketError
from virtual_devices.usbip import UsbipServer
from virtual_devices.usbredir import UsbredirServer

DEFAULT_USBIP_PORT = 3241


def fault_word(word: str) -> tuple[str, float | str | None]:
    name, _, value = word.partition("=")
    if not value:
        return name, None
    try:
        return name, float(value)
    except ValueError:
        return name, value


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="python3 -m virtual_octo",
                                  description="A virtual Aqua Computer OCTO, served only to a VM.")
    commands = top.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the virtual OCTO")
    serve.add_argument("--usbip", "--port", dest="usbip", type=int, metavar="PORT",
                       help=f"USB/IP port on 127.0.0.1 (0: any free one; {DEFAULT_USBIP_PORT} without a transport)")
    serve.add_argument("--usbredir", type=int, metavar="PORT", help="usbredir port on 127.0.0.1 (0: any free one)")
    serve.add_argument("--control", metavar="PATH", help="Unix socket for faults, environment and state")
    serve.add_argument("--ready", metavar="FILE", help="file that gets the port(s) once every server listens")
    serve.add_argument("--state", metavar="FILE", help="flash file: read at start if it exists, stored at a save and at exit")
    serve.add_argument("--fault", action="append", default=[], metavar="NAME[=VALUE]", help="a fault from the start")
    serve.add_argument("--firmware", type=int, default=1021, help="firmware version it reports")
    serve.add_argument("--serial", default=SERIAL, help="serial number AAAAA-BBBBB")
    serve.add_argument("--settings", metavar="FILE", help="settings report to start from (1631 bytes)")
    serve.add_argument("--names", metavar="FILE", help="names report to start from (1013 bytes)")
    serve.add_argument("--interval", type=float, default=STATUS_PERIOD_MS / 1000, metavar="SECONDS", help="seconds between status reports")
    serve.add_argument("--unpaced", action="store_true", help="omit normal USB and HID reply delays")
    ctl = commands.add_parser("ctl", help="talk to a running virtual OCTO")
    ctl.add_argument("--control", required=True, metavar="PATH")
    ctl.add_argument("words", nargs="+")
    return top


def build(args: argparse.Namespace) -> Simulator:
    options = Options(
        serial=args.serial, firmware=args.firmware,
        settings=Path(args.settings).read_bytes() if args.settings else None,
        names=Path(args.names).read_bytes() if args.names else None,
        state_path=Path(args.state) if args.state else None,
        paced=not args.unpaced,
        status_period_ms=max(1, round(args.interval * 1000)),
        faults=[fault_word(word) for word in args.fault])
    clock = RealClock()
    device = Device(clock, options)
    usbip = args.usbip
    if usbip is None and args.usbredir is None:
        usbip = DEFAULT_USBIP_PORT
    transports = []
    if usbip is not None:
        transports.append(UsbipServer(device, clock, usbip))
    if args.usbredir is not None:
        transports.append(UsbredirServer(device, clock, args.usbredir))
    return Simulator(device, clock, transports)


def write_ready(path: str, sim: Simulator) -> None:
    ports = {t.name: t.port for t in sim.transports}
    text = str(sim.transports[0].port) if len(ports) == 1 else json.dumps(ports)
    temporary = Path(f"{path}.tmp")
    temporary.write_text(text)
    os.replace(temporary, path)


def serve(args: argparse.Namespace) -> int:
    try:
        sim = build(args)
    except (OSError, ValueError) as error:
        print(f"virtual OCTO: cannot start: {error}", file=sys.stderr)
        return 2
    server = ControlServer(sim, Path(args.control)) if args.control else None
    for name in (signal.SIGINT, signal.SIGTERM):
        signal.signal(name, lambda *_: sim.stopping.set())
    sim.clock.start()
    try:
        try:
            for transport in sim.transports:
                transport.start()
            if server is not None:
                server.start()
        except OSError as error:
            print(f"virtual OCTO: cannot start: {error}", file=sys.stderr)
            server = None
            return 2
        if args.ready:
            write_ready(args.ready, sim)
        listening = ", ".join(f"{t.name} 127.0.0.1:{t.port}" for t in sim.transports)
        print(f"virtual OCTO {args.serial} on {listening}", file=sys.stderr, flush=True)
        while not sim.stopping.wait(0.5):
            pass
    finally:
        if server is not None:
            server.stop()
        for transport in sim.transports:
            transport.stop()
        sim.device.close()
        sim.clock.stop()
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "ctl":
        try:
            request = parse_words(args.words)
        except ValueError as error:
            print(f"ctl: {error}", file=sys.stderr)
            return 2
        try:
            reply = control(args.control, request)
        except (OSError, ValueError) as error:
            print(f"ctl: cannot reach the simulator at {args.control}: {error}", file=sys.stderr)
            return 2
        print(json.dumps(reply, indent=2))
        return 0 if reply.get("ok") else 1
    return serve(args)


if __name__ == "__main__":
    sys.exit(main())
