"""Walks a device's pages in the Windows software and notes what every control does.

Each control is used once: a number goes one step up and down and to both limits, a switch
flips and flips back, a list runs through its choices. The bridge keeps every write, so a
step's effect is the difference between two copies of the settings report.
"""

import json
import re
import time
from collections import Counter
from dataclasses import dataclass, field

SKIP = re.compile(r"factory|\breset(?!.*(?:counter|volume|energy))|firmware|update|import|export|^activate$|licen[cs]e|shop|aquasuite web|screenshot", re.I)
RISKY = re.compile(r"firmware|factory", re.I)
LEAVE = re.compile(r"cancel|close|abort|\bno\b", re.I)
LIVE = re.compile(r"^[\s+-]*\d|^[-–:. ]*$|^[^\w#]?$")
OPTIONS, TILES, FIELDS, DEPTH, TEXT = 64, 40, 8, 3, 80
WRITE_S, BUSY_S, PAGE_S = 4, 90, 2 * 3600
SAVE = b"\x02\0\0\0\x02"
SIMPLE = ("number", "text", "switch", "slider", "choice")
ORDER = {kind: n for n, kind in enumerate((*SIMPLE, "icon", "button", "radio", "tile", "item", "strip"))}


@dataclass
class Control:
    kind: str
    section: str
    label: str
    box: list
    on: bool = True
    value: object = None
    nth: int = 0
    inner: list = field(default_factory=list)
    top: float = 0
    path: tuple = ()

    @property
    def key(self):
        return self.section, self.kind, self.label, self.nth, self.path

    @property
    def plain(self):
        return self.section, self.kind, self.label, self.nth

    @property
    def colour(self):
        return "ColorSelector" in self.path


def span(rows, start):
    end = start + 1
    while end < len(rows) and rows[end]["d"] > rows[start]["d"]:
        end += 1
    return end


def under(rows, test):
    """The part of the tree below the first row that passes the test."""
    for n, row in enumerate(rows):
        if test(row):
            return rows[n + 1:span(rows, n)]
    return []


def words(rows):
    return [r for r in rows if r["type"] == "Text" and r["name"].strip() and r.get("box")]


def short(text):
    """Labels stay whole. Of the software's longer texts only the start is kept."""
    text = " ".join(text.split())
    return text if len(text) <= TEXT else f"{text[:TEXT]}… ({len(text)} characters)"


def beside(box, texts):
    """The label of a control: the text left of it, else above it, else right of it."""
    x, y, w, h = box
    middle = y + h / 2
    row = [t for t in texts if abs(t["box"][1] + t["box"][3] / 2 - middle) <= 14]
    left = [t for t in row if t["box"][0] + t["box"][2] <= x + 6 and not LIVE.match(t["name"])]
    right = [t for t in row if t["box"][0] >= x + w - 4 and not LIVE.match(t["name"])]
    near = max(left, key=lambda t: t["box"][0]) if left else None
    after = min(right, key=lambda t: t["box"][0]) if right else None
    if near and (x - near["box"][0] - near["box"][2] < 200 or not after or after["box"][0] - x - w > 40):
        return near["name"]
    if after and after["box"][0] - x - w <= 40:
        return after["name"]
    above = [t for t in texts if 0 <= y - t["box"][1] - t["box"][3] <= 45 and t["box"][0] < x + w and
             t["box"][0] + t["box"][2] > x - 40 and not LIVE.match(t["name"])]
    if above:
        return max(above, key=lambda t: (t["box"][1], -abs(t["box"][0] - x)))["name"]
    return after["name"] if after else ""


def controls(rows):
    """What a person can use on a page or in a dialog, in the order it stands there."""
    found, texts, section, n, arrows, above = [], words(rows), "", 0, set(), []
    while n < len(rows):
        row, end = rows[n], span(rows, n)
        above = [r for r in above if r["d"] < row["d"]]
        kids, kind, cls, box = rows[n + 1:end], row["type"], row["class"], row.get("box")
        name = row["name"] if "AquaComputer." not in row["name"] else ""
        own = name or next((t["name"] for t in words(kids) if not LIVE.match(t["name"])), "")
        if not box or box[2] < 4 or box[3] < 4:
            n = end if cls in ("ScrollBar", "NumericBox", "ComboBox") else n + 1
            continue

        def add(what, label, value=None, inner=()):
            found.append(Control(what, section, " ".join(label.split())[:80], box, row["on"], value, inner=list(inner),
                                 path=(*(r["class"] for r in above), row["id"])))

        if kind == "Custom":
            above.append(row)
        if cls == "ContentTitle":
            section = own
            for kid in kids:
                if kid["class"] == "SettingsButton" and kid.get("box"):
                    found.append(Control("icon", section, "section menu", kid["box"], kid["on"]))
            n = end
        elif id(row) in arrows or cls in ("PageTitle", "ScrollBar") or cls == "RepeatButton" or cls == "Thumb":
            n = end
        elif cls == "NumericBox":
            edit = next((k for k in kids if k["type"] == "Edit"), {})
            add("number", beside(box, texts), edit.get("value"), [k for k in kids if k.get("box")])
            n = end
        elif kind == "Edit":
            add("text", beside(box, texts), row.get("value"))
            n = end
        elif kind == "Slider":
            add("slider", beside(box, texts), row.get("range"), [k for k in kids if k["class"] == "Thumb" and k.get("box")])
            n = end
        elif kind == "ComboBox":
            add("choice", beside(box, texts), own)
            n = end
        elif cls == "LedTimelineItem":
            grip = [k["box"] for k in kids if k["class"] == "Thumb" and k.get("box")]
            box = max(grip, key=lambda b: b[2], default=box)
            add("item", own)
            n = end
        elif row["id"] == "HeaderSite":
            add("strip", "", row.get("toggle"))
            n = end
        elif cls == "ImageToggleButton":
            add("tile", own)
            n = end
        elif cls == "SettingsButton":
            over = next((t["name"] for t in texts if box[0] <= t["box"][0] < box[0] + box[2] and
                         abs(t["box"][1] + t["box"][3] / 2 - box[1] - box[3] / 2) < 4), "")
            if not (over and found and (found[-1].kind, found[-1].label) == ("icon", over)):
                add("icon", over or beside(box, texts))
            n = end
        elif kind in ("RadioButton", "CheckBox") or kind == "Button" and "toggle" in row:
            add("radio" if kind == "RadioButton" else "switch", own or beside(box, texts), row.get("toggle", row.get("selected")))
            n = end
        elif kind == "Button":
            if not row["id"].startswith("PART_"):
                add("button", own or beside(box, texts) or row["id"])
            n = end
        elif kind == "TreeItem":
            folder = row.get("expand") in ("Collapsed", "Expanded")
            arrow = [k for k in kids if "toggle" in k][:1]
            arrows |= {id(k) for k in arrow}
            add("folder" if folder else "item", own, row["expand"] == "Expanded" if folder else row.get("selected"),
                [k for k in arrow if k.get("box")])
            n += 1
        elif kind in ("ListItem", "TabItem"):
            add("item", own, row.get("selected"))
            n += 1
        else:
            n += 1
    counts = {}
    for control in found:
        plain = control.section, control.kind, control.label
        control.nth = counts[plain] = counts.get(plain, -1) + 1
    return found


def face(rows):
    """What a change can show or hide: controls and fixed texts, without live readings."""
    seen = {f"{c.kind}: {c.label or '?'}" + (f" #{c.nth + 1}" if c.nth else "") + ("" if c.on else " (off)") for c in controls(rows)}
    return seen | {f"text: {short(t['name'])}" for t in words(rows) if not LIVE.match(t["name"])}


def outline(rows):
    """One short row per thing on a page: kind, name, box and state."""
    lines = []
    for control in controls(rows):
        line = [control.kind, control.label, *control.box]
        extra = {k: v for k, v in (("value", control.value), ("off", None if control.on else True)) if v is not None}
        lines.append(line + [extra] if extra else line)
    lines += [["text", short(t["name"]), *t["box"]] for t in words(rows)]
    lines += [["section", next((t["name"] for t in words(rows[n:span(rows, n)])), ""), *r["box"]]
              for n, r in enumerate(rows) if r["class"] == "ContentTitle" and r.get("box")]
    lines += [["drawing", r["class"], *r["box"]] for r in rows if r["type"] == "Custom" and r.get("box") and
              r["class"] in ("Bargraph", "CurveEdit", "LedTimelineHeader", "LedStrip", "ColorWheelControl")]
    return sorted(lines, key=lambda line: (line[3], line[2]))


def difference(old, new):
    """Changed byte runs as [offset, old, new], without the checksum in the last two bytes."""
    runs, n, end = [], 0, min(len(old), len(new)) - 2
    while n < end:
        if old[n] == new[n]:
            n += 1
            continue
        last = n
        while last + 1 < end and (old[last + 1] != new[last + 1] or last + 2 < end and old[last + 2] != new[last + 2]):
            last += 1
        runs.append([n, old[n:last + 1].hex(), new[n:last + 1].hex()])
        n = last + 1
    return runs


class Gone(Exception):
    """The software's window closed or the device's pages are not there."""


class Walker:
    def __init__(self, screen, bridge, say=print, save=None):
        self.screen, self.bridge, self.say = screen, bridge, say
        self.save = save or (lambda result: None)
        self.deadline = float("inf")
        self.result = {"done": [], "failed": [], "problems": [], "pages": [], "controls": [], "dialogs": [], "skipped": [], "corrections": None}
        self.offset = self.dumped = self.extent = 0
        self.rows, self.page, self.lists = [], "", set()
        self.frame = 298, 31, 1621, 1000
        self.when, self.kept, self.short, self.touched, self.after = [], set(), False, 0.0, ""
        self.layouts, self.absent, self.nested, self.off = set(), set(), [], {}

    # the window

    def look(self):
        rows = self.screen.dump()
        if not any(r["id"] == "myPage" and r["type"] == "Window" for r in rows):
            raise Gone("the software's window is not there")
        self.rows, self.frame = rows, next((r["box"] for r in rows if r["id"] == "contentScroll" and r.get("box")), self.frame)
        x, _, w, _ = self.frame
        bar = next((r.get("range") for r in reversed(rows) if r["class"] == "ScrollBar" and r.get("box") and
                    x + w - 26 <= r["box"][0] < x + w and r["box"][3] > 200), None)
        self.extent = bar[2] if bar else 0
        self.offset = self.dumped = bar[1] if bar else 0
        return rows

    @property
    def view(self):
        """The top and the end of what can be clicked on a page."""
        return self.frame[1] + 9, self.frame[1] + self.frame[3] - 15

    def ghost(self, row):
        """A hidden thing: its box lies in the page's frame, yet the software says it is off screen."""
        (left, top, wide, high), (x, y, w, h) = self.frame, row["box"]
        return row["off"] and y + h > top + 3 and y < top + high - 3 and x < left + wide - 26

    def content(self, rows=None):
        """The page's rows without the hidden ones: in view but off screen, or below the page's end."""
        rows = self.rows if rows is None else rows
        part, keep, n = under(rows, lambda r: r["id"] == "contentScroll"), [], 0
        end = self.frame[1] + self.frame[3] + self.extent - self.dumped
        while n < len(part):
            row, box = part[n], part[n].get("box")
            if box and (box[1] >= end or self.ghost(row)):
                n = span(part, n)
            else:
                keep.append(row)
                n += 1
        return keep

    def reach(self, c):
        """Scroll to a control and say if it is really there. The software keeps hidden ones in its tree."""
        if self.view[0] <= c.box[1] and c.box[1] + c.box[3] <= self.view[1]:
            return True
        try:
            self.place(c.box)
            self.look()
            self.again(c)
            return True
        except LookupError:
            return False

    def whole(self):
        """The page as a person sees it: scrolled from its top to its end, with positions from its top."""
        hidden, size, top = set(), None, 0
        for _ in range(OPTIONS):
            if self.extent:
                self.screen.ask("scroll", to=min(100, top / self.extent * 100))
            part = under(self.look(), lambda r: r["id"] == "contentScroll")
            if size not in (None, len(part)):
                hidden = set()
            size = len(part)
            hidden |= {n for n, r in enumerate(part) if r.get("box") and self.ghost(r)}
            if self.dumped >= self.extent - 1:
                break
            top = self.dumped + self.view[1] - self.view[0] - 100
        end, keep, n = self.frame[1] + self.frame[3] + self.extent, [], 0
        while n < size:
            box = part[n].get("box")
            if n in hidden or box and box[1] + self.dumped >= end:
                n = span(part, n)
                continue
            keep.append(part[n] | {"box": [box[0], box[1] + round(self.dumped), *box[2:]]} if box else part[n])
            n += 1
        return keep

    def layout(self, after=""):
        """Keep the page's layout if it was not seen in this form yet."""
        rows = self.whole()
        shape = frozenset((c.section, c.kind, c.label) for c in controls(rows) if c.kind not in ("item", "tile"))
        if (self.page, shape) not in self.layouts:
            self.layouts.add((self.page, shape))
            entry = {"name": self.page, "of": self.chosen(), "after": after, "rows": outline(rows)}
            self.result["pages"].append({k: v for k, v in entry.items() if v})
            self.picture(" ".join((self.page, self.chosen(), after)))

    def dialog(self, rows=None):
        """Rows of an open dialog, menu or list that lies over the page."""
        rows = self.rows if rows is None else rows
        inside = under(rows, lambda r: r["class"].startswith("Dlg"))
        if inside:
            return inside
        tips = {r["w"] for r in rows if "ToolTip" in (r["type"], r["class"])}
        extra = [r for r in rows if r["w"] != rows[0]["w"] and r["w"] not in tips]
        return extra if any(r.get("box") for r in extra) else []

    def steady(self):
        """Look until an open dialog stands still. Some slide in from the side."""
        old = None
        for _ in range(12):
            rows = self.dialog(self.look())
            now = [r.get("box") for r in rows[:4]]
            if now == old or not rows:
                break
            old = now
            time.sleep(0.1)
        return rows

    def place(self, box, dialog=False):
        """Scroll until a box from the last look is in reach, and say where it is now."""
        y, (top, bottom) = box[1] + box[3] / 2, self.view
        if not dialog and self.extent and not top <= y - (self.offset - self.dumped) - box[3] / 2 <= bottom - box[3]:
            target = max(0, min(self.extent, self.dumped + y - (top + bottom) / 2))
            self.offset = self.screen.ask("scroll", to=target / self.extent * 100) / 100 * self.extent
        if not dialog:
            y -= self.offset - self.dumped
        if not 0 <= y < bottom + 15 or box[0] + box[2] / 2 >= self.frame[0] + self.frame[2]:
            raise LookupError("out of reach")
        return box[0] + box[2] / 2, y

    def click(self, box, dialog=False, times=1):
        self.screen.click(*self.place(box, dialog), times=times)

    def copies(self):
        with self.bridge.lock:
            return dict(self.bridge.copies)

    def act(self, action, to, wait=WRITE_S, quiet=0.15):
        """Do something and return what it wrote. The software writes about a second after a change, later on a busy computer."""
        self.settle()
        before, mark = self.copies(), self.bridge.now()
        usual = Counter((kind, data[:5]) for _, kind, _, data in self.bridge.events)
        action()
        end = time.monotonic() + wait
        while time.monotonic() < end and not self.answers(mark, usual):
            time.sleep(0.05)
        count = None
        while count != (count := len(self.answers(mark, usual))):
            time.sleep(quiet)
        after, step = self.copies(), {"to": to}
        wrote = {str(id_): runs for id_ in after if (runs := difference(before[id_], after[id_]))}
        if wrote:
            step["bytes"] = wrote
        sent = []
        for kind, data in self.answers(mark, usual):
            if kind != "report" and data.hex() not in sent:
                sent.append(data.hex())
        live = next((data for at, kind, _, data in list(self.bridge.events) if at >= mark and kind == "bulk" and not usual[kind, data[:5]]), None)
        if live:
            sent.append(live.hex())
        if sent:
            step["sent"] = sent
        self.touched = 0.0
        return step

    def answers(self, since, usual):
        """What the software sent since then, without its save command, live colours and what it sends regularly."""
        return [(kind, data) for at, kind, _, data in list(self.bridge.events) if at >= since and kind != "bulk" and
                (kind == "report" or data[:5] != SAVE and usual[kind, data[:5]] < 3)]

    def settle(self):
        """Let a write that is still on its way arrive before the next step starts."""
        def due():
            age = time.monotonic() - self.touched
            came = self.answers((self.touched - self.bridge.start) * 1000, Counter())
            return age < 1.3 or not came and age < WRITE_S

        while self.touched and due():
            time.sleep(0.05)

    def area(self, dialog):
        return (dialog and self.dialog()) or self.content()

    def change(self, step, before, dialog=False):
        """Look again and add what appeared and what went."""
        self.look()
        after = face(self.area(dialog))
        for word, gone in (("shows", after - before), ("hides", before - after)):
            if gone:
                step[word] = sorted(gone)
        return step

    # single controls

    def read(self, c, dialog=False):
        """Put the cursor into a control's field and return its text. Makes sure it is that field."""
        for _ in range(3):
            box = next((k["box"] for k in c.inner if k["type"] == "Edit"), c.box)
            x, y = self.place(box, dialog)
            self.screen.click(x, y)
            got = self.screen.ask("focused")
            if got and got[1] - 6 <= x <= got[1] + got[3] + 6 and got[2] - 6 <= y <= got[2] + got[4] + 6:
                return got[0]
            self.look()
            self.again(c)
        raise LookupError("the field does not take the cursor")

    def fill(self, text, enter=True):
        """Replace the focused field's text and return what the software made of it."""
        self.screen.press("ctrl-a")
        if text:
            self.screen.type(text)
        else:
            self.screen.press("delete")
        if enter:
            self.screen.press("enter")
        self.touched = time.monotonic()
        time.sleep(0.08)
        got = self.screen.ask("focused")
        return got[0] if got else None

    def limit(self, start, sign, unit):
        """The furthest number a field takes. It puts the old one back when a number is out of range."""
        form = f"{{:.{len(unit.partition('.')[2])}f}}"
        step, best, worst = float(unit), float(start), None

        def takes(value):
            nonlocal best, worst
            if abs(value - best) < step / 2:
                return True
            got = self.fill(form.format(value))
            good = got is not None and abs(float(got.replace(",", "")) - value) < step / 2
            if good:
                best = value
            else:
                worst = value
            return good

        for value in (0, 1, 5, 10, 20, 50, 100, 200, 255, 500, 1000, 2000, 5000, 10000, 20000, 65535, 1000000):
            if value > best * sign and not takes(value * sign):
                break
        if worst is None or not takes(best + step * sign):
            return form.format(best)
        while abs(worst - best) > step * 1.5:
            takes(round((best + worst) / 2 / step) * step)
        return form.format(best)

    def nudge(self, c, up, start, dialog):
        """One step up or down with the arrow button. A field without one gets the next number typed."""
        button = next((k["box"] for k in c.inner if k["id"] == ("PART_IncreaseButton" if up else "PART_DecreaseButton")), None)
        if button:
            return self.click(button, dialog)
        if re.fullmatch(r"-?\d+(\.\d+)?", start or ""):
            self.fill(f"{float(start) + (1 if up else -1):.{len(start.partition('.')[2])}f}")

    def number(self, c, dialog=False):
        start = self.read(c, dialog)
        entry = {"from": start, "steps": []}
        for up in (True, False):
            step = self.act(lambda: self.nudge(c, up, start, dialog), None)
            step["to"] = self.read(c, dialog)
            if step["to"] != start:
                entry["steps"].append(step)
                break
        if not self.short and re.fullmatch(r"-?\d+(\.\d+)?", start or ""):
            unit = "0." + "0" * (len(start.partition(".")[2]) - 1) + "1" if "." in start else "1"
            low, high = self.limit(start, -1, unit), self.limit(start, 1, unit)
            entry["limits"] = [low, high]
            self.act(lambda: self.fill(start), start)
            entry["steps"] += [self.act(lambda text=text: self.fill(text), text) for text in dict.fromkeys((low, high)) if text != start]
        self.act(lambda: self.fill(start or "0"), start)
        return entry

    def text(self, c, dialog=False):
        start = self.read(c, dialog)
        other = "00FF80" if re.fullmatch(r"[0-9A-F]{6}", start or "") else "2" if (start or "").isdecimal() else "Test"
        entry = {"from": start, "steps": [] if dialog else [self.act(lambda: self.fill(other), other, quiet=0.8)]}
        if not self.short:
            entry["longest"] = len(self.fill("l" * 200, not dialog) or "")
        self.fill(start or "", False) if dialog else self.act(lambda: self.fill(start or ""), start)
        self.look()
        return entry

    def switch(self, c, dialog=False):
        def flip():
            self.click([*c.box[:2], min(c.box[2], 40), c.box[3]], dialog)

        before, old = face(self.area(dialog)), self.keys()
        first = self.change(self.act(flip, "other"), before, dialog)
        first["to"] = next((o.value for o in controls(self.area(dialog)) if o.key == c.key), None)
        if not dialog:
            self.reveal(f"{c.label}: {first['to']}", ORDER, old)
        self.again(c)
        second = self.act(flip, c.value)
        self.look()
        return {"from": c.value, "steps": [first, second]}

    def keys(self):
        return {c.key for c in controls(self.content())}

    def reveal(self, when, kinds, old):
        """Use what a switch or a choice made visible, before it goes away again. `old` was there before."""
        if len(self.when) == DEPTH or not any(c.kind in ORDER for c in controls(self.content()) if c.key not in old):
            return
        outer = self.kept, self.sampled, self.after, self.short
        self.when.append(when)
        self.kept, self.sampled = self.kept | old, set()
        try:
            self.layout(when)
            self.explore(self.of, kinds)
        finally:
            self.when.pop()
            self.kept, self.sampled, self.after, self.short = outer
        self.look()

    def again(self, c):
        """The same control after the page moved, or one in its place whose label shows a new choice."""
        now = controls(self.dialog() or self.content())
        def far(o):
            return abs(o.box[0] - c.box[0]) + 4 * abs(o.box[1] + self.dumped - c.box[1] - c.top)

        alike = [o for o in now if (o.kind, o.section, o.path[-2:]) == (c.kind, c.section, c.path[-2:]) and far(o) < 60]
        other = next((o for o in now if o.key == c.key), None) or min(alike, key=far, default=None)
        if not other:
            raise LookupError("went away")
        c.box, c.inner, c.top = other.box, other.inner, self.dumped
        return other.value

    def slide(self, c, dialog, sign, part=10):
        """Drag a slider's knob a tenth of its way. Not every slider takes the arrow keys."""
        x, y = self.place((c.inner or [{"box": c.box}])[-1]["box"], dialog)
        self.screen.drag(x, y, sign * max(12, c.box[2] // part), 0)

    def slider(self, c, dialog=False):
        low, value, high = (c.value or [0, 0, 1])[:3]
        sign, steps = -1 if value - low > high - value else 1, []
        entry = {"from": c.value, "steps": steps}
        for way in (sign, -sign):
            for part in (10, 2):
                step = self.act(lambda: self.slide(c, dialog, way, part), None)
                self.look()
                step["to"] = (self.again(c) or [0, None])[1]
                if step["to"] != (steps[-1]["to"] if steps else value):
                    break
            steps.append(step)
        return entry

    def choice(self, c, dialog=False):
        self.click(c.box, dialog)
        for _ in range(10):
            time.sleep(0.2)
            popup = [r for r in self.look() if r["w"] != self.rows[0]["w"]]
            if any(r.get("box") for r in popup):
                break
        inside = [i for i in controls(popup) if i.kind == "item"]
        listed, off = [i.label for i in inside if i.on] or [t["name"] for t in words(popup)], [i.label for i in inside if not i.on]
        c.value = c.value or next((i.label for i in inside if i.value), None)
        signature = c.label, tuple(listed)
        total = min(len(listed), 2 if signature in self.lists else OPTIONS)
        self.lists.add(signature)
        steps = []
        for n in range(total):
            before, old = face(self.area(dialog)), self.keys()
            keys = ("home", "enter") if not n else ("down",)
            step = self.act(lambda: self.screen.press(*keys), listed[n])
            steps.append(self.change(step, before, dialog))
            now = next((o.value for o in controls(self.area(dialog)) if o.key == c.key), None)
            if now and now != listed[n]:
                step["now"] = now
            if step.get("shows") and not dialog:
                self.reveal(f"{c.label}: {listed[n]}", SIMPLE, old)
                self.again(c)
                self.click(c.box)
                self.screen.press("esc")
            elif step.get("shows") and dialog:
                new = [i for i in controls(self.area(True)) if i.on and i.kind in SIMPLE and i.kind != "choice" and
                       f"{i.kind}: {i.label or '?'}" in step["shows"]]
                self.nested += [{"when": f"{c.label}: {listed[n]}"} | self.probe(i, True) for i in new]
                self.look()
                self.again(c)
                self.click(c.box, True)
                self.screen.press("esc")
        if c.value in listed and total:
            back = listed.index(c.value) - (total - 1)
            self.act(lambda: self.screen.press(*(["down"] * back if back > 0 else ["up"] * -back)), c.value)
        elif not total:
            self.screen.press("esc")
        self.look()
        return {"from": c.value, "options": listed, "steps": steps} | ({"off": off} if off else {})

    def press(self, c, dialog=False):
        """A tile, radio button, icon, item or button: use it once, and record a dialog it opens."""
        before = face(self.content())
        wait = 1.2 if c.kind in ("icon", "item", "folder", "strip") else WRITE_S
        spot = [*c.box[:2], min(c.box[2], 60), c.box[3]] if c.kind == "strip" else c.box
        step = self.change(self.act(lambda: self.click(spot, dialog), "pressed", wait), before)
        over = [] if dialog else self.dialog() and self.steady()
        if over:
            step["dialog"] = self.record_dialog(c, over)
        elif c.kind == "icon" and step.get("hides") and not step.get("bytes"):
            return {"steps": [step, *self.unroll(c, before)]}
        return {"steps": [step]}

    def unroll(self, c, whole):
        """A section's menu shortens it, closes it and opens it again. Press on until all of it is back."""
        steps = []
        for _ in range(3):
            now = face(self.content())
            self.again(c)
            steps.append(self.change(self.act(lambda: self.click(c.box), "pressed again", 1.2), now))
            if not whole - face(self.content()):
                break
        return steps

    # dialogs

    def record_dialog(self, c, over):
        title = next((t["name"] for t in words(over)), "")
        signature = [title, *sorted(i.kind for i in controls(over) if i.kind not in ("item", "folder", "tile"))]
        known = next((d for d in self.result["dialogs"] if d["signature"] == signature), None)
        risky = any(RISKY.search(t["name"]) for t in words(over))
        if known:
            if known["items"] and known["tried"] < 2 and not risky:
                known["tried"] += 1
                self.pick(c, known, 1)
            self.dismiss()
            return known["name"]
        name = ": ".join(filter(None, (self.page, c.section, c.label or c.kind, title)))
        over = self.unfold(over)
        entry = {"name": name, "signature": signature, "outline": outline(over), "controls": [], "items": [], "tried": 0}
        self.result["dialogs"].append(entry)
        self.picture(name)
        inside = controls(over)
        entry["items"] = [i.label for i in inside if i.kind in ("item", "tile")]
        used = set()
        if risky:
            self.dismiss()
            return name
        entry["title"] = title
        while self.dialog():
            left = [i for i in controls(self.dialog()) if i.kind in SIMPLE and i.on and i.key not in used]
            if not left:
                break
            used.add(left[0].key)
            entry["controls"].append(self.probe(left[0], dialog=True))
            entry["controls"] += self.nested
            self.nested = []
        if used and self.confirming():
            self.confirm(c, entry)
        if entry["items"]:
            self.pick(c, entry, TILES if not any(i.kind == "folder" for i in inside) else 2, True)
        self.dismiss()
        return name

    def confirming(self):
        """The button that applies a dialog, the last one at its bottom."""
        done = [i for i in controls(self.dialog()) if i.kind == "button" and i.on and not SKIP.search(i.label) and not LEAVE.search(i.label)]
        return max(done, key=lambda i: (i.box[1], i.box[0]), default=None)

    def reopen(self, c):
        if not self.dialog(self.look()):
            self.again(c)
            self.click(c.box)
            time.sleep(0.4)
            self.unfold(self.steady())

    def confirm(self, c, entry):
        """Change one field of a dialog at a time and apply it, to see what the dialog writes."""
        for n in range(FIELDS):
            self.reopen(c)
            inside = [i for i in controls(self.dialog()) if i.kind in SIMPLE and i.on]
            if n >= len(inside):
                break
            i = inside[n]
            to = self.alter(i)
            self.look()
            button = self.confirming()
            if not button:
                break
            step = self.act(lambda: self.click(button.box, True), to)
            entry["controls"].append({"kind": "confirm", "label": i.label, "steps": [step]})
            self.dismiss()
            if i.kind == "text":
                self.reopen(c)
                self.read(i, True)
                self.fill(i.value or "", False)
                self.click(button.box, True)
                self.dismiss()

    def alter(self, i):
        """Give a dialog's field another value."""
        if i.kind == "switch":
            self.click([*i.box[:2], min(i.box[2], 40), i.box[3]], True)
            return "Off" if i.value == "On" else "On"
        if i.kind == "slider":
            sign = -1 if i.value and i.value[1] - i.value[0] > i.value[2] - i.value[1] else 1
            self.slide(i, True, sign)
            return "to the left" if sign < 0 else "to the right"
        if i.kind == "choice":
            self.click(i.box, True)
            self.screen.press("home", "enter")
            return "the first one"
        start = self.read(i, True)
        if i.kind == "text":
            return self.fill("Test", False)
        for up in (True, False):
            self.nudge(i, up, start, True)
            now = self.read(i, True)
            if now != start:
                break
        return now

    def unfold(self, over):
        """Open the folders of a tree in view, so that its entries can be read and chosen."""
        for _ in range(OPTIONS):
            shut = next((i for i in controls(over) if i.kind == "folder" and not i.value and i.inner and
                         0 <= i.inner[0]["box"][1] < self.view[1]), None)
            if shut is None:
                break
            self.click(shut.inner[0]["box"], True)
            time.sleep(0.3)
            over = self.dialog(self.look())
        return over

    def pick(self, c, entry, most, first=False):
        """Choose the entries of a list dialog one after another. Some close it, others need its button."""
        for n in range(min(len(entry["items"]), most)):
            self.reopen(c)
            rows = self.dialog()
            inside = [i for i in controls(rows) if i.kind in ("item", "tile")]
            end = min([r["box"][1] + r["box"][3] for r in rows if r["type"] == "List" and r.get("box")] + [self.view[1]])
            near = [m for m, i in enumerate(inside[:n + 1]) if 0 <= i.box[1] and i.box[1] + i.box[3] <= end]
            if n >= len(inside) or not near or time.monotonic() > self.deadline:
                break
            if SKIP.search(inside[n].label):
                continue
            button, before, old = self.confirming(), face(self.content()), self.keys()

            def choose():
                self.click(inside[near[-1]].box, True)
                self.screen.press(*["down"] * (n - near[-1]))
                for _ in range(10 if button else 0):
                    time.sleep(0.2)
                    now = [i for i in controls(self.dialog(self.look())) if i.kind in ("item", "tile")]
                    if not now:
                        break
                    if now[min(n, len(now) - 1)].value is not False:
                        self.click(button.box, True)

            step = self.change(self.act(choose, inside[n].label), before)
            step["closes"] = not self.dialog()
            entry["controls"].append({"kind": "pick", "for": c.label, "steps": [step]})
            if first and step["closes"]:
                self.reveal(f"{entry['title']}: {inside[n].label}", SIMPLE, old)

    def dismiss(self):
        """Close what is open. A window without a button only shows progress, so give it time."""
        tries, end = 0, time.monotonic() + BUSY_S
        while over := self.steady():
            if tries == 3 or time.monotonic() > end:
                self.picture("stays open")
                raise Gone(f"a dialog stays open: {over[0]['class']} {', '.join(t['name'] for t in words(over)[:3])}")
            self.screen.press("esc")
            self.screen.ask("move", x=self.frame[0] + 5, y=self.frame[1] + 5)
            time.sleep(0.4)
            buttons = [r for r in self.steady() if r["type"] == "Button" and r.get("box")]
            tries += bool(buttons)
            leave = next((r for r in buttons if LEAVE.search(r["name"] + " " + r["id"])), None)
            if leave:
                self.click(leave["box"], True)
                time.sleep(0.4)

    # pages

    def probe(self, c, dialog=False):
        entry, c.top = {"kind": c.kind, "section": c.section, "label": c.label}, self.dumped
        if c.nth:
            entry["nth"] = c.nth + 1
        try:
            entry.update(getattr(self, c.kind if c.kind in SIMPLE else "press")(c, dialog))
        except (LookupError, StopIteration, ValueError, RuntimeError) as error:
            entry["failed"] = str(error) or type(error).__name__
            self.look()
        return entry

    def picture(self, name):
        self.screen.picture(re.sub(r"\W+", "-", name).strip("-").lower()[:80])

    def navigation(self):
        nav = under(self.rows, lambda r: r["id"] == "deviceNavigation")
        for n, row in enumerate(nav):
            if row["class"] == "NavigationDevice" and row.get("box"):
                inside = nav[n + 1:span(nav, n)]
                pages = under(inside, lambda r: r["id"] == "pages")
                return next(iter(words(inside)), None), words(pages)
        return None, []

    def open(self):
        """Open the device in the software and return the names of its pages."""
        title, pages = self.navigation()
        if title is None:
            raise Gone("the software does not list the device")
        if not pages:
            self.screen.click(title["box"][0] + 8, title["box"][1] + 8)
            time.sleep(1.5)
            self.look()
            title, pages = self.navigation()
        return title["name"], [p["name"] for p in pages]

    def go(self, page):
        self.look()
        _, pages = self.navigation()
        spot = next((p["box"] for p in pages if p["name"] == page), None)
        if spot is None:
            raise Gone(f"no page {page}")
        self.screen.click(spot[0] + 8, spot[1] + 6)
        time.sleep(1)
        self.look()

    def explore(self, chosen, kinds):
        """Use every control in reach that was not used yet, the ones that change least first.

        A control that comes back for the next fan or sensor is used in short once. After that,
        one control of each kind shows where that fan's bytes are."""
        used = 0
        while time.monotonic() < self.deadline:
            now, self.of = controls(self.content()), chosen
            keys = {c.key: ("" if c.kind in ("item", "strip") else chosen, c.key) for c in now}
            self.off |= {c.key: [self.page, chosen, c.section, c.kind, c.label, "off"] for c in now if not c.on and not self.uses[c.plain]}
            todo = [c for c in now if c.on and c.kind in kinds and keys[c.key] not in self.seen and c.key not in self.absent | self.kept]
            todo = [c for c in todo if self.uses[c.plain] < 2 or self.when and c.kind in SIMPLE and not c.colour or c.kind in SIMPLE and c.kind not in self.sampled]
            if not todo:
                break
            c = min(todo, key=lambda c: (ORDER[c.kind], c.box[1], c.box[0]))
            if not self.reach(c):
                self.absent.add(c.key)
                continue
            self.seen.add(keys[c.key])
            self.sampled.add(c.kind)
            self.short = self.uses[c.plain] > 0
            self.uses[c.plain] += c.kind not in ("item", "strip")
            self.off.pop(c.key, None)
            if (RISKY if c.kind in (*SIMPLE, "radio") else SKIP).search(c.label):
                self.result["skipped"].append([self.page, chosen, c.section, c.kind, c.label, "left alone"])
                continue
            what = self.probe(c)
            if self.result["corrections"] is None and self.copies() != self.bridge.original:
                what = self.correct(c, what)
            entry = {"page": self.page, "of": chosen, "after": self.after, "when": ", ".join(self.when)}
            self.result["controls"].append({k: v for k, v in entry.items() if v} | what)
            used += 1
            if any(step.get("shows") or step.get("hides") for step in what.get("steps", [])):
                self.absent.clear()
            if c.kind in ("tile", "radio") and not what.get("failed"):
                self.after = c.label
                self.layout(c.label)
            if c.kind == "item":
                chosen, self.sampled, self.after = self.chosen() or c.label, set(), ""
                self.absent.clear()
                shape = frozenset(i.key for i in controls(self.content()) if i.kind != "item")
                self.uses[shape] += 1
                if self.uses[shape] < 3:
                    self.layout()
            self.save(self.result)
            self.say(f"{len(self.result['controls'])} {self.page}: {chosen}: {c.kind} {c.label} {what.get('failed', '')}")
        return used

    def correct(self, c, what):
        """The software's first settings write also carries corrections of its own. Tell them apart."""
        try:
            self.look()
            other = next((o for o in controls(self.content()) if o.kind == c.kind and o.section == c.section and
                          o.key != c.key and o.on and not SKIP.search(o.label)), None)
            if c.kind not in SIMPLE and other:
                self.act(lambda: self.click(other.box), "another")
                self.look()
            self.again(c)
            what = self.probe(c)
        except LookupError:
            pass
        mine = {(id_, run[0]) for step in what.get("steps", []) for id_, found in step.get("bytes", {}).items() for run in found}
        now, old = self.copies(), self.bridge.original
        rest = {str(i): [run for run in difference(old[i], now[i]) if (str(i), run[0]) not in mine] for i in old}
        self.result["corrections"] = {i: found for i, found in rest.items() if found}
        return what

    def walk(self, page, again=False):
        """Use every control of a page. `again` goes on after a crash, past the control that caused it."""
        self.page, self.when, self.kept, self.short, self.after = page, [], set(), False, ""
        self.absent.clear()
        if not again:
            self.deadline = time.monotonic() + PAGE_S
            self.seen, self.uses, self.sampled = set(), Counter(), set()
        self.go(page)
        self.layout()
        used = self.explore(self.chosen(), ORDER)
        self.result["skipped"] += self.off.values()
        self.off = {}
        if time.monotonic() >= self.deadline:
            self.result["problems"].append([page, "stopped after its time was over"])
            self.result["failed"].append(page)
        return used

    def chosen(self):
        """Which entry of the page's list the page shows, such as one of eight fans."""
        return next((c.label for c in controls(self.content()) if c.kind == "item" and c.value is True), "")


def dump_json(result):
    """One entry per line, so that a change to the file can be read."""
    def value(item):
        if item and isinstance(item, list):
            return "[\n" + ",\n".join("    " + json.dumps(v, ensure_ascii=False) for v in item) + "\n  ]"
        if item and isinstance(item, dict):
            return "{\n" + ",\n".join(f"    {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in item.items()) + "\n  }"
        return json.dumps(item, ensure_ascii=False)

    return "{\n" + ",\n".join(f"  {json.dumps(k)}: {value(v)}" for k, v in result.items()) + "\n}\n"
