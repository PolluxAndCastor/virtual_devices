# Bench

`bench/octo_bench.py` tests writes on a **real** OCTO with firmware 1021, to answer
[open questions](../docs/fidelity.md#open-questions). `python3 -m bench.replay` compares recordings with the simulator and opens no
device. [Safety](../docs/safety.md) comes first.

**The bench assumes that output 8 is unused and the pump is on output 7. If your pump or anything else you depend on is on output 8,
do not run it.** It writes output 8 and the few other fields each test names, never the pump output, and
[restores](#restore) a baseline after each test.

## Offline replay

```sh
python3 -m bench.replay                                              # the recordings in fixtures/golden/
python3 -m bench.replay --strict --json local/differences.json       # fail on any difference, write a new file
python3 -m bench.replay --usb local/physical.pcap local/virtual.pcap # two QEMU captures of one operation
```

All recordings are from firmware 1021, `attached-1021.json` of 22 December 2026, the others of 12 December 2026.

| Recording | Holds | Judged |
|---|---|---|
| `bench-1021.json` | 264 observations of b1, b2, b13, b14, b17, b18, b20. The writes are rebuilt from the bench plan. Paths to `report.json` files with their sibling `baseline/` replay other runs | Exactly, with the allowances below |
| `controls-1021.json` | 40 steps on output 8 with two reports each, and the expiry of software sensor 16. Assumes a write came 625 ms (settings) or 250 ms (bulk) after the last report | The same |
| `fan-1021.json` | 358 observations of a spare fan on output 8: presets up and down, slow starts, stops, holds, boosts to 25 and 40 %. `first_ms` is the time from write to first report, the rest use 1010 ms | Controller, output and flags exactly, mean error of rpm and mA listed |
| `timing-1021.json` | 16 software sensor changes, two reports each. `before_ms` runs from bulk completion to the report | The second exactly. In the first, a field changed within one 25 ms tick may be old or new |
| `attached-1021.json` | 1916 reports of six fans on outputs 1 to 6 and the D5 pump on 7: `rising`, `falling`, `steps`, `settled`, `boost` (R:e1 to R:e5). Each step holds the presets, then speed, current in 0.5 mA and flags once a second. The first only sets the starting state | Controller exactly. The rest is listed, with limits in `tests/test_replay.py` |

The fan and attached runs also made the fan and pump models, so they prove no more than the fit. The attached ones were made through
the Coldplate service with the owner's approval. The bench cannot replace that: it never writes output 7.

Exit 1 means a difference beyond these allowances: up to 0.04 percentage points in controller and power of outputs 1 to 7 between
temperature samples, their rpm, and output 8's voltage, which are only listed.

`--usb` checks completed transfers with payload and order, and some status fields. Only `--strict` fails on string requests in another
order. Counts and times are for information. [The paired Windows runs](../docs/usb.md#physical-and-virtual-octo) say what this covers. Keep captures private.

## Commands

```sh
python3 bench/octo_bench.py list          # the tests and what each answers
python3 bench/octo_bench.py baseline      # only reads: settings, names, 60 s of status
python3 bench/octo_bench.py plan b1       # each write as a byte diff, from the stored baseline
python3 bench/octo_bench.py run b1        # or "all": b1 b13 b14 b20 b2
python3 bench/octo_bench.py restore       # the tested bytes back to the baseline
python3 bench/octo_bench.py verify        # only reads: the device against the baseline
```

`--help` lists the options, after a command too. Nothing runs unless the node reports vendor `0c70`, product `f011` and firmware 1021, and a
baseline fits only the device with its serial number. Run it in `tmux` or with `systemd-run --user --scope`. Else a closed terminal ends the
run with a restore. Under `nohup` a hang-up is ignored.

Results go to `local/bench/<UTC time>-<command>/`, per test `report.txt`, `report.json` and `status.jsonl`, with times from the device's uptime.

## Tests

`list` names them. Malformed writes, timing, LED and alarm tests are not in `all`. A read-back that differs only in the tested fields is an
answer: refused, changed or stored. Any other difference stops the run.

In b6 on 12 December 2026 (R:b6) the OCTO took two settings writes 56 ms apart. A read at 0 ms was refused once, and during the second close pair
of writes the device [stopped answering feature requests](../docs/fidelity.md#reports-and-timing) until a replug. The Coldplate service was
reading too, and the cause is **open**. The bench therefore sends no close pairs, never reads right after a write, and keeps 200 ms between
requests, except in b6's timed reads after 100, 50 and 10 ms. In the simulator the faults `busy` and `wedge` stand for this.

Left out on purpose:

- b3, settings with a bad checksum or length: someone must be at the device. 1632 bytes and structure 3 never run.
- b7 to b11, b15, b16 and the strip scale need bulk packets, so the service stopped by the owner.
- b14's modes above 10, sources above 20, signal output 4, profiles 0 and 5: a crash or profile switch could change the pump.
- b21, b22, d1 to d13 need a USB reset, suspend, a power cut or bench hardware.

## Guards

- A settings write is the baseline with the test's own fields changed: some of output 8's setup and channel, the strip bytes, the effect of LED record
  12, alarm switches and limits, and the checksum. Output 7, every other channel, the head, the signal output and the profile must
  equal the baseline, or nothing is sent.
- Alarm switches only for sensors 1, 3, 4, flow and output 8, and only those the test names. Names writes change slot 7 only.
- The save is `02 00 00 00 02 00 00 00 00 34 C6`. Only b5 clears its checksum.
- Before each write the settings are read again and must equal what the bench last wrote. A short answer counts as refused.
  Some refusals get one retry after 200 ms. A write that times out ends the test.
- No bulk packet, no profile switch. It takes the same lock on the node as Coldplate and refuses other visible holders. `restore --any-restart`
  skips neither.

Before the first write, `run` and `baseline` check that

- status `0x0F` matches the settings checksum during 60 s of reports. After an unsaved write it shows the previous settings' (R:b1), so two
  equal writes can pass, and a match does not prove what is in flash. The save of a restore stores the settings in force and the names;
- no output's follow chain reaches output 8;
- every Coldplate `engine.toml` found says `restart = "nothing"` under `[service]`: for you and each running `coldplated`, in `COLDPLATE_FOLDER`, the
  folder in `folder.toml`, `Coldplate` in the documents folder, `~/Documents/Coldplate` and `~/.config/coldplate`. Without a file, a running `coldplated` or
  another holder of the node stops it;
- the tested bytes equal those of the previous baseline. Else the new one goes to `baseline-refused/`, and only `--new-baseline-ok` accepts it.

## Aborts

A test stops, restores and ends the run when

- the pump's power leaves its baseline band and its own curve;
- the pump's speed leaves its band for 2 reports while sensor 1 is near its baseline, or else falls below 0.7 times its lowest baseline
  speed, scaled by its curve;
- the pump's flags or another channel's override echo change;
- power on outputs 1 to 6 or the controller on 1 to 7 changes while sensor 1 holds still. Output 7 counts only in preset or curve mode;
- an alarm appears that the test did not switch on, or, while one is raised, any of these or output 8's power moves;
- the device restarts or its node goes away.

## Restore

It runs after each test, at the end, on an abort, Ctrl-C, SIGTERM, SIGHUP and SIGQUIT. A second signal waits for it. `touched.json` notes the bytes
a test is about to change.

1. It copies only those bytes from the baseline into what the device holds now. A changed profile or pump setting, or an output that
   follows output 8, blocks the settings write. It reads again just before each write and writes only if nothing changed, then reads back.
2. If other bytes differ from the baseline, something else changed them. It lists them and **saves nothing**: that is left to the person at the
   device.
3. It sends the save, unless no write was attempted. A pending name write needs it even if the names already match. The baseline
   checksum must show in `0x0F` within 5 s.
4. It reads both reports again and compares them with the baseline's SHA-256. If alarms or output 8 do not settle within ten reports, the run ends.

Failures are retried after 200 ms, 1 s and 5 s, a refusal is not. If the node goes away it looks for the OCTO again. On failure it lists every byte
left. `0x0F` covers settings only. Whether **names** reached flash shows after the next start of the device: run `verify` then. After b1, b4 or b20
the `summary.json` says so.

`restore` alone takes the newest run's unfinished test, with `--baseline` the newest run that used it. `--tests` names the tests whose bytes to put back
when no such note exists. `restore --any-restart` works although the service's restart setting is not `"nothing"`.

## On a real OCTO

- Get the owner's approval before writing. Confirm that output 8 is unused and nothing follows it.
- Do not stop a running Coldplate service. If it holds the node or the pump depends on it, use the guest. Keep other writers, hwmon
  included, off the device.
- The signal output pulses on an alarm. Run b17, b17-flow and b18 only while nothing is connected to it, and expect desktop notifications.
- Results and baselines hold the serial number. Keep them out of public repositories: with `--out DIR` before the command, in a folder git
  ignores, and the same one for a recovery.
- `--baseline DIR run TEST` records the pump's band afresh before the first write.

## Against the virtual OCTO

```sh
python3 -m virtual_octo serve --usbredir 4100 --control local/octo.sock --state local/octo-flash.json
python3 vm/linux_guest.py start --redir 4100
scp -i local/vm/id_ed25519 -P 2222 bench/octo_bench.py tester@127.0.0.1:/tmp/
python3 vm/linux_guest.py ssh -- python3 /tmp/octo_bench.py --device /dev/hidraw0 --out /root/bench run all
python3 vm/linux_guest.py stop
```

`ctl env fan7=pump:1000` during a run checks the pump abort, `ctl restart` the restart abort.
