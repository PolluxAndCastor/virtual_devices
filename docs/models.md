# Device models

What each model does and how well it is known. The [OCTO](fidelity.md) has its own page: only it has a
measured fan and coolant model. [The marks](fidelity.md#evidence-and-sources) are the same. Keep the
simulator [inside a VM](safety.md).

## Synthetic models

They come from published layouts, not from captures. Coldplate's notes, linked in the table, give the sources.
All values and answers not named here are **assumed**. A firmware number changes only the number and,
where the table says so, the layout. Lengths count the report ID.

| Model | Firmware | Status bytes | Evidence and scope |
|---|---:|---:|---|
| [quadro](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/quadro-protocol.md) | 1034 | 220 | **Seen** layout. 1028 has the **reported** 188 bytes. Four outputs, physical and software sensors, flow, names |
| [d5next](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/d5next-protocol.md) | 1019 | 158 | **Reported** fan, pump, coolant, supply. Flow follows pump speed |
| [aquastream](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/aquastream-protocol.md) (ULTIMATE) | 1011 | 104 | **Reported** pump, fan, temperatures, pressure, flow |
| [aquastream_xt](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/aquastream-xt-protocol.md) | 1017 | 66 | **Reported** pump and fan periods. Manual power changes fan speed, voltage and the stopped flag |
| [aquaero5, aquaero6](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/aquaero-protocol.md) | 2104 | 903 | **Seen** structure 1200. Below 2100, 871 bytes as on 2009. Hardware words 5600 and 6000 |
| [highflow](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/highflow-protocol.md) (NEXT) | 1017 | 164 | **Decoded**. Counters run at 120 l/h. Water quality uses the conductivity endpoints in the settings |
| [highflow_usb, mps](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/highflow-usb-protocol.md) (flow 100) | 1012 | 50 | **Reported** common layout, told apart by product name |
| [farbwerk360](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/farbwerk360-protocol.md) | 1025 | 182 | **Reported** temperatures and settings. Starts with one single-colour controller on each strip |
| [farbwerk_usb](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/farbwerk-usb-protocol.md) | 1009 | 140 | **Reported** structure 4, three sensors, four RGB outputs |
| [ampinel](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/ampinel-protocol.md) | none known | 544 | **Reported** six currents, voltage, power, hotspot |
| [leakshield](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/leakshield-protocol.md) | 1018 | 820 | **Reported** pressure, temperature, volume, feeds. Firmware number and place **assumed** |
| [poweradjust3](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/poweradjust3-protocol.md) | 1010 | 49 | **Reported** speed, temperatures, voltage, current, flow |

aquaero4, aquaduct_ii_iii, aquaduct_iv_v, tubemeter and vision are known by USB ID only, from
[Coldplate's product list](https://github.com/sknowledge1/Coldplate/blob/main/crates/coldplate-proto/src/devices.rs). Their protocols are **open**, and they
send no readings.

### Requests

aquastream XT, high flow USB, mps and poweradjust 3 are asked for their status by feature report and carry one
little-endian serial word. The others send input report 1 with two big-endian words, at byte 7 on aquaero and
byte 3 elsewhere, as the [Linux driver](https://github.com/torvalds/linux/blob/master/drivers/hwmon/aquacomputer_d5next.c) reads them.

| Model | Feature reports in bytes | Save |
|---|---|---|
| QUADRO | Settings 961, names 1013 | Feature 2, on 1034 also output 2 |
| D5 NEXT | Settings 809 | Feature 2 |
| high flow NEXT | Settings 682, names 773 | Output 2 |
| farbwerk 360 | Settings 1666 | Output 2 |
| aquastream XT | Settings 52 | Feature 2, four bytes. That it lasts is **assumed** |
| aquaero 5 and 6 | Settings 2707 | None: edits last until power is cut. Its command report is listed and never executed |

A write must match report ID, two header bytes and length. Settings have ID 3 and names ID 8, with CRC-16/USB over all
but the ID and the checksum. XT (ID 6) and aquaero (ID 11) have no checksum. QUADRO takes 67-byte
software sensor packets and LEAKSHIELD 51-byte pump and flow packets, both on bulk OUT endpoint 2. Only the LEAKSHIELD's checksum
includes the ID. In a synthetic model the values last until replaced or power is cut. Real expiry and unit handling are **open**.

### Limits

Readings follow a 24-second cycle. Speeds follow power at once and linearly. QUADRO, D5 NEXT and aquaero
interpolate curves linearly and estimate temperature targets in proportion. QUADRO and D5 NEXT apply power limits
and fallback power, and a QUADRO output can follow another. An aquaero preset is shared by its outputs and scaled to the range of each. Temperature offsets affect readings.
Other settings, such as lighting, display and calibration, only read back. Startup, full PID control, hysteresis, alarms and
inertia are **open**. No profile predicts physical safety or durability.

## Reported setups

The [setups](running.md#setups) `aquabus`, `dual-pump` and `vision-loop` follow public summaries on
[Coldplate #68](https://github.com/sknowledge1/Coldplate/issues/68). Report lengths and some starting values are **reported**. Descriptors, endpoint
numbers, timing and all other values are **assumed**, serials are made up.

- **[aquabus](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7679687843)**, the report sizes confirmed
  [on Windows](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7679801451): a fixed read-only view. The QUADRO has address 28 and 522 pulses per
  litre, and its four speeds are slots 5 to 8 of the aquaero 6. Bus commands, address changes and
  unplugging one end are **open**.
- **[dual-pump](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7933367564)**: both D5 NEXT list 162 bytes and the LEAKSHIELD 837, firmware **open**. The rest is
  synthetic with zeros behind it. The meter starts at 33 l/h without an external probe.
- **[vision-loop](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7952510434)**: the meter starts at 178.7 l/h with an internal offset of −1.40 °C and no external probe. The OCTO is the 1021
  model with the number 1020. VISION lists a 272-byte input on interface 0, its other two interfaces are idle, and no key
  presses, display or temperatures are simulated.

Both meters use the reported limits, brightness and standby flags. How real alarms answer is **open**. Interfaces
without a known report have idle endpoints, a listed report may still stall, and models without a bulk interface have no WinUSB binding.

## Recorded devices

A folder in [`fixtures/`](../fixtures/README.md) with a `device.json` is a recording of a real unit, made by
[the recorder or the collector](recording.md).

| What a guest gets | Evidence |
|---|---|
| Descriptors, settings, every other recorded report, status on the endpoint its descriptors give | **Seen** on that unit |
| A keyboard or mouse interface whose report descriptor Windows did not give out stalls that request | Descriptor **open**, stall **assumed** |
| The median time between reports, such as 500 ms for the VISION and 1010 ms for the OCTO | **Measured** |
| After the last report the first again. Uptime and the other counters of high flow NEXT and VISION count on | Their pace **measured**, the rest **assumed** |
| Uptime after a power cut from the first recorded value. A real unit starts at zero | **Assumed** |
| Settings and names can be written, read back and saved | Sizes and checksum **seen**, a refused write **assumed** |
| Packets of a kind and length the model takes are accepted | Coldplate's notes |
| Software sensors show in the status for 15 s on OCTO, 10 s on QUADRO, five minutes on LEAKSHIELD | OCTO **measured**, others **reported** |

`virtual_devices/families.py` holds where each model keeps its data. That a names report of 773 bytes on the D5 NEXT
or 3091 bytes on the LEAKSHIELD is laid out like the known ones is **assumed**.

### An aquaero without its keyboard and mouse

**Measured** on 25 December 2026 with `aquaero6:2104` over usbredir:

- **Windows 11** shows interfaces 0 and 1 as failed to start. Interface 2 works, and the Windows software X.96 lists the
  aquaero with its readings and pages.
- **Linux 7.3.8**: `usbhid` gives up on interfaces 0 and 1 with error -32. Interface 2 sends 903 bytes every 1000 ms.
- **`aquacomputer_d5next` in 7.3.8** also turns interface 2 away, and no hidraw device is left. This is the driver's fault: it
  wants two collections, a real aquaero has one there. Linux [fixed it](https://github.com/torvalds/linux/commit/0fa2474dd3), in 7.3.10 for example. Until then run
  `rmmod aquacomputer_d5next` in the guest. The synthetic aquaero has two collections.

### Writes

`reactions.jsonl` holds what a unit did after each write of a test. A write that is in the file gets:

| What | Evidence |
|---|---|
| The same answer after the same time, refused and unanswered ones too, what the unit kept, and the reports that followed | **Seen** on that unit |
| Of several recordings of the same write, the one whose step before left the device as it is now | **Assumed** to fit best |
| After a save, an OCTO's status shows the checksum of the saved settings | **Measured** on 1021. 1020 shows zero in its recording, and after a save it is **open** |
| The last of these reports stays and counts on. Writing the folder's own settings and names brings the recorded reports back | **Assumed** |

Any other write is kept and reads back, and the readings stay as they are: how the unit reacts is
**open**. So is a packet or a names report recorded under other settings than those in force (**assumed**).

### Fitted numbers

`python3 -m virtual_devices fit fixtures/<folder>` puts the measured OCTO on the numbers of another OCTO, QUADRO
or D5 NEXT whose folder has reactions, and prints a report. `--write` keeps them in `fit.json`, and `serve --fitted` uses them for writes
nobody recorded. No folder has one yet.

**With `--fitted`, power, speed, current and flags after such a write are modelled, not recorded.** It is off by default. Recorded writes still get the recorded answer.
A rule the report names as different still runs as on the OCTO.

| Part | Evidence |
|---|---|
| Settled speed and current at each power, start and stop power, share of a change the shown speed takes on each second | **Measured** in the steps and holds tests |
| Speed of a pump at 0 % | **Measured** in the pump-stop test if its owner agreed. Else **assumed**: full speed for a pump with its own supply, a stop for others |
| Run-up and run-down | Fitted to steps, holds and boost, from the measured fans and pump on. The report says which numbers the tests hardly show |
| Kick at the start, and how fast the current follows | **Assumed** as on the measured fans |
| Control rules | Those of OCTO firmware 1021. The report names each one the recording contradicts |

The jumps test is kept out of the fit and measures its error. The OCTO 1021 recordings in `fixtures/golden/` check the
method. Settled speeds come out 1.2 to 2.7 rpm from `virtual_fan` and `virtual_d5` on average and 24 rpm at most, with the same start
and stop power, lag and kind. Errors over the jumps in rpm:

| Output | 1 | 2 | 3 | 4 | 5 | 6 | 7, the pump |
|---|---:|---:|---:|---:|---:|---:|---:|
| Fitted, mean | 30 | 39 | 42 | 48 | 32 | 34 | 93 |
| Fitted, largest | 558 | 1358 | 1315 | 1319 | 707 | 450 | 1216 |
| `virtual_fan` and `virtual_d5`, mean | 31 | 27 | 37 | 32 | 31 | 32 | 93 |
| Speed stays as before the write, mean | 787 | 686 | 701 | 667 | 686 | 673 | 2499 |
| Speed stays as before the write, largest | 1541 | 1357 | 1364 | 1348 | 1360 | 1358 | 3980 |

- Errors above 300 rpm last one or two reports for the fans and up to four for the pump. The moment in each second at which the
  device reads a speed is unknown, which makes about half of the mean error of 147 rpm of the simulated pump in the tests.
- The hand-made numbers were fitted to these same jumps, and the search starts from them. From a start up to two times off, the
  fans' mean error is 29 to 51 rpm and the pump's 93 to 332 rpm, as small steps do not show its top rate of change.
- No rule differs: preset, curve, target, fallback, limits and overrides on output 8, start boost on 1 to 6. Following another
  output and the expiry of a software sensor are not in those recordings.
- For QUADRO and D5 NEXT there are only made-up recordings so far. Their known numbers come back.
