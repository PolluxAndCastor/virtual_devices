"""Turns private recordings into the folders a pull request may carry, and checks them.

`mask.py` takes out the serial numbers, names and private words. Checksums are made valid again afterwards.
"""

import getpass
import json
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

from virtual_devices import recorded
from virtual_devices.check import check
from virtual_devices.families import FEATURE, NAME, NAMES, OUTPUT, PICTURES, family, model_of
from .mask import HEX, Mask, Place, readable, stops
from .walk import dump_json

UNREAD = "its serial number is not in a form the recorder can replace; report this without the number"
USUAL = re.compile(r"(?:[\d\W_]|fans?|pumps?|sensors?|soft|software|virtual|flow|leds?|controller|output|input|strip|name|profile|preset"
                   r"|temp|temperature|water|air|power|channel|curve|target|value|speed|heat|two|point)*", re.I)


WALKED = "pages.jsonl", "settings.jsonl", "session.json"


def lines(items):
    return "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in items)


def runs(old, new):
    """Changed byte runs [offset, new] between two status reports."""
    found, n = [], 0
    while n < len(new):
        if old[n] == new[n]:
            n += 1
            continue
        end = n + 1
        while end < len(new) and old[end:end + 2] != new[end:end + 2]:
            end += 1
        found.append([n, new[n:end].hex()])
        n = end
    return found


class Raw:
    """A private folder as `read.py` wrote it."""

    def __init__(self, folder):
        self.folder, self.about = folder, json.loads((folder / "read.json").read_text())
        self.walk = json.loads((folder / "walk.json").read_text()) if (folder / "walk.json").is_file() else {}
        self.inputs = [(at, bytes.fromhex(data)) for at, data in map(json.loads, (folder / "input.jsonl").read_text().splitlines())]
        self.maps = {int(n): {(kind, id_): size for kind, id_, size in got} for n, got in self.about["reports"].items()}
        every = [data for _, data in self.inputs]
        self.key = model_of(self.about["product"], self.about["name"], every[0] if every else b"")
        if self.key is None:
            raise ValueError(f"{self.about['name']} is a model this repository does not know yet; please say so on the issue")
        self.known = family(self.key)
        self.interface = self.about.get("interface", next((n for n, got in self.maps.items() if self.known.status in got), 1))
        self.stream = [(at, data) for at, data in self.inputs if data[0] == self.known.status[1]]
        if not self.stream:
            raise ValueError("no status report was recorded")
        self.index = (folder / "usb-descriptors.bin").read_bytes()[16]
        self.serial = self._serial()

    def _serial(self):
        """The USB serial number as five digits, or two times five. Without a USB string the status has it."""
        path, two = self.folder / f"string{self.index}.bin", self.known.serial_size == 4
        if self.index and path.is_file():
            text = path.read_bytes()[2:].decode("utf-16-le")
            found = re.fullmatch(r"(\d{1,5})-(\d{5})" if two else r"(\d{1,5})(?:-0+)?", text)
            if not found or any(int(half) > 0xFFFF for half in found.groups()):
                raise ValueError(UNREAD)
            return "-".join(f"{int(half):05}" for half in found.groups())
        first, at = self.stream[0][1], self.known.serial
        return "-".join(f"{int.from_bytes(first[n:n + 2], self.known.byteorder):05}" for n in range(at, at + self.known.serial_size, 2))

    def firmware(self):
        """The firmware the software shows, else the word where the model keeps it. With its place in the status."""
        first, at, order = self.stream[0][1], self.known.firmware, self.known.byteorder
        word = 0 if at is None else int.from_bytes(first[at:at + 2], order)
        for page in self.walk.get("pages", []):
            rows = [r for r in page["rows"] if r[0] == "text"]
            for row in rows:
                if row[1] == "Firmware":
                    near = [r for r in rows if abs(r[3] - row[3]) < 10 and r[2] > row[2] and r[1].isdigit()]
                    if near:
                        shown = int(min(near, key=lambda r: r[2])[1])
                        return shown, at if shown == word else next(
                            (n for n in range(len(first) - 1) if int.from_bytes(first[n:n + 2], order) == shown), None)
        return word, at

    def places(self):
        """Where the status carries the serial number and the device key."""
        found = [Place("serial", self.known.serial, self.known.serial_size, self.known.byteorder)]
        return found + ([Place("key", *self.known.key)] if self.known.key else [])


def merged(root, path):
    """Whether a file or folder is part of the repository already. A download without git has no such record."""
    if not shutil.which("git"):
        return False
    found = subprocess.run(["git", "-C", root, "ls-tree", "HEAD", "--", path], capture_output=True, text=True)
    return found.returncode == 0 and bool(found.stdout.strip())


def picture(raw, root, path):
    """The display picture in a folder made for sending, or None. Files the repository has already do not count."""
    names = (f"{path}/feature-{id_:02x}.bin" for id_ in raw.known.pictures)
    return next((name for name in names if (root / name).is_file() and not public(root, name)), None)


def public(root, path):
    """Whether a file is in the repository with these bytes."""
    found = subprocess.run(["git", "-C", root, "show", f"HEAD:{path}"], capture_output=True)
    return found.returncode == 0 and found.stdout == (root / path).read_bytes()


def target_of(raw, root, key, firmware):
    """The public folder and unit number: the one made from this raw folder before, else the first number that is free."""
    for made in (raw / "public").glob("*"):
        mine = next(name for name in ("status.jsonl", "device.json") if (made / name).is_file())
        if (root / made.name / mine).is_file() and (root / made.name / mine).read_bytes() == (made / mine).read_bytes():
            return root / made.name, recorded.about(made).get("unit", 1)
    unit = 1
    while (root / recorded.folder_name(key, firmware, unit)).exists():
        unit += 1
    return root / recorded.folder_name(key, firmware, unit), unit


def pack(folder, target_root, hide=(), today=None, serials=None):
    """Write `fixtures/<model>-<firmware>/`, or with the next free unit number behind it, and return its path.

    A folder of this unit that is part of the repository keeps its files. Only the pages are added if it has none.
    `serials` are those of all connected devices. The files are made and checked in the private folder first."""
    raw = Raw(folder)
    serials = serials or [raw.serial]
    mask = Mask(serials, serials.index(raw.serial) + 1, hide)
    firmware, firmware_at = raw.firmware()
    target, unit = target_of(folder, target_root, raw.key, firmware)
    build = folder / "public.new" / target.name
    shutil.rmtree(build.parent, ignore_errors=True)
    build.mkdir(parents=True)

    changed, missing = [], list(raw.about.get("missing", ()))
    missing += [{"what": f"feature 0x{id_:02x}", "why": f"not readable: {why}"} for id_, why in raw.about.get("refused", ())]

    def kept(kind, id_, found):
        made, places, why = found
        changed.extend({"report": [kind, id_], "offset": at, "length": size, "why": what} for at, size, what in places)
        if made is None:
            missing.append({"what": f"{'feature' if kind == FEATURE else 'status'} 0x{id_:02x}", "why": why})
        return made

    masked, status_kind = {}, raw.known.status[0]
    for id_ in sorted({data[0] for _, data in raw.inputs}):
        own = [data for _, data in raw.inputs if data[0] == id_]
        made = kept(status_kind, id_, mask.reports(own, raw.places() if id_ == raw.known.status[1] else (), True))
        if made:
            masked[id_] = iter(made)
    out, last = [], {}
    for at, data in raw.inputs:
        if data[0] in masked:
            id_, data = data[0], next(masked[data[0]])
            what = runs(last[id_], data) if len(last.get(id_, b"")) == len(data) else data.hex()
            out.append([at, what] if id_ == raw.known.status[1] else [at, what, id_])
            last[id_] = data
    if out:
        (build / "status.jsonl").write_text(lines(out))

    features = {}
    for path in sorted(folder.glob("*.bin")):
        data = path.read_bytes()
        if path.name.startswith("feature"):
            id_ = int(path.stem[-2:], 16)
            if found := feature(raw, id_, data, mask, kept, missing):
                features[id_] = found
                (build / path.name).write_bytes(found)
        else:
            (build / path.name).write_bytes(mask.usb_serial(data) if path.stem == f"string{raw.index}" and raw.index else mask.file(data))

    listed = raw.maps[raw.interface]
    save_id = raw.known.save[1][0] if raw.known.save else 2
    device = recorded.completed({
        "format": 2, "name": raw.about["name"], "product": raw.about["product"], "model": raw.key, "firmware": firmware, "unit": unit,
        "interface": raw.interface, "reports": raw.about["reports"], "firmware_offset": firmware_at, "serial_offset": raw.known.serial,
        "save_kind": raw.walk.get("save_kind") or ("output" if (OUTPUT, save_id) in listed else "feature"),
        "software": raw.walk.get("software", ""), "recorded": today or time.strftime("%Y-%m-%d"),
        "statuses": sum(len(line) == 2 for line in out), "changed": changed, "missing": missing, "made_with": "recorder linux",
    }, raw.stream, features)
    (build / "device.json").write_text(dump_json(device))
    if raw.walk:
        if raw.known.names not in features:
            for number, text in enumerate(dict.fromkeys(shown(raw.walk)), 1):
                learn(mask, text, number)
        cover(raw.walk, folder, build)
        write_walk(build, mask.value(raw.walk))
    (build / "README.md").write_text(readme(device, mask.value(raw.walk), mask.number))
    leaks(build, mask)
    check(build)
    if merged(target_root, target.name):
        new = [name for name in WALKED if (build / name).is_file() and not merged(target_root, f"{target.name}/{name}")]
        if not new:
            raise ValueError(f"{target} already holds this recording and is part of the repository")
        for name in new:
            shutil.copy(build / name, target / name)
        return target
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(build, target)
    shutil.rmtree(folder / "public", ignore_errors=True)
    build.parent.rename(folder / "public")
    return target


def feature(raw, id_, data, mask, kept, missing):
    """One feature report without private bytes, or None if it is left out. Notes the names, so that pages lose them too."""
    places = ()
    if id_ in raw.known.pictures:
        missing.append({"what": f"feature 0x{id_:02x}", "why": "picture"})
        return None
    if id_ == raw.known.names:
        if len(data) not in NAMES:
            missing.append({"what": f"feature 0x{id_:02x}", "why": "names in an unknown layout"})
            return None
        offset, count = NAMES[len(data)]
        places = [Place("name", offset, NAME, count=count)]
        if len(data) in PICTURES:
            places.append(Place("picture", *PICTURES[len(data)]))
        for number in range(count):
            slot = data[offset + number * NAME:offset + (number + 1) * NAME].partition(b"\0")[0]
            for code in ("utf-8", "iso-8859-15"):
                learn(mask, slot.decode(code, "ignore"), number + 1)
    made = kept(FEATURE, id_, mask.reports([data], places))
    return made and made[0]


def learn(mask, text, number):
    """Pages lose this name, unless it is a usual word. The software shows some of its texts with single spaces only."""
    for form in (text.strip(), " ".join(text.split())):
        if form and not USUAL.fullmatch(form):
            mask.names.setdefault(form, f"Name{number}")


def shown(walk):
    """The names in the pages of a device without a known names report: what their lists hold, and the fields called Name."""
    controls = walk["controls"] + [c for d in walk["dialogs"] for c in d["controls"]]
    return [row[1] for page in walk["pages"] for row in page["rows"] if row[0] == "item"] + \
           [c["from"] for c in controls if (c["kind"], c.get("label")) == ("text", "Name") and c.get("from")]


def cover(walk, raw, folder):
    """Changed bytes may hold a part of a hidden name. Take the device's own bytes from the masked reports."""
    own = {}
    for path in raw.glob("feature-*.bin"):
        if (folder / path.name).is_file():
            own[str(int(path.stem[-2:], 16))] = path.read_bytes(), (folder / path.name).read_bytes()
    controls = walk["controls"] + [c for d in walk["dialogs"] for c in d["controls"]]
    for changes in [s.get("bytes", {}) for c in controls for s in c.get("steps", [])] + [walk.get("corrections") or {}]:
        for id_ in changes.keys() - own.keys():
            del changes[id_]
        for id_, runs_ in changes.items():
            real, masked = own[id_]
            for run in runs_:
                for side in (1, 2):
                    end = run[0] + len(run[side]) // 2
                    if real[run[0]:end].hex() == run[side]:
                        run[side] = masked[run[0]:end].hex()


def write_walk(folder, walk):
    pages = [({"page": p["name"], "of": p.get("of"), "after": p.get("after")}, p["rows"]) for p in walk["pages"]] + \
            [({"dialog": d["name"]}, d["outline"]) for d in walk["dialogs"]]
    (folder / "pages.jsonl").write_text(lines(line for head, rows in pages for line in
                                              ({k: v for k, v in head.items() if v}, *rows)))
    rows = walk["controls"] + [{"page": "dialog " + d["name"], **c} for d in walk["dialogs"] for c in d["controls"]]
    (folder / "settings.jsonl").write_text(lines(rows))
    (folder / "session.json").write_text(dump_json({k: walk.get(k) for k in ("opening", "commands", "corrections", "skipped")}))


def readme(device, walk, number):
    rows = [("`device.json`", "Model, firmware, unit, report sizes and places, and what was replaced or left out"),
            ("`usb-descriptors.bin`, `hid-report-descriptor-*.bin`, `string*.bin`, `bos.bin`, `msos20.bin`",
             "What the device told the USB host"),
            ("`feature-*.bin`", "Its settings, names and other feature reports, with the replacements that `device.json` lists"),
            ("`status.jsonl`", f"{device['statuses']} status reports: the first whole, then the bytes that changed")]
    pages = ""
    if walk:
        rows += [("`pages.jsonl`", "The Windows software's pages and dialogs. A line `{\"page\": …}` starts a layout: `of` is the entry "
                                   "chosen in its list, `after` the button pressed before. Then one line per thing: kind, text, x, y, "
                                   "width, height, state"),
                 ("`settings.jsonl`", "What each control does: the bytes it changed, its limits, what it shows or hides"),
                 ("`session.json`", "What the software asked when it opened the device, commands it sent, controls left alone")]
        controls = walk["controls"]
        wrote, failed = (sum(map(bool, found)) for found in (
            (any(s.get("bytes") for s in c.get("steps", [])) for c in controls), (c.get("failed") for c in controls)))
        pages = f"""
Pages: {", ".join(dict.fromkeys(p["name"] for p in walk["pages"])) or "none"}. Controls used: {len(controls)}, of which {wrote} changed the settings or names. Failed: {failed}.
Pages left unfinished: {", ".join(walk.get("failed", [])) or "none"}.
Windows software: {device["software"] or "unknown version"}.

The writes in `settings.jsonl` went to a copy in the recorder. How the device reacts to them is **open**.
"""
    table = "\n".join(f"| {name} | {what} |" for name, what in rows)
    gaps = "".join(f"- {gap['what']}: {gap['why']}\n" for gap in device["missing"])
    gaps = gaps and "\nNot in this folder:\n\n" + gaps
    unit = f", unit {device['unit']}" if device["unit"] > 1 else ""
    return f"""# {device['name']}, firmware {device['firmware']}{unit}

**Seen** on a real device on {device['recorded']}, recorded with `python3 -m recorder`.
The serial number is replaced by `{number}`. Names the device stores for fans, sensors and profiles are replaced by `Name1` and so on.
A name shown on a page of the Windows software can remain.

| File | What it holds |
|---|---|
{table}
{pages}{gaps}"""


def typed(folder):
    """Texts typed by the owner in the software's text fields."""
    found = set()
    for name in ("settings.jsonl", "pages.jsonl"):
        for line in (folder / name).read_text().splitlines() if (folder / name).is_file() else ():
            entry = json.loads(line)
            if isinstance(entry, dict):
                found.add(entry.get("kind") == "text" and entry.get("from"))
            elif entry[0] == "text" and isinstance(entry[-1], dict):
                found.add(entry[-1].get("value"))
    return set(filter(None, found))


def texts(folder):
    """Every text a reader of the folder could find: what the owner typed, and what looks like text in the reports."""
    reports = [*recorded.features(folder).values(), *first_reports(folder).values()]
    return sorted(typed(folder).union(*map(readable, reports)))


def first_reports(folder):
    found = {}
    for _, id_, data in recorded.inputs(folder):
        found.setdefault(id_, data)
    return found


def leaks(folder, mask):
    """Refuse to go on if a real serial number, a hidden word, a mail address or this computer's names are still in a file.

    The software's own texts come from the guest, so this computer's names are looked for in the device's bytes and in
    what its owner typed."""
    own = getpass.getuser(), socket.gethostname().partition(".")[0], str(Path.home())

    def refuse(where, data, private=()):
        if mask.find(data):
            raise ValueError(f"a private value is still in {where}; report this without the value")
        if found := stops(data, private):
            raise ValueError(f'{where} holds "{found}". Hide it: python3 -m recorder pack --hide "{found}"')

    for path in folder.iterdir():
        data = path.read_bytes()
        refuse(path.name, data, own if path.suffix == ".bin" else ())
        for found in HEX.findall(data.decode("latin-1")):
            refuse(path.name, bytes.fromhex(found))
    for data in first_reports(folder).values():
        refuse("status.jsonl", data, own)
    for _, _, data in recorded.inputs(folder):
        if mask.find(data):
            raise ValueError("a private value is still in status.jsonl; report this without the value")
    refuse("a text field", "\n".join(typed(folder)).encode(), own)
