"""Compare physical OCTO reports with an offline device. Never opens a USB node."""

import argparse
import json
import statistics
import struct
from collections import Counter
from pathlib import Path

from bench import octo_bench as bench
from virtual_octo import fixture
from virtual_octo.clock import ManualClock
from virtual_octo.descriptors import OK
from virtual_octo.device import STATUS_PERIOD_MS, TICK_MS, Device
from virtual_octo.reports import NO_VALUE, checksum_ok, parse_status
from vm.usbpcap import packets, transfers

GOLDEN = Path(__file__).resolve().parents[1] / "fixtures/golden/bench-1021.json"
CONTROLS = GOLDEN.with_name("controls-1021.json")
FAN = GOLDEN.with_name("fan-1021.json")
TIMING = GOLDEN.with_name("timing-1021.json")
ATTACHED = GOLDEN.with_name("attached-1021.json")
SETTLED_REPORTS = 6
CONTROL_FIELDS = ("sensor16", "unit16", "input_offset", "output_offset", "scale", "controller",
                  "power", "flags", "rpm", "current")
USB_FIELDS = {"hardware": (7, 9), "firmware": (13, 15), "saved": (15, 17), "sensors_2_to_4": (63, 69),
              "software": (69, 101), "units": (101, 117), "flow": (123, 125), "fan8": (216, 229)}
SETTINGS = fixture("feature-03.bin")
NAMES = fixture("feature-08.bin")
FIELDS = ("sensor1", "sensor3", "sensor4", "soft16", "flow", "saved", "alarms_now", "alarms_seen")
CASES = {"b1", "b2", "b13", "b14", "b17", "b18", "b20"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def extract(paths):
    cases = []
    for path in paths:
        run = json.loads(path.read_text())
        name = run["test"]
        require(name in CASES and not run["aborted"] and run["restore"]["ok"], f"{path}: incomplete or unsupported")
        base = path.parents[1] / "baseline"
        require((base / "feature-03.bin").read_bytes() == SETTINGS and
                (base / "feature-08.bin").read_bytes() == NAMES, f"{path}: different initial reports")
        start = run["steps"][0]["at"]
        steps = []
        for step in run["steps"]:
            kind = step["kind"]
            write = step["save"] if kind == "save" else step
            require(write.get("result", write.get("write")) == "ok", f"{path}: failed write")
            if kind == "settings":
                require(step["read_back_equal"], f"{path}: non-identical read-back")
                check = step["ram_crc"]
            elif kind == "names":
                check = step["slot7"]
            else:
                check = write["kind"]
                require(write["bytes"] == bench.SAVE.hex(), f"{path}: unknown save")
            samples = []
            for r in step["reports"]:
                require(all(c[:3] == [0, 0, 1000] for c in r["ctrl"]), "non-neutral override")
                samples.append([round(r["t_read"] * 1000), *[r[k] for k in FIELDS], r["flags"],
                                [c[3] for c in r["ctrl"]], r["power"], r["rpm"], r["out8"]["voltage"],
                                r["out8"]["current"]])
            steps.append(dict(at=round((write["at"] - start) * 1000), kind=kind, check=check,
                              limit=step.get("limit"), samples=samples))
        cases.append(dict(test=name, temperature=run["sensor1_at_start"], steps=steps))
    require(cases, "no reports")
    return cases


def payload(spec, step):
    kind = spec["kind"]
    require(kind == step["kind"], "different step order")
    if kind == "settings":
        edits = dict(spec["edits"])
        if spec.get("live_limit"):
            edits[bench.LIMITS] = bench.be16(step["limit"])
        data = bench.edits_settings(SETTINGS, edits)
        require(data[-2:].hex() == step["check"], "settings CRC differs from recording")
        return 0x303, data
    if kind == "names":
        data = bench.edits_names(NAMES, 7, spec["text"])
        require(data[0xAB:0xC3].hex() == step["check"], "recorded name differs")
        return 0x308, data
    require(kind == "save" and spec["save"] == step["check"], "different save type")
    return (0x302 if spec["save"] == "feature" else 0x202), bench.SAVE


def samples(case):
    clock = ManualClock()
    device = Device(clock)
    try:
        start = case["temperature"]
        device.plant.set_environment({"water": start / 100, "drift": False})
        clock.advance(20000)
        plan = bench.test_steps(case["test"], SETTINGS, start)
        for idx, (spec, step) in enumerate(zip(plan, case["steps"], strict=True), 1):
            at = 20000 + step["at"]
            require(at >= clock.now_ms() and step["samples"], "empty step or time reversal")
            clock.run_until(at)
            value, data = payload(spec, step)
            req = struct.pack("<BBHHH", 0x21, 9, value, 1, len(data))
            reply = device.control(req, data)
            require(reply.kind == OK and reply.actual == len(data), "simulator refused write")
            if value in (0x303, 0x308):
                req = struct.pack("<BBHHH", 0xA1, 1, value, 1, len(data))
                require(device.control(req).data == data, "simulator read-back differs")
            else:
                require(device.memory.flash.settings == device.memory.settings and
                        device.memory.flash.names == device.memory.names, "save missing")
            for row in step["samples"]:
                ms, *values = row
                require(at + ms > clock.now_ms(), "non-increasing observation time")
                recorded = dict(zip(FIELDS, values[:len(FIELDS)], strict=True))
                flags, ctrl, power, rpm, voltage, current = values[len(FIELDS):]
                recorded.update(flags=flags, ctrl=ctrl, power=power, rpm=rpm, voltage=voltage, current=current)
                device.plant.set_environment({"water": recorded["sensor1"] / 100})
                clock.run_until(at + ms)
                sim = bench.words(device.status_report())
                require(all(c[:3] == [0, 0, 1000] for c in sim["ctrl"]), "unexpected override")
                sim["ctrl"] = [c[3] for c in sim["ctrl"]]
                sim.update(sim["out8"])
                yield f'{case["test"]}/{idx}/{ms}ms', recorded, sim
    finally:
        device.close()


def compare(cases):
    differences, other, analog = [], [], []
    count = 0
    for case in cases:
        for key, want, got in samples(case):
            count += 1
            for field in (*FIELDS, "flags", "ctrl", "power", "current", "rpm", "voltage"):
                a, b = want[field], got[field]
                if not isinstance(a, list):
                    a, b = [a], [b]
                for i, (real, model) in enumerate(zip(a, b, strict=True)):
                    if real == model:
                        continue
                    group = differences
                    if field == "voltage" or (field == "rpm" and i < 7):
                        group = analog
                    if field in ("ctrl", "power") and i < 7 and abs(real - model) <= 4:
                        group = other
                    group.append([key, field, i + 1 if len(a) > 1 else None, real, model])
    require(count, "empty replay")
    return dict(reports=count, differences=differences, small_control_deltas=other, analog_deltas=analog)


def compare_controls(recording):
    require(tuple(recording["fields"]) == CONTROL_FIELDS, "different field order")
    clock = ManualClock()
    device = Device(clock)
    errors = []
    count = 0
    try:
        clock.advance(20 * STATUS_PERIOD_MS)
        for step in recording["steps"]:
            require(len(step["status"]) == 2, "missing first or second observation")
            if "bulk" in step:
                clock.advance(250)
                data = bytes.fromhex(step["bulk"])
                require(data[0] in (4, 12) and checksum_ok(data), "invalid bulk packet")
                result = device.bulk_out(2, data)
            else:
                clock.advance(625)
                data = bytearray(SETTINGS)
                for offset, value in step["settings"]:
                    data[offset] = value
                require(checksum_ok(data), "invalid settings patch")
                result = device.control(bytes.fromhex("2109030301005f06"), bytes(data))
            require(result.kind == OK and result.actual == len(data), "refused controller step")
            for expected in step["status"]:
                clock.advance(STATUS_PERIOD_MS - clock.now_ms() % STATUS_PERIOD_MS)
                packet = device.interrupt_in(0x83, 327)
                require(packet is not None and packet.kind == OK, "missing status")
                status = parse_status(packet.data)
                sensor, c, f = status.software[15], status.controllers[7], status.fans[7]
                actual = [NO_VALUE if sensor is None else sensor, status.software_units[15], c.input_offset,
                          c.output_offset, c.scale, c.output, f.power, f.flags, f.rpm, f.current]
                count += 1
                for field, a, b in zip(CONTROL_FIELDS, expected, actual, strict=True):
                    if a != b:
                        errors.append([f'{step["label"]}/{count}', field, None, a, b])
        require(count and device.memory.settings == SETTINGS, "unfinished controller recording")
        clock.advance(16000)
        status = parse_status(device.status_report())
        require((status.software[15], status.software_units[15]) == (None, 0), "sensor failed to expire")
    finally:
        device.close()
    return dict(reports=count, differences=errors)


def compare_fans(recording, header="spare"):
    fields = ("power", "flags", "rpm", "current", "voltage")
    require(tuple(recording["fields"]) == fields, "different fan fields")
    errors, analog, stats = [], [], []
    for run, steps in enumerate(recording["runs"], 1):
        clock = ManualClock()
        dev = Device(clock)
        count = rpm = current = 0
        try:
            dev.plant.set_environment({"headers": {"8": header}})
            clock.advance(20 * STATUS_PERIOD_MS)
            for idx, step in enumerate(steps, 1):
                preset = step["preset"]
                edits = bench.preset(preset)
                if step["boost"]:
                    flag = bench.FAN_SETUP + 9 * bench.TEST_FAN
                    edits[flag] = bytes([SETTINGS[flag] | 2])
                data = bench.edits_settings(SETTINGS, edits)
                require(data[-2:].hex() == step["crc"], "fan settings CRC differs")
                ms = step["first_ms"]
                require(0 < ms < STATUS_PERIOD_MS and step["samples"], "invalid fan timing or no samples")
                clock.advance(STATUS_PERIOD_MS - ms)
                reply = dev.control(bytes.fromhex("2109030301005f06"), data)
                require(reply.kind == OK and reply.actual == len(data), "refused fan settings")
                for i, expected in enumerate(step["samples"]):
                    clock.advance(STATUS_PERIOD_MS if i else ms)
                    packet = dev.interrupt_in(0x83, 327)
                    require(packet is not None and packet.kind == OK, "missing fan status")
                    status = parse_status(packet.data)
                    fan = status.fans[7]
                    key = f"fan{run}/{idx}/{i + 1}"
                    count += 1
                    if status.controllers[7].output != preset:
                        errors.append([key, "ctrl", 8, preset, status.controllers[7].output])
                    for field, value in zip(fields, expected, strict=True):
                        observed = getattr(fan, field)
                        if value != observed:
                            group = errors if field in ("power", "flags") else analog
                            group.append([key, field, 8, value, observed])
                    rpm += abs(expected[2] - fan.rpm)
                    current += abs(expected[3] - fan.current)
            require(count, "empty fan run")
            stats.append(dict(samples=count, rpm_mae=round(rpm / count, 2), ma_mae=round(current / count, 2)))
        finally:
            dev.close()
    require(stats, "no fan runs")
    return dict(reports=sum(s["samples"] for s in stats), differences=errors, analog_deltas=analog, fan_runs=stats)


def attached_settings(preset, boost):
    data = bytearray(SETTINGS)
    for output, power in enumerate([preset[0]] * 6 + [preset[1], 0]):
        setup = bench.FAN_SETUP + 9 * output
        data[setup] = data[setup] & ~3 | (2 if boost and output < 6 else 0)
        data[setup + 1:setup + 3] = bench.be16(0)
        data[bench.ch_mode(output)] = 0
        data[bench.ch_field(output, 0):bench.ch_field(output, 0) + 2] = bench.be16(power)
    return bench.sealed(data)


def compare_attached(recording):
    """Replay the presets on the default fans and pump. The first step of a run only sets the starting state."""
    errors, stats = [], {}
    count = 0
    for run, steps in recording["runs"].items():
        clock = ManualClock()
        dev = Device(clock)
        rpm, settled, current = ([[] for _ in range(7)] for _ in range(3))
        flags = 0
        try:
            clock.advance(STATUS_PERIOD_MS)
            for idx, step in enumerate(steps, 1):
                ms = step["first_ms"]
                require(0 < ms < STATUS_PERIOD_MS and step["samples"], "invalid step timing or no samples")
                clock.advance(STATUS_PERIOD_MS - ms)
                data = attached_settings(step["preset"], step["boost"])
                reply = dev.control(bytes.fromhex("2109030301005f06"), data)
                require(reply.kind == OK and reply.actual == len(data), "refused preset")
                for i, expected in enumerate(step["samples"]):
                    clock.advance(STATUS_PERIOD_MS if i else ms)
                    packet = dev.interrupt_in(0x83, 327)
                    require(packet is not None and packet.kind == OK, "missing status")
                    if expected is None or idx == 1:
                        continue
                    count += 1
                    status = parse_status(packet.data)
                    for n in range(7):
                        want = step["preset"][n == 6]
                        if status.controllers[n].output != want:
                            errors.append([f"{run}/{idx}/{i + 1}", "ctrl", n + 1, want, status.controllers[n].output])
                        off = abs(expected[n] - status.fans[n].rpm)
                        rpm[n].append(off)
                        if i >= SETTLED_REPORTS:
                            settled[n].append(off)
                        current[n].append(abs(expected[7 + n] // 2 - status.fans[n].current))
                        flags += expected[14 + n] != status.fans[n].flags
            require(rpm[0], "empty run")
        finally:
            dev.close()
        stats[run] = dict(rpm_mae=[round(statistics.mean(v), 1) for v in rpm],
                          settled_mae=[round(statistics.mean(v), 1) for v in settled],
                          settled_max=[max(v) for v in settled],
                          ma_mae=[round(statistics.mean(v), 2) for v in current], flags_differ=flags)
    return dict(reports=count, differences=errors, attached_runs=stats)


def compare_timing(recording):
    fields = ("sensor16", "controller", "power")
    require(tuple(recording["fields"]) == fields, "different timing fields")
    clock = ManualClock()
    dev = Device(clock)
    errors, timing = [], []
    count = 0
    try:
        dev.plant.set_environment({"headers": {"8": "spare"}})
        data = bytearray(SETTINGS)
        for offset, value in recording["settings"]:
            data[offset] = value
        require(checksum_ok(data), "invalid timing settings patch")
        reply = dev.control(bytes.fromhex("2109030301005f06"), bytes(data))
        require(reply.kind == OK and reply.actual == len(data), "refused timing settings")
        clock.advance(5 * STATUS_PERIOD_MS)
        previous = None
        for index, step in enumerate(recording["steps"], 1):
            ms = step["before_ms"]
            require(0 < ms < STATUS_PERIOD_MS and len(step["status"]) == 2, "invalid timing pair")
            clock.advance(STATUS_PERIOD_MS - ms)
            packet = bytes.fromhex(step["bulk"])
            require(packet[0] == 4 and checksum_ok(packet), "invalid timed sensor packet")
            require(dev.bulk_out(2, packet).kind == OK, "refused timed sensor packet")
            for i, expected in enumerate(step["status"]):
                clock.advance(STATUS_PERIOD_MS if i else ms)
                reply = dev.interrupt_in(0x83, 327)
                require(reply is not None and reply.kind == OK, "missing timed status")
                s = parse_status(reply.data)
                actual = [s.software[15], s.controllers[7].output, s.fans[7].power]
                count += 1
                for j, (field, a, b) in enumerate(zip(fields, expected, actual, strict=True)):
                    if a == b:
                        continue
                    group = errors
                    if not i and ms <= TICK_MS and previous is not None:
                        if {a, b} == {previous[j], step["status"][1][j]}:
                            group = timing
                    group.append([f"timing/{index}/{i + 1}", field, None, a, b])
            previous = step["status"][1]
    finally:
        dev.close()
    require(count, "empty timing recording")
    return dict(reports=count, differences=errors, timing_deltas=timing)


def windows_trace(path):
    trace = list(transfers(path))
    require(trace and all(t["xfer"] in (1, 2, 3) for t in trace), "empty or unknown transfer")
    require(sum(p.kind == "S" and p.xfer in (2, 3) for p in packets(path)) ==
            sum(t["xfer"] in (2, 3) for t in trace), "incomplete control or bulk transfers")
    requests, reads, sequence, statuses = [], [], [], []
    sizes, identities, descriptors = set(), set(), set()
    fields = {key: [] for key in USB_FIELDS}
    for t in trace:
        data, setup = t["data"], t["setup"]
        if t["xfer"] == 1:
            require(t["in"] and t["ep"] == 3 and t["status"] == 0 and t["length"] == 327
                    and len(data) in (256, 327) and data[0] == 1,
                    "unexpected interrupt")
            sizes.add(len(data))
            identities.add(struct.unpack_from(">HH", data, 3))
            for field, (start, end) in USB_FIELDS.items():
                value = data[start:end].hex()
                if not fields[field] or fields[field][-1] != value:
                    fields[field].append(value)
            statuses.append(t["time"])
            continue
        size = t["length"] if t["in"] else t["submitted"]
        require((t["in"] and t["error"]) or len(data) == size, "truncated transaction")
        if t["xfer"] == 2:
            require(setup and len(setup) == 8, "unpaired control")
            if setup[:4] == bytes.fromhex("80060303") and not t["error"]:
                require(len(data) == 24 and data[:2] == b"\x18\x03", "bad serial descriptor")
                descriptors.add(data[2:])
                data = data[:2]
            if setup[:2] == b"\xa1\x01" and not t["error"]:
                reads.append([setup[2], round((t["time"] - t["start"]) * 1000, 2)])
        transaction = (setup, t["ep"], t["in"], t["status"], t["length"], t["error"], t["submitted"], data)
        requests.append(transaction)
        if not (setup and setup[:2] == b"\x80\x06" and setup[3] == 3):
            sequence.append(transaction)
    require(len(statuses) >= 3 and {3, 8} <= {k for k, ms in reads}, "missing live reports or initial reads")
    require(len(identities) == 1, "changing device identity")
    serial = "%05d-%05d" % identities.pop()
    require(not descriptors or descriptors == {serial.encode("utf-16-le")}, "descriptor and report identity differ")
    intervals = [round(1000 * (b - a), 2) for a, b in zip(statuses, statuses[1:])]
    return requests, sequence, fields, dict(statuses=len(statuses), captured_status_bytes=sorted(sizes),
                                    interval_ms=statistics.median(intervals), reads_ms=reads)


def compare_usb(real, virtual):
    require(not real.samefile(virtual), "identical input paths")
    a, seq_a, fields_a, ra = windows_trace(real)
    b, seq_b, fields_b, rb = windows_trace(virtual)
    changed = [key for key in USB_FIELDS if fields_a[key] != fields_b[key]]
    ca, cb = Counter(a), Counter(b)
    def missing(diff):
        return [dict(setup=key[0].hex() if key[0] else "bulk", endpoint=key[1], status=key[3],
                     length=key[4], count=n) for key, n in diff.items()]
    return dict(physical=ra, virtual=rb, status_changes=changed, matched=sum((ca & cb).values()), ordered=a == b,
                report_order=seq_a == seq_b, physical_only=missing(ca - cb), virtual_only=missing(cb - ca))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reports", nargs="*", type=Path, help="completed physical report.json files")
    parser.add_argument("--usb", nargs=2, type=Path, metavar=("PHYSICAL", "VIRTUAL"))
    parser.add_argument("--json", type=Path, help="write all differences to a new file")
    parser.add_argument("--strict", action="store_true", help="fail also on analog, sampling or order differences")
    args = parser.parse_args()
    if args.usb:
        if args.reports:
            parser.error("choose bench reports or USB captures")
        result = compare_usb(*args.usb)
        print(json.dumps(result, indent=2))
        failed = (result["physical_only"] or result["virtual_only"] or result["status_changes"]
                  or not result["report_order"])
        failed = failed or args.strict and not result["ordered"]
    else:
        cases = extract(args.reports) if args.reports else json.loads(GOLDEN.read_text())["cases"]
        result = compare(cases)
        if not args.reports:
            controls = compare_controls(json.loads(CONTROLS.read_text()))
            fans = compare_fans(json.loads(FAN.read_text()))
            timing = compare_timing(json.loads(TIMING.read_text()))
            hardware = compare_attached(json.loads(ATTACHED.read_text()))
            for replay in (controls, fans, timing, hardware):
                result["reports"] += replay["reports"]
                result["differences"].extend(replay["differences"])
            result["timing_deltas"] = timing["timing_deltas"]
            result["analog_deltas"].extend(fans["analog_deltas"])
            result["fan_runs"] = fans["fan_runs"]
            result["attached_runs"] = hardware["attached_runs"]
            for name, run in result["attached_runs"].items():
                print(name, "outputs 1-7 settled errors", *run["settled_mae"], "rpm, at most", max(run["settled_max"]))
            for i, run in enumerate(result["fan_runs"], 1):
                print("fan run", i, "mean absolute errors", run["rpm_mae"], "rpm,", run["ma_mae"], "mA")
        print(result["reports"], "samples")
        for k in ("differences", "small_control_deltas", "analog_deltas", "timing_deltas"):
            if k not in result:
                continue
            print(k, len(result[k]), "fields in", len({r[0] for r in result[k]}), "samples")
        failed = result["differences"] or args.strict and (
            result["small_control_deltas"] or result["analog_deltas"] or result.get("timing_deltas"))
    if args.json:
        with args.json.open("x") as f:
            json.dump(result, f, indent=2)
    return int(bool(failed))


if __name__ == "__main__":
    raise SystemExit(main())
