"""Records a real Aqua Computer device, so that virtual_devices can play a copy of it."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "local" / "recorder"


class Stop(Exception):
    """A person has something to do before the recorder can go on."""
