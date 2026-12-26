"""One command records your Aqua Computer devices. Run it again after every stop: it goes on where it was.

  python3 -m recorder            do the next steps, until a person is needed or all is done
  python3 -m recorder --no-vm    read the devices only, about two minutes each, without Windows and its pages
  python3 -m recorder status     where it stands, in a few lines
  python3 -m recorder look       save the guest's screen as local/recorder/screen.png
  python3 -m recorder click X Y  click there (with the guest running)
  python3 -m recorder pack       write the public files again, with --hide TEXT to mask a name
  python3 -m recorder send       open the pull request with your GitHub login, after you looked at the files
  python3 -m recorder stop       stop the guest

It never writes to a device. Changes made in the Windows software stay in the recorder.
"""

import argparse
import fcntl
import hashlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from virtual_devices import compare, coverage, recorded as playback
from . import LOCAL, ROOT, Stop
from .mask import Mask
from .pack import Raw, check, leaks, merged, pack, picture, texts
from .read import read
from .usbfs import Usb, find

UPSTREAM = "sknowledge1/virtual_devices"
STATE = LOCAL / "state.json"
LOG = LOCAL / "log.txt"
TERMS = """Before it starts, please agree to these points. Then run: python3 -m recorder --agree

- It downloads about 8 GB and needs 45 GB of disk space, 6 GB of free memory and one to three hours.
- Windows 11 Enterprise Evaluation comes from Microsoft, and the device software from its maker.
  You accept their terms by using them. Both run only inside a virtual machine.
- The device software registers your devices with its maker online, as on any Windows PC.
- Each device is lent to the virtual machine for a while. Your pump and fans keep their settings,
  but Linux programs cannot reach that device meanwhile. Stop fan programs that need it.
  A fan that follows a software sensor runs at its fallback power until the device is back.
- Nothing is uploaded. You decide about the pull request at the end."""
READ_TERMS = """Before it starts, please agree to these points. Then run: python3 -m recorder --no-vm --agree

- It reads each device for about two minutes. Nothing is written to a device.
- Meanwhile Linux programs cannot reach that device. Your pump and fans keep their settings.
  Stop fan programs that need it. A fan that follows a software sensor may run at its fallback
  power until the device is back.
- Nothing is uploaded. You decide about the pull request at the end."""


def say(text):
    line = f"{time.strftime('%H:%M')} {text}"
    print(line, flush=True)
    with LOG.open("a") as log:
        log.write(line + "\n")


def trace():
    with (LOCAL / "errors.txt").open("a") as log:
        traceback.print_exc(file=log)


def load():
    return json.loads(STATE.read_text()) if STATE.is_file() else {}


def keep(state):
    part = STATE.with_suffix(".tmp")
    part.write_text(json.dumps(state, indent=2) + "\n")
    part.replace(STATE)


def folder(found):
    """Resume from the private USB string, including older folders. Never hash a unit serial."""
    prefix = f"{found.product:04x}-"
    if not found.serial:
        # Preserve the existing port-based fallback for a device without a serial.
        return LOCAL / (prefix + hashlib.sha256(found.path.name.encode()).hexdigest()[:8])
    for path in sorted(LOCAL.glob(prefix + "*/read.json")):
        try:
            index = (path.parent / "usb-descriptors.bin").read_bytes()[16]
            if index:
                serial = (path.parent / f"string{index}.bin").read_bytes()[2:].decode("utf-16-le")
                if serial == found.serial:
                    return path.parent
        except (OSError, IndexError, UnicodeError):
            continue
    return LOCAL / (prefix + secrets.token_hex(8))


def devices():
    found = find()
    if not found:
        raise Stop("No Aqua Computer device is connected by USB.")
    locked = [str(d.node) for d in found if not d.writable]
    if locked:
        raise Stop("This computer's user may not open the devices yet. Run this once, then run the recorder again:\n\n"
                   f"  sudo chown {os.getuid()} {' '.join(locked)}\n\nIt lasts until a device is replugged or the PC restarts.")
    return found


def recorded():
    """The private folders of the last run, or all of a run that ended early."""
    found = [Path(f) for f in load().get("folders", ())] or [path.parent for path in sorted(LOCAL.glob("*/read.json"))]
    if not found:
        raise Stop("There is no recording yet. Run: python3 -m recorder")
    return found


def reading(connected):
    """Read every device that has no recording yet. A device that fails does not hold up the others."""
    from .bridge import Source
    found, reasons = {}, []
    for device in connected:
        try:
            place = folder(device)
            if not (place / "read.json").is_file():
                say(f"reading {device.name}, two minutes")
                with Usb(device) as usb:
                    read(Source(usb), device, place)
            found[device] = place
        except Exception as error:
            if not isinstance(error, Stop):
                trace()
            say(f"going on without {device.name}: {error}")
            reasons.append(f"{device.name}: {error}")
    if not found:
        raise Stop("\n\n".join(reasons))
    return found, reasons


def walking(found):
    """Lend each device to the Windows guest. Returns the devices that are done, and why others are not."""
    from . import guest
    from .session import record
    if guest.free_mb() < guest.MEMORY_MB + 700 and not guest.vm.running():
        raise Stop("Close some programs: the Windows guest needs 6 GB of free memory.")
    if not guest.done("clean"):
        guest.fetch(say)
        guest.install(say)
    walked, done, reasons = set(), [], []
    for device, place in found.items():
        try:
            raw = Raw(place)
            version = raw.key, raw.firmware()[0]
            if version in walked:
                say(f"a second {device.name} with the same firmware needs no walk")
            else:
                walked.add(version)
                if not (place / "walk.done").is_file():
                    record(device, place, say)
            done.append(device)
        except (Stop, RuntimeError, OSError, ValueError, subprocess.SubprocessError) as error:
            reason = str(error)
            if not isinstance(error, (Stop, ValueError)):
                trace()
                reason = "the connection to the Windows guest broke. Run this again."
            say(f"{device.name} is not done: {reason}")
            reasons.append(f"{device.name}: {reason}")
    return done, reasons


def run(args):
    state = load()
    agreed = "agreed_read" if args.no_vm else "agreed"
    if args.agree:
        state[agreed] = True
        keep(state)
    if not state.get(agreed) and not state.get("agreed"):
        raise Stop(READ_TERMS if args.no_vm else TERMS)
    if not args.no_vm:
        from . import guest
        if needs := guest.missing():
            raise Stop("Please install or arrange first:\n- " + "\n- ".join(needs))
    connected = devices()
    found, reasons = reading(connected)
    done, more = (found, []) if args.no_vm else walking(found)
    reasons += more
    keep(load() | {"serials": [d.serial for d in connected if d.serial]})
    try:
        if done:
            finish([found[d] for d in done], args.hide)
    finally:
        keep(load() | {"folders": [str(place) for place in found.values()]})
    if reasons:
        raise Stop("\n\n".join(reasons))


def all_serials(raws):
    """The serial numbers of every connected device: first the recorded ones in the order of the run."""
    found = [raw.serial for raw in raws]
    for text in load().get("serials", ()):
        halves = text.split("-")
        if all(half.isdecimal() and int(half) <= 0xFFFF for half in halves) and len(halves) < 3:
            serial = "-".join(f"{int(half):05}" for half in halves).removesuffix("-00000")
            if serial not in found:
                found.append(serial)
    return found


def proposal(folders, body):
    about = [json.loads((m / "device.json").read_text()) for m in folders]
    title = "Devices: recordings of " + ", ".join(f"{coverage.title(playback.identity(d)[0])} {d['firmware']}" for d in about)
    body.write_text(
        "Recorded from real devices with `python3 -m recorder`. The devices were only read.\n\n"
        + "\n".join(f"- `{m.relative_to(ROOT)}`: see its README" for m in folders)
        + "\n\nSerial numbers and names read from the devices are replaced. A name shown on a page of the Windows software can remain.\n"
        + "The recorder played every file back before this pull request.\n"
        + "The coverage catalogue is generated from the public files in this commit.\n")
    return title


def finish(folders, hide=()):
    """Write the public files. Names hidden once stay hidden."""
    hide = sorted({*load().get("hide", []), *hide})
    keep(load() | {"hide": hide, "folders": [str(f) for f in folders], "made": {}})
    raws, made, reasons = [], {}, []

    def each(items, step):
        for place in items:
            try:
                step(place)
            except Exception as error:
                if not isinstance(error, ValueError):
                    trace()
                say(f"{place.name} has no public folder: {error}")
                reasons.append(f"{place}: {error}")

    each(folders, lambda place: raws.append(Raw(place)))
    serials = all_serials(raws)

    def write(place):
        target = pack(place, ROOT / "fixtures", hide, serials=serials)
        checked = check(target)
        made[str(place)] = target
        say(f"{target.relative_to(ROOT)}: {checked.get('status reports', 0)} status reports and {checked.get('writes', 0)} writes play back")

    each([raw.folder for raw in raws], write)
    if not made:
        raise Stop("\n\n".join(reasons))
    title = proposal(made.values(), LOCAL / "pull-request.md")
    (LOCAL / "names.txt").write_text("\n".join(sorted({text for m in made.values() for text in texts(m)})) + "\n")
    keep(load() | {"title": title, "serials": serials, "made": {raw: str(m.relative_to(ROOT)) for raw, m in made.items()}})
    peers = compare.catalogue(ROOT / "fixtures")
    batch = [peers.pop(folder.name) for folder in made.values()]
    for item in batch:
        if merged(ROOT / "fixtures", item.folder.name):
            # The packer only adds missing pages to a tracked folder from this retained run.
            print(f"{item.folder.name} — SUPPLEMENT — adding pages from this recording")
        else:
            result = compare.review(item, peers.values())
            print(f"{result.name} — {result.action} — {result.reason}")
        peers[item.folder.name] = item
    print(f"""
Ready. Nothing is public yet. Look at these first:
  {LOCAL / 'names.txt'}   texts still in text fields, feature reports and the first reading of each status report. Look for names in the other files too
  {' '.join(str(m.relative_to(ROOT)) for m in made.values())}

Hide a text:            python3 -m recorder pack --hide "that text"
Open the pull request:  python3 -m recorder send
Send a selection:       python3 -m recorder send --only FOLDER [FOLDER ...]""")
    if reasons:
        raise Stop("\n\n".join(reasons))


def stage_catalogue(do, own):
    """Use the private submission index, leaving the owner's files and normal index alone."""
    with tempfile.TemporaryDirectory(dir=LOCAL) as directory:
        root = Path(directory) / "staged"
        do("git", "checkout-index", "--all", f"--prefix={root}/", **own)
        preview = Path(directory) / "catalogue.md"
        preview.write_bytes(coverage.generate(root / "fixtures").encode())
        blob = do("git", "hash-object", "-w", str(preview), **own)
        do("git", "update-index", "--add", "--cacheinfo", "100644", blob, "docs/coverage.md", **own)


def send(only=None):
    """Open the pull request from the person's own GitHub account."""
    state = load()
    if not isinstance(state.get("made"), dict) or not state["made"]:
        raise Stop("There is nothing to send yet. Run: python3 -m recorder, or python3 -m recorder pack")
    if not shutil.which("gh") or subprocess.run(["gh", "auth", "status"], capture_output=True).returncode:
        raise Stop("Install GitHub's `gh` and log in with `gh auth login`. Then run this again.")
    selected = set(only or ())
    made = [path for path in state["made"].values() if not selected or Path(path).name in selected]
    if selected - {Path(path).name for path in made}:
        raise Stop("Use only folder names from this recording, for example --only highflow-1017-2")
    for raw, path in state["made"].items():
        if path not in made:
            continue
        recording = Raw(Path(raw))
        if found := picture(recording, ROOT, path):
            raise Stop(f"{found} is a picture of the display and stays private. Make the folder again: python3 -m recorder pack")
        leaks(ROOT / path, Mask(state["serials"], state["serials"].index(recording.serial) + 1, state["hide"]))
        check(ROOT / path)
    title, body = state["title"], LOCAL / "pull-request.md"
    if selected:
        body = LOCAL / "selection.md"
        title = proposal([ROOT / path for path in made], body)
    branch = "devices/" + "-".join(Path(path).name for path in made)

    def do(*command, **more):
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, env=os.environ | more)
        if done.returncode:
            raise Stop(f"{' '.join(command[:3])} failed:\n{done.stderr.strip() or done.stdout.strip()}")
        return done.stdout.strip()

    user = json.loads(do("gh", "api", "user"))
    login, own = user["login"], {"GIT_INDEX_FILE": str(LOCAL / "index")}
    for who in ("AUTHOR", "COMMITTER"):
        own |= {f"GIT_{who}_NAME": login, f"GIT_{who}_EMAIL": f"{user['id']}+{login}@users.noreply.github.com"}
    do("git", "read-tree", "HEAD", **own)
    do("git", "add", "--", *made, **own)
    stage_catalogue(do, own)
    commit = do("git", "commit-tree", do("git", "write-tree", **own), "-p", "HEAD", "-m", title, **own)
    do("gh", "repo", "fork", UPSTREAM, "--clone=false")
    do("git", "-c", "credential.helper=", "-c", "credential.helper=!gh auth git-credential", "push", "--force",
       f"https://github.com/{login}/{UPSTREAM.partition('/')[2]}.git", f"{commit}:refs/heads/{branch}")
    open_ = json.loads(do("gh", "pr", "list", "--repo", UPSTREAM, "--head", branch, "--author", login, "--json", "url"))
    print(open_[0]["url"] if open_ else
          do("gh", "pr", "create", "--repo", UPSTREAM, "--head", f"{login}:{branch}", "--title", title,
             "--body-file", str(body)))


def status(_):
    state = load()
    lines = LOG.read_text().splitlines()[-4:] if LOG.is_file() else ["not started"]
    print("\n".join(lines))
    if state.get("stopped"):
        print("\nWaiting for a person:\n" + state["stopped"])


def taken(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def stop():
    """Let a running recorder unplug the device and shut Windows down, or stop a guest left over."""
    from .guest import left_over
    with (LOCAL / ".lock").open("a+") as lock:
        if not taken(lock):
            lock.seek(0)
            os.kill(int(lock.read()), signal.SIGTERM)
            print("stopping, up to four minutes")
            fcntl.flock(lock, fcntl.LOCK_EX)
        if vm := left_over():
            vm.stop(None)
    print("stopped; run the recorder again to go on")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python3 -m recorder", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--agree", action="store_true", help="agree to the points it lists at the first run")
    parser.add_argument("--no-vm", action="store_true", help="read the devices only, without Windows and the pages of its software")
    parser.add_argument("--hide", action="append", default=[], metavar="TEXT", help="mask a text in the public files")
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("send").add_argument("--only", nargs="+", metavar="FOLDER", help="send just these recording folders")
    for name in ("status", "look", "stop"):
        commands.add_parser(name)
    commands.add_parser("pack").add_argument("--hide", action="append", default=[], metavar="TEXT")
    clicks = commands.add_parser("click")
    clicks.add_argument("x", type=int)
    clicks.add_argument("y", type=int)
    args = parser.parse_args(argv)
    os.umask(0o077)
    LOCAL.mkdir(parents=True, exist_ok=True)
    if args.command == "status":
        return status(args)
    if args.command == "stop":
        return stop()
    if args.command in ("look", "click"):
        from .guest import vm
        if args.command == "look":
            vm.shot_file(LOCAL / "screen.png")
            print(LOCAL / "screen.png")
        else:
            vm.click(argparse.Namespace(x=args.x, y=args.y, right=False, double=False))
        return None
    with (LOCAL / ".lock").open("a+") as lock:
        if not taken(lock):
            print("The recorder is already running. See: python3 -m recorder status")
            return 1
        lock.truncate(0)
        print(os.getpid(), file=lock, flush=True)
        for name in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(name, lambda *_: sys.exit(130))
        keep(load() | {"stopped": ""})
        try:
            if args.command == "send":
                send(args.only)
            elif args.command == "pack":
                finish(recorded(), args.hide)
            else:
                run(args)
        except (Stop, OSError, ValueError, SystemExit, subprocess.SubprocessError) as reason:
            if isinstance(reason, SystemExit) and not isinstance(reason.code, str):
                raise
            if not isinstance(reason, Stop):
                trace()
            keep(load() | {"stopped": str(reason)})
            print(f"\n{reason}")
            return 3
        except KeyboardInterrupt:
            print("stopped; run it again to go on")
            return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
