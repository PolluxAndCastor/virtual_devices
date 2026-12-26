#!/usr/bin/env python3
"""Read a Linux usbmon pcap (link type 220, as QEMU's usb-redir pcap= writes) of an OCTO.

  vm/usbpcap.py summary FILE           enumeration requests, report traffic, rates, stalls
  vm/usbpcap.py list FILE [--all]      one line per completed transfer (--all: submissions too)
  vm/usbpcap.py writes FILE OUTDIR     every SET_REPORT and bulk OUT payload as a file, in order

Times are seconds from the first packet. QEMU logs every failed transfer, a stall included, as
-121, and leaves the old buffer in its data.
"""

import argparse
import collections
import statistics
import struct
import sys
from pathlib import Path

REQUESTS = {0x00: "GET_STATUS", 0x01: "CLEAR_FEATURE", 0x03: "SET_FEATURE", 0x05: "SET_ADDRESS",
            0x06: "GET_DESCRIPTOR", 0x08: "GET_CONFIGURATION", 0x09: "SET_CONFIGURATION",
            0x0A: "GET_INTERFACE", 0x0B: "SET_INTERFACE"}
HID = {0x01: "GET_REPORT", 0x02: "GET_IDLE", 0x03: "GET_PROTOCOL", 0x09: "SET_REPORT", 0x0A: "SET_IDLE",
       0x0B: "SET_PROTOCOL"}
DESCRIPTORS = {1: "device", 2: "configuration", 3: "string", 6: "qualifier", 7: "other-speed", 15: "BOS",
               0x22: "HID report", 0x21: "HID"}
REPORT_TYPES = {1: "input", 2: "output", 3: "feature"}
BULK = {0x04: "software sensors", 0x0C: "overrides", 0x0A: "sound", 0x0B: "screen", 0xC8: "query"}


class Packet:
    __slots__ = ("id", "kind", "xfer", "ep", "bus", "dev", "setup", "time", "status", "length", "data")


def packets(path):
    blob = Path(path).read_bytes()
    if len(blob) < 24:
        sys.exit("truncated pcap header")
    magic = struct.unpack_from("<I", blob)[0]
    if magic not in (0xA1B2C3D4, 0xA1B23C4D):
        sys.exit("not a little-endian pcap file")
    nano = magic == 0xA1B23C4D
    link = struct.unpack_from("<I", blob, 20)[0]
    if link not in (189, 220):
        sys.exit("not a usbmon pcap (link type 189 or 220)")
    header = 64 if link == 220 else 48
    offset, start = 24, None
    while offset < len(blob):
        if offset + 16 > len(blob):
            sys.exit(f"truncated packet header at byte {offset}")
        sec, frac, caplen, _ = struct.unpack_from("<IIII", blob, offset)
        if caplen < header or offset + 16 + caplen > len(blob):
            sys.exit(f"truncated usbmon packet at byte {offset}")
        record = blob[offset + 16:offset + 16 + caplen]
        offset += 16 + caplen
        p = Packet()
        (p.id, kind, p.xfer, ep, p.dev, p.bus, flag_setup, _flag_data, _ts, _us, p.status, p.length,
         captured) = struct.unpack_from("<QBBBBHccqiiII", record)
        p.kind = chr(kind)
        p.ep = ep
        p.setup = record[40:48] if flag_setup == b"\0" else None
        # QEMU stores the whole record size as len_cap.
        p.data = record[header:header + min(captured, len(record) - header)]
        moment = sec + frac / (1e9 if nano else 1e6)
        start = moment if start is None else start
        p.time = moment - start
        yield p


def describe_setup(setup):
    bm, req, value, index, length = struct.unpack("<BBHHH", setup)
    kind = (bm >> 5) & 3
    recipient = ("device", "interface", "endpoint", "other")[min(bm & 31, 3)]
    if kind == 0:
        name = REQUESTS.get(req, f"request {req:#04x}")
        if req == 0x06:
            dtype, dindex = value >> 8, value & 0xFF
            name += f" {DESCRIPTORS.get(dtype, hex(dtype))}" + (f" {dindex:#04x}" if dtype == 3 or dindex else "")
            if dtype == 3 and dindex:
                name += f" lang {index:#06x}"
        elif req in (0x09, 0x0B, 0x03, 0x01):
            name += f" {value}"
    elif kind == 1 and (bm & 31) == 1:
        name = HID.get(req, f"class {req:#04x}")
        if req in (0x01, 0x09):
            name += f" {REPORT_TYPES.get(value >> 8, value >> 8)} {value & 0xFF:#04x}"
        elif req == 0x0A:
            name += f" {value >> 8}"
        name += f" if{index}"
    elif kind == 2:
        name = f"vendor {req:#04x} value {value:#06x} index {index:#06x}"
    else:
        name = f"class {req:#04x}"
    return f"{name} ({recipient}, wLength {length})"


def transfers(path):
    """Completed transfers with their submission's setup and OUT data, in completion order."""
    pending = collections.defaultdict(collections.deque)
    for p in packets(path):
        key = (p.bus, p.dev, p.id, p.xfer, p.ep)
        if p.kind == "S":
            # QEMU queues controls with id 0 and repeats an interrupt submission while polling.
            # It reuses a bulk id only after that transfer ended, though it may log no completion.
            if p.xfer == 3 and p.id:
                pending[key].clear()
            if p.xfer != 1 or not p.id or not pending[key]:
                pending[key].append(p)
            continue
        if p.kind not in ("C", "E"):
            continue
        queue = pending.get(key)
        sub = queue.popleft() if queue else None
        if queue is not None and not queue:
            del pending[key]
        setup = sub.setup if sub is not None else None
        incoming = bool((setup[0] if setup is not None else p.ep) & 0x80)
        failed = p.kind == "E" or p.status != 0
        if incoming:
            data = b"" if failed else p.data
        else:
            data = sub.data if sub else b""
        yield {"time": p.time, "start": sub.time if sub else p.time, "xfer": p.xfer, "ep": p.ep & 0x7F,
               "in": incoming, "setup": setup, "status": p.status, "submitted": sub.length if sub else None,
               "length": p.length, "data": bytes(data), "error": failed}


def label(t):
    if t["xfer"] == 2 and t["setup"] is not None:
        return describe_setup(t["setup"])
    if t["xfer"] == 3:
        if not t["in"] and t["data"]:
            size = len(t["data"]) if t["submitted"] is None else t["submitted"]
            return f"bulk OUT ep{t['ep']} {BULK.get(t['data'][0], hex(t['data'][0]))} ({size} bytes)"
        return f"bulk {'IN' if t['in'] else 'OUT'} ep{t['ep']} ({t['length']} bytes)"
    if t["xfer"] == 1:
        return f"interrupt {'IN' if t['in'] else 'OUT'} ep{t['ep']} ({t['length']} bytes)"
    return f"type {t['xfer']} ep{t['ep']}"


def status_text(t):
    if t["status"] == 0:
        return "error" if t["error"] else "ok"
    return {-32: "STALL", -121: "STALL/error", -2: "unlinked", -104: "reset", -108: "shutdown",
            -71: "proto"}.get(t["status"], str(t["status"]))


def summary(args):
    items = list(transfers(args.file))
    if not items:
        sys.exit("no completed transfers")
    print(f"{len(items)} completed transfers over {items[-1]['time']:.1f} s")
    print("\nControl requests other than HID reports, in order (time, request, answer):")
    for t in items:
        if t["xfer"] == 2 and t["setup"] is not None:
            req = t["setup"][1]
            hid = (t["setup"][0] >> 5) & 3 == 1 and req in (0x01, 0x09)
            if not hid:
                print(f"  {t['time']:9.3f}  {label(t)}: {status_text(t)}, {len(t['data'])} bytes"
                      + (f" {t['data'][:24].hex(' ')}" if t["data"] and not t["setup"][0] & 0x80 else ""))
    counts = collections.Counter()
    times = collections.defaultdict(list)
    stalls = collections.Counter()
    for t in items:
        key = label(t).split(" (")[0]
        counts[key] += 1
        times[key].append(t["time"])
        if t["error"]:
            stalls[f"{key}: {status_text(t)}"] += 1
    print("\nAll transfers by kind (count, first, last, median gap):")
    for key, n in counts.most_common():
        ts = times[key]
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        median = f"{statistics.median(gaps):.3f}" if gaps else "-"
        print(f"  {n:6d}  {ts[0]:9.3f}  {ts[-1]:9.3f}  {median:>8}  {key}")
    if stalls:
        print("\nNot ok:")
        for key, n in stalls.most_common():
            print(f"  {n:6d}  {key}")


def listing(args):
    if args.all:
        for p in packets(args.file):
            setup = describe_setup(p.setup) if p.setup else ""
            print(f"{p.time:9.3f} {p.kind} type{p.xfer} ep{p.ep:#04x} st{p.status} len{p.length} {setup} "
                  f"{p.data[:16].hex(' ')}")
        return
    for t in transfers(args.file):
        print(f"{t['time']:9.3f} {(t['time'] - t['start']) * 1000:7.1f}ms {status_text(t):7} {label(t)} "
              f"{t['data'][:16].hex(' ')}")


def writes(args):
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)
    n = 0
    for t in transfers(args.file):
        setup = t["setup"]
        is_set_report = setup is not None and setup[0] == 0x21 and setup[1] == 0x09
        is_bulk_out = t["xfer"] == 3 and not t["in"] and t["submitted"] is not None
        if not (is_set_report or is_bulk_out):
            continue
        expected = struct.unpack_from("<H", setup, 6)[0] if is_set_report else t["submitted"]
        if len(t["data"]) != expected:
            sys.exit(f"truncated write at {t['time']:.3f} s: {len(t['data'])} of {expected} bytes")
        n += 1
        status = status_text(t).replace("/", "-")
        if is_set_report:
            value = struct.unpack_from("<H", setup, 2)[0]
            name = f"{n:04d}-{t['time']:.3f}-set-{REPORT_TYPES.get(value >> 8, 'x')}-{value & 0xFF:02x}-{status}.bin"
        else:
            kind = t["data"][:1].hex() or "empty"
            name = f"{n:04d}-{t['time']:.3f}-bulk-{kind}-{status}.bin"
        (out / name).write_bytes(t["data"])
    print(f"{n} writes to {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("summary")
    p.add_argument("file")
    p.set_defaults(func=summary)
    p = sub.add_parser("list")
    p.add_argument("file")
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=listing)
    p = sub.add_parser("writes")
    p.add_argument("file")
    p.add_argument("outdir")
    p.set_defaults(func=writes)
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
