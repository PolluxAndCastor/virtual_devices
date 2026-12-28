"""Generate the contributor catalogue from public recordings, never from local recorder state."""

import re
import subprocess
from statistics import median

from . import recorded
from .evidence import catalogue
from .models import CATALOG, profile

DOCUMENT = recorded.FIXTURES.parent / "docs" / "coverage.md"


def title(key):
    # Only display names from the simulator's own profiles. Recorded strings can be personal.
    return "farbwerk USB" if key == "farbwerk_usb" else profile(key)["name"]


def ids(numbers):
    return ", ".join(f"0x{n:02x}" for n in sorted(numbers)) or "—"


def revision(r):
    return "unknown" if r.firmware is None else str(r.firmware)


def wishlist(records, manual):
    """Priority is editorial. Each request depends on gaps in the current public recordings."""
    rows = []
    unseen = set(CATALOG) - {r.model for r in records}
    if manual:
        unseen.discard("octo")
    if unseen:
        rows.append(("High", ", ".join(sorted(map(title, unseen))), "First recording of each model"))
    groups = {}
    for r in records:
        groups.setdefault((r.model, r.firmware), []).append(r)
    for (model, _), peers in groups.items():
        label = f"{title(model)} {revision(peers[0])}"
        missing = set.intersection(*(r.missing for r in peers))
        if missing:
            rows.append(("High", label, f"Missing features {ids(missing)}, if returned by the recorder"))
        if not any(r.pages for r in peers):
            rows.append(("High", label, "Windows software pages and controls if already accessible"))
        elif not any(r.controls for r in peers):
            rows.append(("High", label, "Control mappings from the Windows software"))
        samples = {}
        for r in peers:
            for field, values in r.samples.items():
                samples.setdefault(field.label, set()).update(values - {None})
        if model == "highflow":
            if samples.get("External probe") == set():
                rows.append(("High", label, "An existing setup with an external temperature probe"))
            flow = samples.get("Flow", set())
            if flow and min(flow) < 500 and max(flow) > 1500 and not any(500 <= v <= 1500 for v in flow):
                rows.append(("Medium", label, "An existing setup in the gap from 50 to 150 l/h"))
        if model == "d5next" and samples.get("Fan") == {0}:
            rows.append(("Medium", label, "A setup already reporting a nonzero fan speed"))
        if model == "leakshield" and samples.get("Flow feed") == set():
            rows.append(("Medium", label, "An existing setup with a flow feed"))
    rows += [("Medium", "Any model", "Other firmware already installed or an unrepresented configuration"),
             ("Low", "Covered conditions", "Independent confirmation with a public reference, without a repeat upload")]
    return sorted(rows, key=lambda row: ("High", "Medium", "Low").index(row[0]))


def details(r):
    heading = f"### {title(r.model)} {revision(r)} · unit {r.unit}"
    if r.hardware is not None:
        heading += f" · hardware {r.hardware}"
    lines = [heading, ""]
    if r.intervals:
        lines.append(f"Median interval {median(r.intervals):g} ms. Observed intervals {min(r.intervals)}–{max(r.intervals)} ms.")
    else:
        lines.append("Period unknown.")
    lines.append(f"Status ID 0x{r.device['status']['id']:02x}. Feature reports {ids(r.features)}.")
    if r.missing:
        lines.append(f"Missing feature reports {ids(r.missing)}.")
    if r.config:
        lines += ["", "**Configuration**", ""]
        lines += [f"- {name} — {value}" for name, value in r.config.items()]
    lines += ["", "**Operating ranges**", ""]
    lines += [f"- {field.label} — {field.show(values)}" for field, values in r.samples.items()] or ["Readings remain **open**."]
    if r.outcomes:
        tests = sorted({key[0] for key in r.outcomes})
        lines += ["", "Recorded reaction tests include " + ", ".join(tests) + "."]
    return lines + [""]


def generate(root=recorded.FIXTURES):
    units = list(catalogue(root).values())
    units.sort(key=lambda r: (r.model, revision(r), r.unit))
    manual = (root / "octo-1021" / "input-01.bin").is_file()
    lines = [
        "# Recording coverage", "",
        "Check what your setup would add before you [record a device](recording.md).",
        "Keep recordings that add coverage. [Compare a submission](../fixtures/README.md#comparing-submissions)",
        "to see what differs from the recordings already here.", "",
        "## What would help", "",
        "Use the read-only recorder on your existing setup. Leave firmware, wiring and settings alone.",
        "Priorities are **assumed** for review. Missing data may be unavailable on a particular unit.", "",
        "| Priority | Model | Useful contribution |", "|---|---|---|",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in wishlist(units, manual))
    lines += [
        "", "## Recorded units", "",
        "Each link points to one **seen** recording. Unit numbers are local playback choices.",
        "Pages count layouts, including alternative states. Controls include dialogs. Changes count",
        "controls that altered the recorder's copy. Only separate reaction files describe responses",
        "to writes. A dash means there is no such evidence in this recording.", "",
        "| Model | Firmware | Unit | Status reports | Settings | Pages | Controls | Changes | Distinct reaction steps |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in units:
        values = [f"[{title(r.model)}](../fixtures/{r.folder.name}/)", revision(r), r.unit, r.count,
                  f"{len(r.settings)} B" if r.settings else "—", r.pages, r.controls, r.writes, len(r.outcomes)]
        lines.append("| " + " | ".join(str(v or "—") for v in values) + " |")
    if manual:
        lines += ["", "## Earlier OCTO evidence", "",
                  "The [manual OCTO 1021 dump](../fixtures/octo-1021/) holds **seen** descriptors, settings",
                  "and one status report. The [bench](../bench/README.md) documents **measured** responses",
                  "including fan and pump speed changes. [Golden vectors](fidelity.md#evidence-and-sources) include test cases",
                  "with their own evidence marks. These sources are separate from the recorder inventory."]
    lines += ["", "## Reading the data", "",
              "Intervals are **measured** between status reports. Ranges are **decoded** from the",
              "[model layouts](models.md), including **reported** fields. Endpoints describe each",
              "recording separately. Intermediate values may never have occurred. Zero rpm does not",
              "establish that a header is empty. Name reports and display report `0x0c` are not in feature lists.",
              "Missing features are advertised on the primary interface but absent from the capture.",
              "A report left out because it is private does not count as missing.",
              "See [simulated behaviour and its limits](fidelity.md) for the OCTO and [models](models.md)",
              "for other profiles. Unmeasured responses remain **open**.", ""]
    for r in units:
        lines.extend(details(r))
    lines.append("Generated with `python3 -m virtual_devices coverage --write`.")
    return "\n".join(lines) + "\n"


def recordings_only(since, folder):
    """Whether nothing outside `fixtures/` and `setups/` changed since a commit. Any file there counts, also one that is no
    part of a recording."""
    changed = subprocess.run(["git", "-C", folder, "diff", "--name-only", "--no-renames", "-z", since, "HEAD"],
                             check=True, stdout=subprocess.PIPE).stdout.split(b"\0")[:-1]
    return bool(changed) and all(name.startswith((b"fixtures/", b"setups/")) for name in changed)


def refresh_badges(text, profiles, units):
    for label, count in (("device profiles", profiles), ("recorded units", units)):
        slug = label.replace(" ", "%20")
        pattern = rf"({label}: )\d+(\]\(https://img\.shields\.io/badge/{slug}-)\d+(?=-)"
        text, matches = re.subn(pattern, rf"\g<1>{count}\g<2>{count}", text)
        if matches != 1:
            raise ValueError(f"Expected one {label} badge in README.md")
    return text


def run(write=False, check=False, path=DOCUMENT, since=None):
    """Those who send with the device collector cannot update the catalogue. With `since`, a change of nothing outside
    `fixtures/` and `setups/` may leave it stale."""
    if since and not check:
        raise ValueError("--since needs --check")
    text = generate()
    files = {path: text.encode()}
    if path == DOCUMENT and (write or check):
        readme = path.parent.parent / "README.md"
        files[readme] = refresh_badges(readme.read_text(encoding="utf-8"), len(CATALOG),
                                      len(catalogue(recorded.FIXTURES))).encode()
    if write:
        for target, data in files.items():
            target.write_bytes(data)
    elif check:
        if any(not target.is_file() or target.read_bytes() != data for target, data in files.items()):
            if since and recordings_only(since, path.parent):
                print("Notice for the maintainer: the catalogue or README counts need updating. The contributor "
                      "need not update it.\nCI does not check that every file in fixtures/ and setups/ belongs there. Look at the "
                      "list of files before you merge.\nWhen merging, run python3 -m virtual_devices coverage --write and commit the changes.")
                return 0
            print("Recording catalogue or README counts are stale. Run python3 -m virtual_devices coverage --write")
            return 1
        print("Recording catalogue is current.")
    else:
        print(text, end="")
    return 0
