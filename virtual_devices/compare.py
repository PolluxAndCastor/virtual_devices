"""Offline recording review. Only overwrites and exact copies fail the comparison."""

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass

from . import recorded
from .evidence import Recording, catalogue


@dataclass
class Review:
    name: str
    action: str
    reason: str
    details: list

    def lines(self):
        return [self.name, *self.details, f"{self.action} — {self.reason}"]


def extends(field, samples, peers):
    """Use the union of observed samples. Two distant recordings leave a gap between them."""
    known = sorted(set().union(*(p.samples.get(field, set()) for p in peers)) - {None})
    for value in samples - {None}:
        index = bisect_left(known, value - field.tolerance)
        if index == len(known) or known[index] > value + field.tolerance:
            return True
    return False


def conflicts(new, peers):
    for key, answers in new.outcomes.items():
        prior = set().union(*(p.outcomes.get(key, set()) for p in peers))
        for answer, read in answers:
            for other, back in prior | answers:
                if (answer != other and "none" not in (answer, other)) or (
                        read is not None and back is not None and read != back):
                    return True
    return False


def differences(new, peers):
    details = [f"{len(peers)} existing with this firmware"]
    added, investigate = [], []
    for label, key in (("USB descriptors", "descriptors"), ("Report layout", "layout")):
        known = any(getattr(p, key) == getattr(new, key) for p in peers)
        details.append(f"{label}: " + ("same" if known else "different"))
        if not known:
            investigate.append(label)
    if new.hardware is not None and all(p.hardware != new.hardware for p in peers):
        added.append(f"hardware revision {new.hardware}")
    if new.settings is None:
        details.append("Settings: missing")
    else:
        counts = [sum(a != b for a, b in zip(p.settings, new.settings))
                  for p in peers if p.settings and len(p.settings) == len(new.settings)]
        details.append(f"Settings: {min(counts)}/{len(new.settings)} bytes differ" if counts else "Settings: new size")
        if not any(new.same_settings(p) for p in peers):
            added.append("configuration")
            details.extend(f"{key}: {value}" for key, value in new.config.items()
                           if all(p.config.get(key) != value for p in peers))
    reports = []
    for kind, keys in (("input", new.input_ids.difference(*(p.input_ids for p in peers))),
                       ("feature", new.features.keys() - set().union(*(p.features for p in peers)))):
        reports.extend(f"{kind} 0x{i:02x}" for i in sorted(keys))
    added.extend(reports)
    details.append("Additional reports: " + (", ".join(reports) or "none"))
    for name, key in (("pages.jsonl", "pages"), ("settings.jsonl", "controls"), ("settings writes", "writes")):
        if getattr(new, key) > max(getattr(p, key) for p in peers):
            added.append(f"{name}: added")
    prior = set().union(*(p.outcomes for p in peers))
    if conflicts(new, peers):
        investigate.append("conflicting answers to the same write")
    elif new.outcomes.keys() - prior:
        added.append("reactions.jsonl: added")
    if new.states and all(new.states != p.states for p in peers):
        added.append("sensor or output state")
    for field, values in new.samples.items():
        before = sorted({field.show(p.samples[field]) for p in peers if field in p.samples})
        details.append(f"{field.label}: {', '.join(before) or 'unknown'} → {field.show(values)}")
        if extends(field, values, peers):
            added.append(f"{field.label} range")
    if not new.samples:
        details.append("Sensor ranges: not decoded")
    periods = sorted({p.period for p in peers if p.intervals})
    if new.intervals:
        details.append(f"Period: {', '.join(map(str, periods)) or 'unknown'} → {new.period} ms")
        if all(abs(new.period - ms) > max(5, ms * 0.1) for ms in periods):
            added.append("reporting interval")
    return details, added, investigate


def review(new, others, independent=False):
    """Independence is a reviewer assertion. Never infer provenance from a serial or a match."""
    name = new.folder.name
    same = [p for p in others if p.model == new.model]
    peers = [p for p in same if p.firmware == new.firmware]
    if not peers:
        details = ["0 existing with this firmware",
                   f"{new.count} status reports, {new.pages} page layouts, {new.controls} controls"]
        if same and all(p.layout != new.layout for p in same):
            return Review(name, "KEEP + INVESTIGATE", "new firmware and report layout", details)
        return Review(name, "KEEP", "new firmware" if same else "new model", details)
    details, added, investigate = differences(new, peers)
    if any(new.duplicate(p) for p in peers):
        return Review(name, "BLOCK", "exact duplicate", details)
    if any(new.unit == p.unit for p in peers):
        return Review(name, "BLOCK", "unit already in use, check for an overwrite", details)
    if investigate:
        return Review(name, "KEEP + INVESTIGATE", ", ".join(investigate + added), details)
    if added:
        return Review(name, "KEEP", f"unit {new.unit} adds " + ", ".join(added), details)
    if not new.samples or not new.intervals:
        return Review(name, "REVIEW", "insufficient decoded readings", details)
    if any(i != new.device["settings"] and all(p.features.get(i) != value for p in peers)
           for i, value in new.features.items()):
        return Review(name, "REVIEW", "undecoded feature changes", details)
    if independent:
        return Review(name, "CORROBORATE", "record the independent source without another copy", details)
    return Review(name, "SKIP", "already covered within review tolerances", details)


def existing(old, new):
    name = old.folder.name
    if new is None:
        return Review(name, "BLOCK", "recording removed", [])
    if new.files == old.files:
        return None
    details, added, investigate = differences(new, [old])
    if any(new.files.get(k) != v for k, v in old.files.items()):
        return Review(name, "BLOCK", "existing files replaced or removed", details)
    if not added and not investigate:
        return Review(name, "REVIEW", "check added files for useful evidence", details)
    return Review(name, "SUPPLEMENT", "confirm this supplement came from the same device", details + added + investigate)


def by_hand(new, base):
    """A folder made by hand has no device.json, so the catalogue does not list it. Its name is taken all the same."""
    there = base / new.folder.name
    if there.exists() and there.resolve() != new.folder.resolve():
        return Review(new.folder.name, "BLOCK", "the folder is taken, use the next unit", [])
    return None


def submissions(base, root=recorded.FIXTURES):
    previous, current = catalogue(base), catalogue(root)
    if not previous:
        raise ValueError("no recordings found in the base fixtures directory")
    for name, old in previous.items():
        result = existing(old, current.get(name))
        if result:
            yield result
            if result.action != "BLOCK":
                previous[name] = current[name]
    for name, new in current.items():
        if name not in previous:
            yield by_hand(new, base) or review(new, previous.values())
            previous[name] = new


def summary(results):
    """Markdown for the Actions summary. All labels come from the simulator."""
    if not results:
        return ["No recording changes."]
    totals = Counter(result.action for result in results)
    lines = ["## Recording review", "", " · ".join(f"**{count} {action}**" for action, count in sorted(totals.items())),
             "", "| Recording | Recommendation | Evidence |", "|---|---|---|"]
    for result in results:
        lines.append(f"| `{result.name}` | **{result.action}** | {result.reason} |")
    for result in results:
        if result.details:
            lines += ["", f"### `{result.name}`", ""]
            lines.extend(f"- {line}" for line in result.details)
    lines += ["", "Only BLOCK fails the comparison. Confirm the source before supplementing a unit."]
    return lines


def changes(base, root=recorded.FIXTURES, markdown=False):
    results = list(submissions(base, root))
    lines = summary(results) if markdown else [line for result in results for line in result.lines()]
    return lines or ["No recording changes."], any(result.action == "BLOCK" for result in results)


def compare(folder=None, base=None, independent=False, markdown=False):
    if markdown and folder is not None:
        raise ValueError("--summary needs --base without a folder")
    if folder is None:
        if base is None or independent:
            raise ValueError("supply a recording folder, or --base alone to compare all changes")
        return changes(base, markdown=markdown)
    others = catalogue(base or recorded.FIXTURES)
    new = Recording(folder)
    old = others.get(folder.name)
    if old and old.folder.resolve() == folder.resolve():
        del others[folder.name]
    elif old:
        result = existing(old, new)
        if result is None:
            return ["No recording changes."], False
        if result.action == "BLOCK":
            result.reason = "overwrite of an existing recording"
        return result.lines(), result.action == "BLOCK"
    result = by_hand(new, base or recorded.FIXTURES) or review(new, others.values(), independent)
    return result.lines(), result.action == "BLOCK"
