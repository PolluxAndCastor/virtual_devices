"""Reads and writes `reactions.jsonl`: what a device did after each write of a test. `fixtures/README.md` lists the keys.

`playback.RecordedDevice` answers from it, and `check` sends every write again.
"""

import json
import re
from dataclasses import dataclass

from devices.octo.reports import checksum_ok, sealed
from . import recorded

TESTS = ("drives", "expiry", "store", "range", "steps", "holds", "jumps", "boost", "control", "override", "name", "offset",
         "limits", "flow", "preset", "sensor", "feed", "same", "pump-stop", "restore")
ANSWERS = "ok", "refused", "none"
HEAD = {"reactions", "collector", "recorded"}
KEYS = {"test", "step", "at", "write", "answer", "took", "read", "status"}


@dataclass
class Step:
    """One write with whole reports: what was sent, what a read gave back, and the status reports that followed."""

    test: str
    step: int
    at: int
    kind: str
    data: bytes
    answer: str
    took: int
    read: bytes | None
    status: list

    def stored(self):
        """What the device holds afterwards: what a read gave back, else what was sent if it was taken."""
        return self.read if self.read is not None else self.data if self.answer == "ok" else None


def in_force(state, kind, data, own, save):
    """The settings, names and packets in force after a write, {(kind, ID): data}. What the folder itself holds is left
    out, and the save command changes nothing."""
    if data is None or data == save:
        return state
    state = {place: old for place, old in state.items() if place != (kind, data[0])}
    return state if kind == "feature" and data == own.get(data[0]) else state | {(kind, data[0]): data}


def befores(steps, own, save):
    """What was in force before each step."""
    states = [{}]
    for step in steps:
        states.append(in_force(states[-1], step.kind, step.stored(), own, save))
    return states[:-1]


def differences(old, new):
    """Runs [offset, old, new] of the bytes that differ."""
    found, n = [], 0
    while n < len(new):
        end = n
        while end < len(new) and old[end] != new[end]:
            end += 1
        if end > n:
            found.append([n, old[n:end].hex(), new[n:end].hex()])
        n = end + 1
    return found


def body(report):
    """A report without the checksum it carries."""
    return report[:-2] if checksum_ok(report) else report


def changed(old, runs):
    """The report with these runs in it, sealed again if it carries a checksum."""
    limit = len(body(old))
    for offset, was, new in runs:
        if not 0 <= offset <= limit - len(new) // 2 or old[offset:offset + len(was) // 2].hex() != was or len(was) != len(new):
            raise ValueError(f"the bytes from {offset} on are not what the write says")
    new = recorded.patch(old, runs, 2)
    return sealed(new) if checksum_ok(old) else new


def read(folder):
    """The first line and every step."""
    features, last, steps, at = recorded.features(folder), None, [], 0
    lines = (folder / "reactions.jsonl").read_text().splitlines()
    head = json.loads(lines[0])
    if head.keys() != HEAD or head["reactions"] != 1 or not re.fullmatch(r"\d{4}-\d\d-\d\d", head["recorded"]):
        raise ValueError("reactions.jsonl does not start with its version, collector and date")
    for number, line in enumerate(lines[1:], 2):
        try:
            entry = json.loads(line)
            if entry.keys() != KEYS or entry["test"] not in TESTS or entry["answer"] not in ANSWERS or entry["at"] < at:
                raise ValueError("a key, test name, answer or time is not one of the format")
            at, write = entry["at"], entry["write"]
            if write["kind"] not in ("feature", "bulk", "output"):
                raise ValueError(f"no write goes out as {write['kind']!r}")
            if write["kind"] == "feature" and write["id"] in features:
                data = changed(features[write["id"]], write["runs"])
            else:
                data = bytes.fromhex(write["data"])
            if data[:1] != bytes([write["id"]]):
                raise ValueError("the packet does not start with its ID")
            back = {"same": data, "none": None}[entry["read"]] if isinstance(entry["read"], str) else changed(data, entry["read"])
            status = []
            for ms, what in entry["status"]:
                last = recorded.patched(last, what)
                status.append((ms, last))
            steps.append(Step(entry["test"], entry["step"], at, write["kind"], data, entry["answer"], entry["took"], back, status))
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError(f"reactions.jsonl line {number}: {error!r}") from None
    return head, steps


def write(folder, steps, collector, day):
    """Write the file beside the reports in `folder` that its writes refer to."""
    features, last = recorded.features(folder), None
    lines = [{"reactions": 1, "collector": collector, "recorded": day}]
    for step in steps:
        id_ = step.data[0]
        if step.kind == "feature" and id_ in features:
            sent = {"kind": "feature", "id": id_, "runs": differences(body(features[id_]), body(step.data))}
        else:
            sent = {"kind": step.kind, "id": id_, "data": step.data.hex()}
        back = "none" if step.read is None else "same" if step.read == step.data else differences(body(step.data), body(step.read))
        status = []
        for ms, report in step.status:
            same = last is not None and len(last) == len(report)
            status.append([ms, [[at, new] for at, _, new in differences(last, report)] if same else report.hex()])
            last = report
        lines.append({"test": step.test, "step": step.step, "at": step.at, "write": sent, "answer": step.answer,
                      "took": step.took, "read": back, "status": status})
    (folder / "reactions.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))
