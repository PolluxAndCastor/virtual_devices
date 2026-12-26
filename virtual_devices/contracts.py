import json
import struct

from devices.octo.reports import checksum_ok, sealed
from .clock import ManualClock
from .descriptors import OK
from .models import CATALOG, create, profile


def check_report(key, name, spec, data):
    if not data or data[0] != spec["id"]:
        raise ValueError(f"{key}: missing {name} or wrong report ID")
    if "lengths" in spec:
        matches = len(data) in spec["lengths"]
    elif "length" in spec:
        matches = len(data) == spec["length"]
    else:
        matches = len(data) >= spec["min_length"]
    if not matches:
        raise ValueError(f"{key}: unexpected {name} length {len(data)}")
    if spec.get("checksum") == "crc16-usb" and not checksum_ok(data):
        raise ValueError(f"{key}: bad {name} checksum")
    if "structure" in spec and int.from_bytes(data[1:3], "big") != spec["structure"]:
        raise ValueError(f"{key}: wrong {name} structure")


def check_controls(key, spec):
    clock = ManualClock()
    device = create(clock, key)

    def transfer(data=None, kind=3):
        read = data is None
        code = spec["settings"]["id"] if read else data[0]
        length = spec["settings"]["length"] if read else len(data)
        setup = struct.pack("<BBBBHH", 0xa1 if read else 0x21, 1 if read else 9, code, kind, 1, length)
        response = device.control(setup, data or b"")
        if response.kind != OK:
            raise ValueError(f"{key}: refused report {code}")
        clock.advance(response.delay_ms)
        return response.data

    try:
        power = next((field for field in spec["fields"] if field["key"] == "fan{}.power"), None)
        if not power or power["count"] != spec["fans"] or power["encoding"] != "u16be":
            raise ValueError(f"{key}: invalid fan definition")
        for index in range(spec["fans"]):
            original = transfer()
            edited = bytearray(original)
            offset = power["offset"] + power["stride"] * index
            if offset < 3 or offset + 2 > len(original) - 2:
                raise ValueError(f"{key}: fan power outside report")
            for value in (power["min"], power["max"]):
                edited[offset:offset + 2] = value.to_bytes(2, "big")
                transfer(sealed(edited))
                if transfer() != sealed(edited):
                    raise ValueError(f"{key}: fan {index + 1} readback differs")
            device.restart()
            if transfer() != original:
                raise ValueError(f"{key}: unsaved settings survived")
        transfer(sealed(edited))
        clock.advance(3800)
        transfer(profile(key)["save"], 2 if spec["save"] == "output-02" else 3)
        device.restart()
        if transfer() != sealed(edited):
            raise ValueError(f"{key}: save did not persist")
    finally:
        device.close()


def verify(root):
    directory = root / "crates/coldplate-proto/definitions"
    products = {}
    for path in sorted(directory.glob("*.json")):
        spec = json.loads(path.read_text())
        if spec["product_id"] in products:
            raise ValueError(f"duplicate product ID in {path}")
        products[spec["product_id"]] = spec
    seen = set()
    channels = 0
    for key in CATALOG:
        model = profile(key)
        pid = model["pid"]
        if pid not in products:
            raise ValueError(f"{key}: no definition for {pid:04x} under {directory}")
        seen.add(pid)
        spec = products[pid]
        for name in ("status", "settings", "names"):
            if name in spec:
                check_report(key, name, spec[name], model.get(name))
        if "save" in spec:
            kind, *codes = spec["save"].split("-")
            if model.get("save_kind") != kind or not model.get("save", b"").startswith(bytes.fromhex("".join(codes))):
                raise ValueError(f"{key}: different save command")
        if key in ("octo", "quadro"):
            check_controls(key, spec)
            channels += spec["fans"]
    if set(products) != seen:
        raise ValueError(f"missing profiles for {sorted(set(products) - seen)}")
    return f"{len(CATALOG)} profiles, {len(seen)} product IDs, {channels} fan channels verified"
