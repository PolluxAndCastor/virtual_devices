"""Takes serial numbers, names and private words out of a recording. Every length stays.

`tests/vectors/mask.json` states the rules, so that another program can follow them too.
"""

import re
from dataclasses import dataclass

from devices.octo.reports import checksum_ok, sealed
from virtual_devices.descriptors import string_descriptor

ENCODINGS = "utf-8", "iso-8859-15", "utf-16-le", "utf-16-be"
MAIL = re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", re.I | re.A)
TEXT = re.compile(r"[ -~\xc0-\xfe\u0100-\u024f\u0370-\u04ff]{3,}")
# Three letters of one script in a row. Latin ones need two plain ones: values in a report often look like accented letters.
WORD = re.compile(r"(?=[^\W\d_]{3})[^\W\d_]?[A-Za-z][^\W\d_]?[A-Za-z]|[\u0370-\u03ff]{3}|[\u0400-\u04ff]{3}")
HEX = re.compile(r"\b(?:[0-9a-f]{2}){2,}\b")
HALF = "half of a serial number"


@dataclass(frozen=True)
class Place:
    """Bytes known to hold something private, `count` times one after the other."""

    why: str
    offset: int
    length: int
    byteorder: str = "big"
    count: int = 1


def halves(serial):
    """The words of a serial number, one or two."""
    return [int(word) for word in serial.split("-")]


def words(number, order):
    return b"".join(half.to_bytes(2, order) for half in number)


def decoded(data):
    """These bytes read as text in every way a device may store it."""
    return [data.decode("utf-8", "replace"), data.decode("iso-8859-15")] + [
        data[at:].decode(code, "replace") for code in ENCODINGS[2:] for at in (0, 1)]


def readable(data):
    """What looks like text in a report. The neutral names are left out."""
    found = {text.strip() for text in decoded(data) for text in TEXT.findall(text)}
    return {text for text in found if WORD.search(text) and not re.fullmatch(r"Name\d+", text)}


def stops(data, private):
    """The first mail address or private word in these bytes, or None."""
    own = [re.escape(word) for word in sorted(set(private), key=len, reverse=True) if len(word) > 2]
    patterns = [MAIL] + ([re.compile(rf"(?<![A-Za-z0-9_])(?:{'|'.join(own)})(?![A-Za-z0-9_])", re.I)] if own else [])
    return next((found[0] for pattern in patterns for text in decoded(data) if (found := pattern.search(text))), None)


class Mask:
    """Replaces the serial numbers of all connected devices in the files of one, the `unit`th of the run."""

    def __init__(self, serials, unit=1, hide=()):
        self.unit, self.names, self.whole = unit, {}, len(halves(serials[unit - 1])) == 2
        self.number = f"10000-{unit:05}" if self.whole else f"{9999 + unit:05}"
        text, raw, self.halves = set(), set(), set()
        for number, serial in enumerate(serials, 1):
            old = halves(serial)
            new = [10000, number] if len(old) == 2 else [9999 + number]
            self.halves |= {half.to_bytes(2, order) for half in old for order in ("big", "little")
                            if half != 10000 and all(half.to_bytes(2, "big"))}
            written = [("".join(f"{half:05}" for half in old), "".join(f"{half:05}" for half in new))]
            if len(old) == 2:
                a, b = ((f"{half:05}", str(half)) for half in old)
                written = [(x + sep + y, f"{new[0]:05}"[-len(x):] + sep + f"{new[1]:05}"[-len(y):])
                           for x in a for y in b for sep in ("-", "") if len(x + y) >= 5]
                digits, other = (f"{half[0]:05}{half[1]:05}" for half in (old, new))
                raw.add((bytes.fromhex(digits), bytes.fromhex(other)))
                for order in ("big", "little"):
                    raw |= {(words(old, order), words(new, order)), (words(old[::-1], order), words(new[::-1], order))}
                    if int(digits) < 1 << 32:
                        raw.add((int(digits).to_bytes(4, order), int(other).to_bytes(4, order)))
            text |= {(was.encode(code), now.encode(code)) for was, now in written for code in ENCODINGS}
        for word in filter(None, hide):
            for code in ENCODINGS:
                try:
                    was = word.encode(code)
                except UnicodeEncodeError:
                    continue
                size = len("x".encode(code))
                text.add((was, ("Name" + "x" * len(was))[:len(was) // size].encode(code)))
        self.text, self.raw = (sorted((form for form in forms if form[0] != form[1]), key=lambda form: -len(form[0]))
                               for forms in (text, text | raw))

    def find(self, data, forms=None, closed=()):
        """Where a whole serial number or a hidden word stands: [(offset, new bytes)]. `closed` marks bytes to pass over."""
        found, closed = [], bytearray(closed or len(data))
        for old, new in self.raw if forms is None else forms:
            at = data.find(old)
            while at >= 0:
                if not any(closed[at:at + len(old)]):
                    closed[at:at + len(old)] = b"\1" * len(old)
                    found.append((at, new))
                at = data.find(old, at + 1)
        return found

    def file(self, data, forms=None):
        """A string, a descriptor or any other file."""
        new = bytearray(data)
        for at, piece in self.find(data, forms):
            new[at:at + len(piece)] = piece
        return bytes(new)

    def usb_serial(self, data):
        """The USB string that is the device's own serial number."""
        zeros = "-00000" if not self.whole and "-" in data[2:].decode("utf-16-le") else ""
        return string_descriptor(self.number + zeros)

    def fresh(self, place, old, number):
        if place.why == "serial":
            return words([10000, self.unit] if place.length == 4 else [9999 + self.unit], place.byteorder)
        if place.why == "name" and old[0]:
            return f"Name{number}".encode().ljust(place.length, b"\0")
        return bytes(place.length)

    def reports(self, reports, places=(), status=False):
        """The reports of one ID: (new reports, [[offset, length, why]], None), or (None, [], why they are kept back)."""
        made, changed, common = [], set(), None
        for data in reports:
            new, whole = bytearray(data), checksum_ok(data)
            closed = bytearray(b"\1".ljust(len(data) - 2 * whole, b"\0").ljust(len(data), b"\1"))
            for place in places:
                for number in range(place.count):
                    at = place.offset + number * place.length
                    old, now = data[at:at + place.length], self.fresh(place, data[at:at + place.length], number + 1)
                    new[at:at + place.length] = now
                    if old != now:
                        changed.add((at, place.length, place.why))
                    if old != now or place.why == "serial":
                        closed[at:at + place.length] = b"\1" * place.length
            for at, piece in self.find(bytes(new), None, closed):
                new[at:at + len(piece)] = piece
                closed[at:at + len(piece)] = b"\1" * len(piece)
                changed.add((at, len(piece), "name" if piece.strip(b"\0").startswith(b"N") else "serial"))
            left = {(at, half) for half in self.halves for at in self.places(bytes(new), half, closed)}
            common = left if common is None else common & left
            if left and not status:
                return None, [], HALF
            made.append(sealed(new) if whole else bytes(new))
        return (None, [], HALF) if common else (made, [list(entry) for entry in sorted(changed)], None)

    @staticmethod
    def places(data, half, closed):
        at = data.find(half)
        while at >= 0:
            if not any(closed[at:at + 2]):
                yield at
            at = data.find(half, at + 1)

    def value(self, item):
        """Texts and hex strings in a walk through the Windows software."""
        if isinstance(item, str):
            item = HEX.sub(lambda found: self.file(bytes.fromhex(found[0])).hex(), item)
            if self.names:
                longest_first = "|".join(map(re.escape, sorted(self.names, key=len, reverse=True)))
                item = re.sub(rf"(?<!\w)(?:{longest_first})(?!\w)", lambda found: self.names[found[0]], item)
            return self.file(item.encode(), self.text).decode()
        if isinstance(item, list):
            return [self.value(i) for i in item]
        if isinstance(item, dict):
            return {self.value(k): self.value(v) for k, v in item.items()}
        return item
