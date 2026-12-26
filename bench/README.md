# Bench: write tests on the real OCTO's output 8

This folder holds the tools that check the simulator against a real OCTO with firmware 1021.
It is for people who extend the simulator's evidence, and it needs care: one tool writes to real hardware.

## Contents

- [What the bench writes](#what-the-bench-writes)
- [Offline replay](#offline-replay)
- [Commands](#commands)
- [Tests](#tests)
- [Guards](#guards)
- [Aborts](#aborts)
- [Restore](#restore)
- [On the real OCTO](#on-the-real-octo)
- [Against the virtual OCTO](#against-the-virtual-octo)

## What the bench writes

`bench/octo_bench.py` writes to a **real** OCTO through hidraw feature and output reports.
`python3 -m bench.replay` opens no device.

- It assumes the bench layout: output 8 unused, the pump on output 7.
  **If your pump or anything else you depend on is on output 8, do not run it.**
- It writes only output 8 and the few other fields each test names, and only within the [guards](#guards).
- It never writes the pump output. Output 7 and every other channel must equal the baseline, or nothing is sent.
  This limit is the bench's own. [Safety](../docs/safety.md#real-devices) says where a test may go further.
- It takes a baseline before the first write. After each test, and on any abort or signal, it [restores](#restore) the baseline.
- Control requests are at least 200 ms apart, except the timed reads of `b6`.

The spacing comes from bench run b6 on 12 December 2026 (R:b6).
Two settings writes went 56 ms apart, and the OCTO took both.
During the second close pair of writes the real OCTO stopped answering feature requests.
The Coldplate service was also reading. A USB replug restored access. The cause is open.

Run against the simulator in a guest first ([Against the virtual OCTO](#against-the-virtual-octo)).
[Safety](../docs/safety.md) gives the rules for the real device.
Both tools need Python 3.11 or newer and the standard library only.
`octo_bench.py` puts its results in `local/bench/<UTC time>-<command>/`, which git ignores.

## Offline replay

From the project root, run

```sh
python3 -m bench.replay
python3 -m bench.replay --strict --json local/differences.json
python3 -m bench.replay --usb local/physical.pcap local/virtual.pcap
```

These commands open no device. The default reads five recordings from
`fixtures/golden/` made on firmware 1021, `attached-1021.json` on
22 December 2026 and the others on 12 December 2026.

- `bench-1021.json` contains 264 observations from b1, b2, b13, b14,
  b17, b18 and b20. The replay reconstructs writes from the bench plan,
  checks the settings CRC and name slot, and supplies measured water
  temperatures to the model. Pass complete `report.json` paths to replay
  only those runs. Each needs its original sibling `baseline/` directory.
- `controls-1021.json` contains 40 isolated output 8 steps, each with
  two consecutive observations. Settings are patches to `feature-03.bin`.
  Bulk packets are exact. Replay approximates the offsets after the
  previous report as 625 ms for settings and 250 ms for bulk writes.
  It also checks that software sensor 16 and its unit expire.
- `fan-1021.json` contains 358 observations of a spare fan on output 8.
  The three sequences cover rising and falling presets, low-speed starts,
  stops, longer holds and boosts to requested levels of 25% and 40%.
  Each starts at rest. Only contiguous, complete steps are included.
  The first report follows a settings submission by `first_ms`. The
  rest use the measured 1010 ms period. The replay checks the settings
  CRC, controller, output and flags exactly. It reports mean absolute
  errors in rpm and mA for each run. These runs informed the fan model.
- `timing-1021.json` contains 16 software sensor changes and the first
  two reports after each one. The host measured `before_ms` from bulk
  completion to report receipt. For an update within one 25 ms tick,
  the first report can show either the previous or the new value for
  each field. The second report must match exactly.
- `attached-1021.json` contains 1916 compared reports of the six fans on
  outputs 1 to 6 and the D5 pump on output 7, behind `virtual_fan` and
  `virtual_d5`. The runs are `rising` (R:e1), `falling` (R:e2), `steps`
  (R:e3), `settled` (R:e4) and `boost` (R:e5). Each step holds the presets
  for the fans and the pump, then speed, current in 0.5 mA and flags of
  outputs 1 to 7, one report a second. The first step only sets the starting
  state. The controller output must match exactly. Speeds, currents and flags
  are reported, not judged; `tests/test_replay.py` holds the limits. These
  runs informed the models. They were made through the Coldplate service with
  the owner's approval, which `octo_bench.py` does not replace: it never writes
  output 7.

Exit status 1 means a difference outside the reported allowances.
On outputs 1–7 the controller and power sometimes differ by up to
0.04 percentage points between temperature samples. Replay also lists
their RPM differences and the voltage differences on output 8.
On the empty header, output 8 RPM and current must match exactly.
With the spare fitted, both are estimates. Replay lists them with the analogue readings.
`--strict` fails on any difference, including the timing cases above.
`--json` creates a new file.

`--usb` compares two QEMU usbredir captures of the same operation.
It checks completed transfers, including their payloads and order,
and selected status fields. A change in where USB string requests
occur in the sequence fails only with `--strict`.
Report counts and timings are diagnostic. The
[Windows results](../docs/windows-guest.md#physical-and-virtual-octo)
give the limits of this comparison. Keep raw captures private.

## Commands

```sh
python3 bench/octo_bench.py list               # the tests and what each answers
python3 bench/octo_bench.py baseline           # reads only: settings, names, 60 s of status
python3 bench/octo_bench.py plan [TEST...]     # each write as a byte diff; reads only the stored baseline
python3 bench/octo_bench.py run TEST...        # or "all"
python3 bench/octo_bench.py restore            # test bytes back to the baseline, saved, read back
python3 bench/octo_bench.py verify             # reads only: the device against the baseline
```

| Option | Does |
|---|---|
| `--device PATH`, `--hidraw PATH` | the hidraw node. Default: the one whose `HID_ID` is `0003:00000C70:0000F011` |
| `--out DIR` | results folder |
| `--baseline DIR` | baseline for `plan`, `restore`, `verify` and `run`. Default: the newest; for `restore`, see below |
| `--engine-toml FILE` | the Coldplate service's `engine.toml` to check |
| `--new-baseline-ok` | accept a baseline whose test bytes differ from the previous one |
| `run --preflight S` | seconds of status reports before the first write (60) |
| `baseline --seconds S` | the same for `baseline` (60) |
| `restore --tests TEST...` | put back these tests' bytes |
| `restore --any-restart` | restore although the service's restart setting is not `"nothing"` |

The node must report vendor `0c70`, product `f011` and firmware 1021, or
nothing runs. A baseline records the device's serial number, firmware,
uptime and start count. `run`, `restore` and `verify` refuse a device with
another serial number.

Start a run in `tmux`, or with `systemd-run --user --scope`, so that it
outlives the terminal. Otherwise a hang-up ends the run with a restore.
Under `nohup` a hang-up is ignored.

## Tests

| Test | Writes | Answers |
|---|---|---|
| `b1` | output 8 preset 1, 2, 3 %; name slot 7; the known save | status `0x0F` after unsaved writes, a names write and a save |
| `b2` | output 8 preset 1 %; the known save as feature report 2 | whether the kernel driver's save is taken |
| `b4` | slot 7 with its checksum inverted; then 1012 bytes | what a bad names write does: stored as sent, content taken, or refused |
| `b5` | output 8 preset 1 %; the save with checksum `00 00` | whether the save's checksum is checked |
| `b6` | output 8 presets, each followed by a read after 100, 50 or 10 ms, three trials per delay | stalls and latency |
| `b12` | strips on, brightness `0x7F` | strip words `0x125`, `0x12D` |
| `b13` | output 8 on sensor 1: target, curve, follow output 3, curve; points swapped or shared | output 8's running state on a switch |
| `b14` | output 8 target mode with P `0x8000`, `0xFFFF`; minimum above maximum | stored as written, and what output 8 does |
| `b17` | alarms for sensors 3, 4 and output 8's speed, one at a time | alarm bits and their delay |
| `b17-flow` | the flow alarm with a 1.0 l/h limit | the flow bit and its delay |
| `b18` | sensor 1 alarm at -1.00 °C; off until its bit clears; then at the reading | signed limits; `>` or `>=` |
| `b19` | LED record 12 (index 11) effect `06`, `19`, `20` | unknown effects read back |
| `b20` | slot 7 with 24 letters; with `C3 A4` | names read back |

`all` runs `b1 b13 b14 b20 b2`. Name malformed writes, timing, LED and
alarm tests explicitly. Each test writes, watches the status reports,
reads back and restores. Each gets
`report.txt`, `report.json` and `status.jsonl` in its folder. A report's
times come from the device's uptime, not from when the harness read it.

A read-back that differs only in the test's own fields is an answer.
The report says whether the device refused, changed or stored the value, and
the test goes on. A difference anywhere else stops the run.

In R:b6 a read at 0 ms stalled once, and a close pair of writes wedged the
device ([What the bench writes](#what-the-bench-writes)).
The harness sends no close pairs and does not read immediately after a
write or save. The simulator can reproduce the faults with `busy` and
`wedge`.

Left out:

- `b3`, settings with a bad checksum or length: it needs someone at the device.
  1632 bytes and structure 3 never run.
- `b7` to `b11`, `b15`, `b16` and the strip scale: they need bulk packets,
  so the service stopped.
- `b14` modes above 10, sources above 20, signal output 4, profiles 0
  and 5: a crash or a profile switch could change the pump.
- `b21`, `b22`, `d1` to `d13`: a USB reset, suspend, a power cut or bench
  hardware.

## Guards

- Each settings write is the baseline with the test's fields changed. Only
  output 8's setup and channel, the strip bytes, LED record 12's effect,
  the alarm switches and limits, and the checksum may differ. Each test
  names a smaller set. Output 7 and every other channel, the head, the
  signal output and the profile must equal the baseline, or nothing is
  sent.
- Alarm switches only for sensors 1, 3, 4, flow and output 8, and only the
  ones the test names.
- Names writes change slot 7 only.
- The save is `02 00 00 00 02 00 00 00 00 34 C6`. Only `b5` clears its
  checksum; bytes 0..8 never change.
- Before each write the settings are read again. They must equal what the
  harness last wrote, or the test stops.
- A request that returns fewer bytes than asked counts as refused.
- No bulk transfer or profile switch. Writers take the same exclusive
  `flock` on the node as Coldplate and refuse other visible holders.
  `--any-restart` leaves both checks in place.
- Control requests are at least 200 ms apart except for the timed reads in
  `b6`. Selected refusals get one retry after 200 ms. A timed-out test
  write ends the test.

Before the first write, `run` and `baseline` check:

- status `0x0F` matches the settings checksum throughout preflight.
  An unsaved write shows the previous settings checksum (R:b1). Two
  identical writes can therefore pass. A match cannot prove what is in
  flash. A restore save stores the settings in force and the names.
- no output's follow chain reaches output 8;
- every Coldplate `engine.toml` found says `restart = "nothing"` in
  `[service]`. It looks where Coldplate does, for the current user and
  for each running `coldplated`. The places are `COLDPLATE_FOLDER`, the
  folder in `folder.toml`, the documents folder of `user-dirs.dirs`,
  `~/Documents/Coldplate` and `~/.config/coldplate`. With no file found, a running `coldplated` or
  another holder of the node stops it.

A new baseline is compared with the previous one of the same device. If
the bytes the tests write differ, it is kept in `baseline-refused/`, which
nothing takes, and the run stops.

## Aborts

During each watch the test stops, restores and ends the run when:

- the pump's power leaves its baseline band and its own curve;
- the pump's speed leaves its band for 2 reports while sensor 1 is near
  its baseline. Otherwise, it falls below 0.7 times its lowest baseline
  speed, scaled by the pump's curve;
- the pump's flags or any other channel's override echo change;
- outputs 1 to 6 change their power, or outputs 1 to 7 their controller
  output, while sensor 1 holds still. Output 7 counts only in preset or
  curve mode;
- an alarm bit appears that the test did not switch on;
- while an alarm is raised, any of these, or output 8's power, moves from
  the report before the alarm was switched on;
- the device restarts, or its node goes away.

## Restore

The restore runs after each test, at the end, on an abort, on Ctrl-C, on
SIGTERM, SIGHUP and SIGQUIT. A second signal waits for it.

Before each write, `touched.json` records the active test and the settings
bytes it has tried to change. It also records the alarm bits and whether it
wrote the name slot. A completed restore retires those entries before the next test.
Older run records are narrowed to the fields of unfinished tests.

1. It reads settings and names. It copies the recorded test bytes from
   the baseline into what it read. A changed profile, pump setting or
   output following output 8 blocks a settings rewrite.
2. It reads again just before each write, and writes only if nothing
   changed. It reads each back.
3. If bytes outside the test bytes differ from the baseline, something else
   changed them. It lists them and saves nothing: the save is left to the
   person at the device.
4. It sends the known save after restoring a test. A run that attempted
   no write saves nothing. A pending name write still needs a save even
   if the names already match. A newer status report must show the
   baseline checksum in `0x0F` within 5 s.
5. It reads both again and compares their sha256 with the baseline's.
   If the alarm words or output 8 do not settle within ten reports,
   the run ends.

`0x0F` holds a settings checksum only. Whether the names reached flash
shows only after the next start of the device: run `verify` then. After
`b1`, `b4` or `b20` the run's `summary.json` says so.

A failed read-back, a change during the restore, a short read or a late
`0x0F` is retried after 200 ms, 1 s and 5 s. A refusal is not. When the
node goes away, it looks for the OCTO again by its `HID_ID`. On failure it
lists every byte left.

`restore` on its own uses the newest run's unfinished test. With
`--baseline`, it looks for the newest run that used that baseline.
`--tests` explicitly selects the named tests' fields when recovering
without a pending journal.

## On the real OCTO

- Get the device owner's approval before writing. Confirm output 8 is unused
  and nothing follows it. Do not stop a running Coldplate service. If the
  service holds the node or the pump depends on it, use the guest.
  Keep other writers, including hwmon, off the device during the run.
- The signal output pulses on an alarm. Run `b17`, `b17-flow` and `b18`
  only while nothing is connected to it. Expect desktop notifications.
- Results and the baseline hold the device's serial number. Keep them out
  of public repositories. Give `--out DIR` before the command to keep them
  in a folder git ignores. Keep the same directory for recovery.
- `--baseline DIR run TEST` records the pump's band afresh before the first
  write.

## Against the virtual OCTO

```sh
python3 -m virtual_octo serve --usbredir 4100 --control /tmp/vocto/octo.sock --state /tmp/vocto/flash.json
python3 vm/linux_guest.py start --redir 4100
scp -i local/vm/id_ed25519 -P 2222 bench/octo_bench.py tester@127.0.0.1:/tmp/
python3 vm/linux_guest.py ssh -- python3 /tmp/octo_bench.py --device /dev/hidraw0 --out /root/bench run all
python3 vm/linux_guest.py stop
```

`ctl env fan7=pump:1000` during a run checks the pump abort. `ctl restart`
checks the restart abort.
