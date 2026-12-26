import argparse
import json
import signal
import sys
import threading
from pathlib import Path

from .control import control, parse_words
from .lab import lab
from .models import CATALOG, profile
from .recorded import recordings
from .setups import names


def parser():
    cli = argparse.ArgumentParser(prog="python3 -m virtual_devices",
                                  description="Serve virtual Aqua Computer devices only to isolated VMs.")
    commands = cli.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list device keys, USB IDs, report support, recordings and setups")
    serve = commands.add_parser("serve", help="run one or more devices on loopback")
    serve.add_argument("--setup", choices=names(), help="run the devices of one person together")
    serve.add_argument("models", nargs="*", metavar="MODEL[:FIRMWARE[:UNIT]]",
                       help="a recorded firmware plays its recording, UNIT 2 the second one; repeat a model to get "
                            "another serial")
    serve.add_argument("--fitted", action="store_true",
                       help="answer writes nobody recorded with the model of fit.json, which is modelled, not recorded")
    serve.add_argument("--directory", type=Path, default=Path("local/lab"), help="state, sockets and ready.json")
    serve.add_argument("--usbredir", type=int, help="first usbredir port, 0 picks free ports (default)")
    serve.add_argument("--usbip", type=int, help="first guest USB/IP port, 0 picks free ports")
    ctl = commands.add_parser("ctl", help="control a device by its socket")
    ctl.add_argument("socket")
    ctl.add_argument("words", nargs="+")
    checks = commands.add_parser("check", help="play recordings and compare every answer with the files")
    checks.add_argument("paths", nargs="+", type=Path, metavar="FOLDER", help="a recording, or a file in setups/")
    coverage = commands.add_parser("coverage", help="show the recorded units and contribution wishlist")
    destination = coverage.add_mutually_exclusive_group()
    destination.add_argument("--write", action="store_true", help="regenerate docs/coverage.md")
    destination.add_argument("--check", action="store_true", help="check docs/coverage.md is current")
    coverage.add_argument("--since", metavar="COMMIT",
                          help="with --check, only give a notice if nothing outside fixtures/ and setups/ changed since then")
    comparison = commands.add_parser("compare", help="review new recordings for duplicates and coverage")
    comparison.add_argument("folder", nargs="?", type=Path, help="one recording, or omit to review all changes against --base")
    comparison.add_argument("--base", type=Path, help="fixtures directory to compare against")
    comparison.add_argument("--summary", action="store_true", help="print the Markdown review for all changes against --base")
    comparison.add_argument("--independent", action="store_true", help="reviewer confirms an independent source for this folder")
    fits = commands.add_parser("fit", help="fit the measured OCTO to a recording with reactions")
    fits.add_argument("folder", type=Path, metavar="FOLDER", help="a recording of an OCTO, QUADRO or D5 NEXT")
    fits.add_argument("--write", action="store_true", help="keep the numbers in the folder's fit.json")
    verify = commands.add_parser("verify", help="check the simulator against a Coldplate source tree")
    verify.add_argument("coldplate", type=Path)
    return cli


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        if args.command == "list":
            for key in CATALOG:
                model = profile(key)
                reports = [name for name in ("status", "settings", "names", "save") if model.get(name)]
                print(f"{key:18} 0c70:{model['pid']:04x}  {model['name']:24} {', '.join(reports) or 'identity only'}")
            units = (f"{key}:{firmware}" + (f":{unit}" if unit > 1 else "") for key, firmware, unit in recordings())
            print("\nrecorded  ", " ".join(units), "\nsetups    ", " ".join(names()))
        elif args.command == "verify":
            from .contracts import verify
            print(verify(args.coldplate))
        elif args.command == "coverage":
            from .coverage import run
            return run(args.write, args.check, since=args.since)
        elif args.command == "compare":
            from .compare import compare
            lines, blocked = compare(args.folder, args.base, args.independent, args.summary)
            print("\n".join(lines))
            return int(blocked)
        elif args.command == "check":
            from .check import check, check_setup
            failed = 0
            for path in args.paths:
                try:
                    done = check_setup(path) if path.suffix == ".json" else check(path.resolve())
                    print(f"{path}: no difference;", ", ".join(f"{count} {what}" for what, count in done.items()))
                except ValueError as error:
                    failed += 1
                    print(f"{path}:\n  " + str(error).replace("\n", "\n  "))
            return min(failed, 1)
        elif args.command == "fit":
            from .fit import FILE, dump, fit, text
            found, verdicts = fit(args.folder.resolve())
            print(text(found, verdicts))
            if args.write:
                (args.folder / FILE).write_text(dump(found))
                print(f"written: {args.folder / FILE}")
        elif args.command == "ctl":
            reply = control(args.socket, parse_words(args.words))
            print(json.dumps(reply, indent=2))
            return 0 if reply["ok"] else 1
        else:
            stop = threading.Event()
            for name in (signal.SIGINT, signal.SIGTERM):
                signal.signal(name, lambda *_: stop.set())
            redir = 0 if args.usbredir is None and args.usbip is None else args.usbredir
            with lab(args.directory, args.models, redir, args.usbip, stop, args.setup, args.fitted) as records:
                print(json.dumps(records), flush=True)
                stop.wait()
        return 0
    except (OSError, ValueError) as error:
        print(f"virtual_devices: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
