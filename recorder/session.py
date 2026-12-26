"""One device's stay in the Windows guest: install its software, open its pages, walk them."""

import datetime
import json
import re
import subprocess
import time
import traceback
from types import SimpleNamespace

from . import Stop
from .bridge import Bridge, Source
from .guest import RUNTIMES, Guest, fetch, vm
from .usbfs import Usb
from .walk import SAVE, Gone, Walker, dump_json, words

WIZARD = re.compile(r"#32770 aquasuite.* Setup\b")
SETUP = "Get-Process setup -ErrorAction SilentlyContinue | Stop-Process -Force\nStart-Process C:\\vocto\\setup.exe\n"


def day(text):
    try:
        return datetime.datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        return None


def offers(rows):
    """The versions the maker's setup offers, as (release date, install button)."""
    until = next((day(t["name"]) for n, t in enumerate(words(rows)) if day(t["name"]) and
                  "until" in words(rows)[n - 1]["name"]), None)
    found, date = [], None
    for row in rows:
        if row["type"] == "Text" and day(row["name"]):
            date = day(row["name"])
        if row["type"] == "Button" and row["name"] == "Install" and row["on"] and row.get("box"):
            found.append((date, row["box"]))
    return [f for f in found if not until or not f[0] or f[0] <= until] or found


def middle(box):
    return box[0] + box[2] // 2, box[1] + box[3] // 2


def restarted(screen, say):
    """Connect again after Windows restarted by itself, as it does after the setup. On its way down it may still answer."""
    say("Windows restarts after the setup")
    end = time.monotonic() + 300
    while time.monotonic() < end:
        time.sleep(5)
        try:
            if vm.wait_ssh(60):
                return screen.open()
        except (OSError, RuntimeError, subprocess.SubprocessError):
            pass
    raise Stop("Windows did not come back after the setup. Run this again.")


def set_up(screen, folder, say, minutes=15):
    """Go through the maker's setup. It asks the maker which versions the attached device may use, but only once,
    so start it again when no answer came, such as when Windows was not online yet."""
    script = folder / "setup.ps1"
    script.write_text(SETUP)
    screen.job(script)
    end, again, chosen, wizard, there = time.monotonic() + minutes * 60, time.monotonic() + 60, False, False, None
    while time.monotonic() < end:
        time.sleep(2)
        try:
            rows = screen.dump(True)
        except OSError:
            if not wizard:
                raise
            return restarted(screen, say)
        dialog = next((r for r in rows if r["d"] == 0 and WIZARD.match(f"{r['class']} {r['name']}")), None)
        if dialog:
            wizard = True
            part = [r for r in rows if r["w"] == dialog["w"]]
            forward = next((r for r in part if r["type"] == "Button" and r["id"] == "1" and r["on"] and r.get("box")), None)
            if forward:
                screen.click(*middle(forward["box"]))
            continue
        if wizard:
            if there and time.monotonic() > there + 30:
                return
            if not there and vm.guest("if (-not (Test-Path \"$env:PUBLIC\\Desktop\\aqua*.lnk\") -and -not (Test-Path "
                                      "\"$env:USERPROFILE\\Desktop\\aqua*.lnk\")) { exit 1 }", check=False).returncode == 0:
                there = time.monotonic()
            continue
        if not chosen and (found := offers(rows)):
            say("installing the device software")
            screen.click(*middle(max(found, key=lambda f: f[0] or datetime.date.min)[1]))
            chosen, end = True, time.monotonic() + 2 * minutes * 60
        elif not chosen and time.monotonic() > again:
            say("the maker's setup shows no version to install; starting it again")
            screen.job(script)
            again = time.monotonic() + 60
    screen.picture("setup")
    raise Stop(f"The device software's setup did not finish. Its last screen is {folder / 'setup.png'}. Run this again.")


def opening(bridge):
    """What the software asked when it opened the device, in order and without repeats."""
    found = []
    for _, kind, id_, length in bridge.asked:
        if [kind, id_, length] not in found:
            found.append([kind, id_, length])
    return found


def commands(bridge):
    """Every kind of command or bulk packet the software sent by itself or after a click."""
    found = {}
    for at, kind, id_, data in bridge.events:
        if kind != "report":
            entry = found.setdefault(f"{kind} {id_:#04x} {data[:5].hex()}", {"first": data.hex(), "times": 0, "ms": []})
            entry["times"] += 1
            entry["ms"] = (entry["ms"] + [at])[-8:]
    return found


def ready(screen, folder, say):
    """Open the software and its device pages. Presses the software's own Activate button once."""
    screen.launch()
    walker, activated = None, False
    for attempt in range(40):
        time.sleep(3)
        try:
            rows = screen.dump(True)
        except OSError:
            restarted(screen, say)
            screen.launch()
            continue
        extra = [r for r in rows if r["d"] == 0 and r["class"] == "#32770"]
        if extra:
            screen.press("esc")
            continue
        if not any(r["id"] == "myPage" and r["type"] == "Window" for r in screen.dump()):
            continue
        screen.ask("front")
        walker = walker or Walker(screen, None, say)
        try:
            walker.look()
            if walker.dialog():
                walker.dismiss()
            name, pages = walker.open()
        except Gone:
            continue
        if pages:
            return name, pages
        button = next((t for t in words(walker.rows) if t["name"].strip().lower() == "activate"), None)
        if button and not activated:
            say("the software activates the device online")
            screen.click(*middle(button["box"]))
            activated = True
            time.sleep(8)
    screen.picture("locked")
    return "", []


def record(found, folder, say):
    """Install, open and walk one device. Writes walk.json, and walk.done when it is whole."""
    fetch(say, RUNTIMES)
    vm.revert(SimpleNamespace(name="clean"))
    with Usb(found) as usb:
        stay(Source(usb), found.name, folder, say)


def stay(source, model, folder, say):
    bridge = Bridge(source)
    bridge.run()
    try:
        with Guest(folder, say, online=True) as guest:
            guest.add_runtimes()
            guest.attach(bridge)
            screen = guest.screen.open()
            time.sleep(8)
            set_up(screen, folder, say)
            name, pages = ready(screen, folder, say)
            answering(bridge)
            if not pages:
                raise Stop(f"The software does not show the pages of {model}, see {folder / 'locked.png'}.\n"
                           "Please say so on the issue. The recording without pages helps too: "
                           "python3 -m recorder pack")
            walk(screen, bridge, folder, pages, say)
    finally:
        bridge.close()


def walk(screen, bridge, folder, pages, say):
    def save(result):
        part = folder / "walk.tmp"
        part.write_text(dump_json(result))
        part.replace(folder / "walk.json")

    def note(text):
        with open(folder / "walk.log", "a") as log:
            print(time.strftime("%H:%M:%S"), text, file=log)

    walker = Walker(screen, bridge, note, save)
    result, left = walker.result, []
    if (folder / "walk.json").is_file():
        result.update(earlier(json.loads((folder / "walk.json").read_text())))
    version = next((r["name"] for r in screen.dump() if r["id"] == "PART_VersionInfo"), "")
    result.update(software=version.replace("Version", "").strip(), opening=opening(bridge))
    for page in pages:
        if page in result["done"]:
            continue
        second = page in result["failed"]
        result["failed"] = [p for p in result["failed"] if p != page]
        for attempt in range(3):
            try:
                used = walker.walk(page, again=attempt > 0)
                say(f"page {page}: {used} controls used")
                break
            except Exception as error:
                what = f"{type(error).__name__} {error}"
                note(traceback.format_exc())
                say(f"page {page}: {what}; " + ("trying again" if attempt < 2 else "left unfinished"))
                result["problems"].append([page, what])
                answering(bridge)
                recover(walker)
        else:
            result["failed"].append(page)
            if not second:
                left.append(page)
                save(result)
                continue
        answering(bridge)
        result["done"].append(page)
        save(result)
    saves = {kind for _, kind, id_, data in bridge.events if kind != "report" and data[:5] == SAVE}
    result["save_kind"] = next(iter(saves & {"output", "feature"}), result.get("save_kind"))
    result["commands"] = commands(bridge) | result.get("commands", {})
    save(result)
    answering(bridge)
    if left:
        raise Stop(f"These pages were left unfinished: {', '.join(left)}. Run this again to try them once more.")
    (folder / "walk.done").write_text("")


def answering(bridge):
    if bridge.errors:
        raise Stop(f"{bridge.errors[0]}. Check the device's USB cable, then run this again.")


def earlier(result):
    """What an interrupted walk has of the pages it finished."""
    done = result["done"]
    return result | {"pages": [p for p in result["pages"] if p["name"] in done],
                     "controls": [c for c in result["controls"] if c["page"] in done],
                     "dialogs": [d for d in result["dialogs"] if d["name"].partition(": ")[0] in done],
                     "skipped": [s for s in result["skipped"] if s[0] in done]}


def recover(walker):
    """Bring the software back after a crash or a dialog that stays."""
    screen = walker.screen
    try:
        vm.guest("Get-Process aqua* | Where-Object SessionId -ne 0 | Stop-Process -Force", check=False)
        time.sleep(2)
        if not screen.sock:
            screen.open()
        screen.launch()
        for _ in range(20):
            time.sleep(3)
            try:
                screen.ask("front")
                walker.look()
                walker.open()
                return
            except (Gone, RuntimeError, ConnectionError):
                if not screen.sock:
                    screen.open()
    except (OSError, RuntimeError, subprocess.SubprocessError):
        pass
    raise Stop("The software in the Windows guest does not come back. Run this again; it goes on with the next page.")
