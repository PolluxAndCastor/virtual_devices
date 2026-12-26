"""Combinations of devices that `serve --setup` starts together: three reported ones, and one file per person's run
in `setups/`. The files also hold what the person said about the outputs. `fixtures/README.md` lists the keys."""

import json
from pathlib import Path

from . import recorded

FOLDER = Path(__file__).resolve().parent.parent / "setups"
REPORTED = {
    "aquabus": ("aquaero6", "quadro"),
    "dual-pump": ("d5next", "d5next", "leakshield", "highflow"),
    "vision-loop": ("highflow", "octo:1020", "vision"),
}


def names(root=FOLDER):
    return [*REPORTED, *(path.stem for path in sorted(root.glob("*.json")) if path.stem not in REPORTED)]


def specs(name, root=FOLDER):
    """The devices of a setup as `serve` takes them."""
    if name in REPORTED:
        return REPORTED[name]
    if name not in names(root):
        raise ValueError(f"unknown setup {name!r}, choose from {', '.join(names(root))}")
    return [spec(device["folder"]) for device in json.loads((root / f"{name}.json").read_text())["devices"]]


def spec(folder):
    path = recorded.FIXTURES / folder
    if path.parent != recorded.FIXTURES or not (path / "device.json").is_file():
        raise ValueError(f"there is no recording {folder!r}")
    key, firmware, unit = recorded.identity(recorded.about(path))
    return f"{key}:{firmware}" + (f":{unit}" if unit > 1 else "")
