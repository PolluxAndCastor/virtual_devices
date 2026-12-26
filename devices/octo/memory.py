import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from . import fixture
from .reports import (
    NAMES_LEN,
    SAVE_LEN,
    SAVE_REPORT,
    SETTINGS_LEN,
    Settings,
    build_names,
    checksum_ok,
)

FACTORY_NAMES: tuple[str, ...] = (
    tuple(f"Fan {n} " for n in range(1, 9))
    + tuple(f"LED Controller {n}" for n in range(1, 13))
    + tuple(f"Sensor {n}" for n in range(1, 5))
    + ("Flow", " ")
    + tuple(f"Soft. Sensor {n}" for n in range(1, 17))
)

STEP_MS = 1_200_000
STEP_SECONDS = 1200
OLDER_KEPT = 8
PROFILE = 0x65C
STRUCTURE = 2


def factory_names_report() -> bytes:
    return build_names(FACTORY_NAMES, fixture("feature-08.bin"))


def stored_checksum(report: bytes) -> int:
    return int.from_bytes(report[-2:], "big")


@dataclass
class Flash:
    settings: bytes
    names: bytes
    starts: int
    operating_seconds: int
    names_valid: bool = True
    older: list[bytes] = field(default_factory=list)

    @classmethod
    def from_dump(cls, settings: bytes | None = None, names: bytes | None = None) -> "Flash":
        status = fixture("input-01.bin")
        return cls(
            settings=bytes(settings or fixture("feature-03.bin")),
            names=bytes(names or fixture("feature-08.bin")),
            starts=int.from_bytes(status[0x18:0x1C], "big"),
            operating_seconds=int.from_bytes(status[0x1C:0x20], "big"),
        )

    @classmethod
    def load(cls, path: Path) -> "Flash":
        data = json.loads(Path(path).read_text())
        return cls(
            settings=bytes.fromhex(data["settings"]),
            names=bytes.fromhex(data["names"]),
            starts=int(data["starts"]),
            operating_seconds=int(data["operating_seconds"]),
            names_valid=bool(data.get("names_valid", True)),
            older=[bytes.fromhex(old) for old in data.get("older", [])],
        )

    def store(self, path: Path) -> None:
        path = Path(path)
        data = {
            "settings": self.settings.hex(),
            "names": self.names.hex(),
            "starts": self.starts,
            "operating_seconds": self.operating_seconds,
            "names_valid": self.names_valid,
            "older": [old.hex() for old in self.older],
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_name(path.name + ".partial")
        partial.write_text(json.dumps(data, indent=1) + "\n")
        os.replace(partial, path)


@dataclass(frozen=True)
class Rules:
    check_length: bool = True
    check_checksum: bool = True
    check_structure: bool = True
    save_exact: bool = True
    feature_save: bool = True
    checksum_rule: str = "seen"
    checksum_delay_ms: int = 0


class Memory:
    flash: Flash
    settings: bytes
    names: bytes
    parsed: Settings

    def __init__(self, flash: Flash, rules: Rules = Rules(), path: Path | None = None):
        if rules.checksum_rule not in ("seen", "save-only"):
            raise ValueError(f"no checksum rule {rules.checksum_rule!r}")
        self.flash = flash
        self.rules = rules
        self.path = None if path is None else Path(path)
        self.powered = False
        self._load(flash.settings, flash.names, 0)

    def _load(self, settings: bytes, names: bytes, now_ms: int) -> None:
        self._set_settings(settings)
        self.names = bytes(names)
        self.powered_at_ms = now_ms
        self.operating_at_power_on = self.flash.operating_seconds
        self.shown_checksum = stored_checksum(self.settings)
        self.pending_checksum: tuple[int, int] | None = None

    def _set_settings(self, settings: bytes) -> None:
        self.settings = bytes(settings)
        self.parsed = Settings.parse(self.settings)

    def _store(self) -> None:
        if self.path is not None:
            self.flash.store(self.path)

    def power_on(self, now_ms: int, old_settings: bool = False, factory_names: bool = False) -> None:
        flash = self.flash
        if factory_names or not flash.names_valid:
            flash.names = factory_names_report()
            flash.names_valid = True
        settings = flash.older[-1] if old_settings and flash.older else flash.settings
        flash.starts += 1
        flash.operating_seconds += 1
        self._load(settings, flash.names, now_ms)
        self.powered = True
        self._store()

    def power_cut(self, now_ms: int) -> None:
        if self.powered:
            self.tick(now_ms)
        self.powered = False
        self._store()

    def _write_ok(self, report: bytes, report_id: int, length: int) -> bool:
        if not report or report[0] != report_id:
            return False
        if self.rules.check_length and len(report) != length:
            return False
        return not self.rules.check_checksum or checksum_ok(report)

    def accepts_settings(self, report: bytes) -> bool:
        if not self._write_ok(report, 0x03, SETTINGS_LEN):
            return False
        if self.rules.check_structure and int.from_bytes(report[1:3], "big") != STRUCTURE:
            return False
        return len(report) > PROFILE

    def write_settings(self, report: bytes, now_ms: int) -> bool:
        report = bytes(report)
        if not self.accepts_settings(report):
            return False
        if self.rules.checksum_rule == "seen":
            self.shown_checksum = stored_checksum(self.settings)
            self.pending_checksum = None
        self._set_settings(report)
        return True

    def write_names(self, report: bytes, now_ms: int) -> bool:
        report = bytes(report)
        if not self._write_ok(report, 0x08, NAMES_LEN):
            return False
        self.names = report
        if self.flash.names_valid:
            self.flash.names_valid = False
            self._store()
        return True

    def save(self, report: bytes, now_ms: int) -> bool:
        report = bytes(report)
        if self.rules.save_exact:
            if report != SAVE_REPORT:
                return False
        elif len(report) != SAVE_LEN or report[0] != 0x02:
            return False
        flash = self.flash
        if flash.settings != self.settings:
            flash.older = (flash.older + [flash.settings])[-OLDER_KEPT:]
            flash.settings = self.settings
        flash.names = self.names
        flash.names_valid = True
        self.pending_checksum = (stored_checksum(self.settings), now_ms + self.rules.checksum_delay_ms)
        self._store()
        return True

    def tick(self, now_ms: int) -> None:
        if not self.powered:
            return
        if self.pending_checksum is not None and now_ms >= self.pending_checksum[1]:
            self.shown_checksum = self.pending_checksum[0]
            self.pending_checksum = None
        operating = self.operating_seconds(now_ms)
        if operating != self.flash.operating_seconds:
            self.flash.operating_seconds = operating
            self._store()

    def saved_checksum(self, now_ms: int) -> int:
        if self.pending_checksum is not None and now_ms >= self.pending_checksum[1]:
            return self.pending_checksum[0]
        return self.shown_checksum

    def uptime(self, now_ms: int) -> int:
        return max(0, now_ms - self.powered_at_ms) // 100

    def starts(self) -> int:
        return self.flash.starts

    def operating_seconds(self, now_ms: int) -> int:
        if not self.powered:
            return self.flash.operating_seconds
        steps = max(0, now_ms - self.powered_at_ms) // STEP_MS
        return self.operating_at_power_on + STEP_SECONDS * steps

    def profile(self) -> int:
        return self.settings[PROFILE]
