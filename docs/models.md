# Device models

These profiles let a guest exercise discovery, report parsing, controls and read-back.
Only the [OCTO](fidelity.md) has a measured fan and coolant model.
Its default headers are six [measured fans and a D5 pump](control.md#fans-and-pump).
Keep the simulator [inside a VM](safety.md).

## Evidence

The linked Coldplate protocol notes give the sources for each layout.
**Reported** means a published layout or sample. **Seen** means observed on a unit.
**Decoded** identifies fields inferred from traffic. All other values and responses
here are **assumed**. The tests generate synthetic reports from these layouts.
They contain no device captures.

Lengths count the report ID. Firmware numbers select the reported version.
A different number alone does not reproduce a firmware revision.

| Profile | Default firmware | Status bytes | Evidence and scope |
|---|---:|---:|---|
| [quadro](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/quadro-protocol.md) | 1034 | 220 | **Seen** layout. 1028 uses the **reported** 188-byte layout. Four outputs, physical and software temperatures, flow and names. |
| [d5next](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/d5next-protocol.md) | 1019 | 158 | **Reported** fan and pump blocks, coolant temperature and supply readings. Flow scales with pump speed. |
| [aquastream](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/aquastream-protocol.md) | 1011 | 104 | **Reported** ULTIMATE pump, fan, temperature, pressure and flow readings. |
| [aquastream_xt](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/aquastream-xt-protocol.md) | 1017 | 66 | **Reported** pump and fan periods. Manual power changes fan speed, voltage and the stopped flag. |
| [aquaero5 and aquaero6](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/aquaero-protocol.md) | 2104 | 903 | **Seen** structure 1200. Versions below 2100 use 871 bytes as on 2009. Hardware words 5600 and 6000 distinguish the models. |
| [highflow](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/highflow-protocol.md) | 1017 | 164 | **Decoded** NEXT fields. Counters advance at a nominal 120 l/h. Water quality uses the configured conductivity endpoints. |
| [highflow_usb and mps](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/highflow-usb-protocol.md) | 1012 | 50 | **Reported** common layout. The product names distinguish high flow USB and mps flow 100. |
| [farbwerk360](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/farbwerk360-protocol.md) | 1025 | 182 | **Reported** temperature inputs and settings. Starts with one single-colour controller on each strip. |
| [farbwerk_usb](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/farbwerk-usb-protocol.md) | 1009 | 140 | **Reported** structure 4, three connected inputs and four RGB outputs. |
| [ampinel](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/ampinel-protocol.md) | — | 544 | **Reported** six channel currents, voltage, power and hotspot. No known firmware field. |
| [leakshield](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/leakshield-protocol.md) | 1018 | 820 | **Reported** pressure, temperature, volume and feed fields. Firmware offset and version are **assumed**. |
| [poweradjust3](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/poweradjust3-protocol.md) | 1010 | 49 | **Reported** speed, temperatures, voltage, current and flow. |

The [Coldplate product list](https://github.com/sknowledge1/Coldplate/blob/main/crates/coldplate-proto/src/devices.rs)
also identifies aquaero4, aquaduct_ii_iii, aquaduct_iv_v, tubemeter and vision.
Their protocols are **open**. They supply no readings.
VISION advertises [report sizes](#reported-setups) on three interfaces.

## Reported setups

The [lab presets](lab.md#reported-setups) use the public summaries on
[Coldplate #68](https://github.com/sknowledge1/Coldplate/issues/68).
Report lengths and selected starting values are **reported**.
Timing, missing fields and all unreported values are **assumed**.
The simulator uses made-up serial numbers. It contains no owner captures.

- [Linux aquabus pair](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7679687843).
  Both devices give a fixed, read-only view. The QUADRO reports address 28
  and 522 pulses per litre. Its four speeds appear in aquaero 6 slots 5–8.
  The [Windows report](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7679801451)
  confirms the same vendor interfaces and report sizes. The old collector
  listed each twice. The simulator presents one of each. Bus commands,
  address changes and unplugging one end of the aquabus link remain **open**.
- [Two pumps](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7933367564).
  Both D5 NEXT units advertise 162 bytes and LEAKSHIELD advertises 837.
  Their firmware is **open**. The preset uses the usual synthetic readings
  with zero padding. The meter starts at 33 l/h with no external probe.
- [Display loop](https://github.com/sknowledge1/Coldplate/issues/68#issuecomment-7952510434).
  The meter starts at 178.7 l/h with a −1.40 °C internal offset and no
  external probe. Both meter presets use the reported limits, brightness
  and standby flags. Actual alarm responses remain **open**.
  The OCTO uses the 1021 model with a 1020 version number.
  VISION advertises a 272-byte input on vendor interface 0.
  Its other two interfaces are inert. No key presses, display contents
  or temperature readings are simulated.

Only the HID sizes were reported. The exact descriptors and endpoint
numbers are **assumed**. Auxiliary interfaces without known reports use
idle USB endpoints. Models without a bulk interface omit the OCTO’s
WinUSB binding on interface 0. A listed report can still stall on a read or write.
The QUADRO 1034 descriptor lists output 2. The standalone model also accepts
the feature save used by Coldplate.

## Recorded devices

A folder in [`fixtures/`](../fixtures/README.md) with a `device.json` holds a recording of a real unit,
made by [the recorder or the collector](recording.md). `serve <model>:<firmware>` plays the unit
with the lowest number and `serve <model>:<firmware>:<unit>` another one. `python3 -m virtual_devices list` names them.

| What a guest gets | Evidence |
|---|---|
| Descriptors, settings and every other recorded report | **Seen** on that unit |
| A keyboard or mouse interface whose report descriptor Windows did not give out, as on the aquaero, stalls that request | The descriptor is **open**, the stall **assumed**. [What guests do then](#an-aquaero-without-its-keyboard-and-mouse) is **measured** |
| Status reports on the endpoint its descriptors give: high flow NEXT and OCTO `0x83`, VISION `0x81` | **Seen** |
| The time between them: the median of the recording, such as 500 ms for the VISION and 1010 ms for the OCTO | **Measured** |
| After the last recorded report the first one follows again | **Assumed** |
| Uptime, and the high flow NEXT's and VISION's other counters, count on without a jump back | Their pace is **measured** in the recording, going on is **assumed** |
| A power cut starts the uptime again at the first recorded value | **Assumed**. A real unit starts at zero |
| Settings and names can be written and read back, and survive a restart after the save command | Report sizes and checksum **seen**, a refused write **assumed** |
| Packets of a kind and length the model takes are accepted | See the protocol notes of the model |
| Software sensor values show in the status, 15 s on OCTO, 10 s on QUADRO and five minutes on LEAKSHIELD | OCTO **measured**, the others **reported** |

### An aquaero without its keyboard and mouse

**Measured** on 25 December 2026 with `aquaero6:2104` over usbredir:

- **Windows 11:** interfaces 0 and 1 show as "USB Input Device" with the problem "failed to start".
  Interface 2 works. The Windows software X.96 lists the aquaero, shows its readings and offers its pages.
- **Linux 7.3.8:** `usbhid` gives up on interfaces 0 and 1 with error -32. Interface 2 sends its 903 bytes every 1000 ms.
- **Linux's `aquacomputer_d5next` driver:** in 7.3.8 it also turns interface 2 away, and no hidraw device is left.
  This is a fault of the driver, not of the recording. It wants two collections, and a real aquaero has one there.
  Linux [fixed it](https://github.com/torvalds/linux/commit/0fa2474dd3), in 7.3.10 for example. Until then, run
  `rmmod aquacomputer_d5next` in the guest. The aquaero without a recorded firmware has two collections and is not affected.

### Writes

`reactions.jsonl` holds what a unit did after each write of a test. Without it, how
the unit reacts to a changed setting is **open**, and the readings do not follow a write.

| What a guest gets for a write that is in the file | Evidence |
|---|---|
| The same answer after the same time, refused and unanswered ones too | **Seen** on that unit |
| What the unit kept, if it kept something else than was sent | **Seen** |
| The status reports that followed, each at its time after the write | **Seen** |
| If the same write was recorded more than once, the one whose step before left the device as it is now | **Assumed** to fit best |
| A packet or a names report recorded with other settings than those in force is taken like one nobody recorded | **Assumed** |
| After a save the status of an OCTO shows the checksum of the saved settings | **Measured** on firmware 1021. Firmware 1020 shows a zero in its recording, and after a save it is **open** |
| The last of these reports stays, and its counters count on | **Assumed** |
| Settings and names equal to the folder's own bring the recorded status reports back | **Assumed** |

Any other write is kept and can be read back, and the readings stay as they are.

### Fitted numbers

```sh
python3 -m virtual_devices fit fixtures/<folder>            # print the report
python3 -m virtual_devices fit fixtures/<folder> --write    # and keep the numbers in fit.json
python3 -m virtual_devices serve octo:1020 --fitted         # use them for writes nobody recorded
```

`fit` puts the [measured OCTO](fidelity.md) on the numbers of another recording. It takes an OCTO, a QUADRO or a
D5 NEXT whose folder has reactions.

| Part | Evidence |
|---|---|
| Settled speed and current at each power, start and stop power, and the share of a change that the shown speed takes on each second | **Measured** in the steps and holds tests of the recording |
| Speed of a pump at 0 % | **Measured** in the pump-stop test, if its owner agreed to it |
| Run-up and run-down | Fitted to the steps, holds and boost tests. The search starts from the owner's fans and pump, and the report says which number the tests hardly show |
| Short kick at the start, and how fast the current follows | **Assumed** to be those of the owner's fans |
| Speed at 0 % where the tests did not show it | **Assumed**: full speed for a pump with its own supply, else a stop |
| Control rules | Those of OCTO firmware 1021. The report names each one that the recording contradicts |

The jumps test is not used for the numbers. The report states how far the model is off there, on average and
at most, beside the error of a speed that simply stays what it was before each write.
At which moment of each second the device reads a speed is not known. The model may read it up to a second earlier
or later, and a fast pump changes by hundreds of rpm in that time. For the simulated pump that is about half of the mean
error of 147 rpm.

**With `--fitted` the outputs are modelled, not recorded.** It is off by default. Recorded writes still get the recorded
answer. After any other one the power, speed, current and flags in the status come from the model, all else
from the recorded reports. A rule that the report names as different still runs as on the OCTO.

The recordings of the owner's OCTO 1021 in `fixtures/golden/` check the method. The settled speeds come out 1.2 to 2.7 rpm
from those of `virtual_fan` and `virtual_d5` on average and at most 24 rpm. Start and stop power, reading lag and
the kind of each output are the same. For the jumps the errors in rpm are:

| Output | 1 | 2 | 3 | 4 | 5 | 6 | 7, the pump |
|---|---:|---:|---:|---:|---:|---:|---:|
| Fitted, mean | 30 | 39 | 42 | 48 | 32 | 34 | 93 |
| Fitted, largest | 558 | 1358 | 1315 | 1319 | 707 | 450 | 1216 |
| `virtual_fan` and `virtual_d5`, mean | 31 | 27 | 37 | 32 | 31 | 32 | 93 |
| Speed stays as before the write, mean | 787 | 686 | 701 | 667 | 686 | 673 | 2499 |
| Speed stays as before the write, largest | 1541 | 1357 | 1364 | 1348 | 1360 | 1358 | 3980 |

Errors above 300 rpm last one or two reports for the fans and up to four for the pump, while the speed changes.
The hand-made numbers were fitted to these same jumps, and the search starts from them. From a start that
is off by up to two times, the fans' mean error is 29 to 51 rpm. The pump's is 93 to 332 rpm, as
small steps do not show how fast it changes at most.
No rule differs: preset, curve, target mode, fallback, minimum and maximum and overrides on output 8, and
start boost on outputs 1 to 6. Following another output and the expiry of a software sensor are not in those recordings.
For the QUADRO and the D5 NEXT there are only made-up recordings so far. Their known numbers come back.

`virtual_devices/families.py` holds where each model keeps its serial number, firmware, settings,
names and save command. The places come from the protocol notes above. That a names report of
773 bytes on the D5 NEXT, or of 3091 bytes on the LEAKSHIELD, is laid out like the known ones is **assumed**.

## Transfers

aquastream XT, high flow USB, mps and poweradjust 3 use feature reads for status.
Each carries one little-endian serial word. The second USB word stays zero.
Other models with readings use input report 1 and two big-endian serial words.
The [Linux driver](https://github.com/torvalds/linux/blob/master/drivers/hwmon/aquacomputer_d5next.c)
places those words at byte 7 on aquaero and byte 3 on the other models.

| Models | Feature reports in bytes | Save request |
|---|---|---|
| QUADRO | Settings 961, names 1013 | Feature 2, on 1034 also output 2 |
| D5 NEXT | Settings 809 | Feature 2 |
| high flow NEXT | Settings 682, names 773 | Output 2 |
| farbwerk 360 | Settings 1666 | Output 2 |
| aquastream XT | Settings 52 | Feature 2, four bytes |
| aquaero 5 and 6 | Settings 2707 | Volatile edits only |

Synthetic writes must match the model’s report ID, two header bytes and length.
The first four rows use settings ID 3 and names ID 8 where present.
CRC-16/USB excludes the ID and the two checksum bytes.
XT uses ID 6 and aquaero uses ID 11, both without a checksum.
XT persistence after its secondary request is **assumed**.
The aquaero command descriptor is present for discovery.
The simulator does not execute that command.

QUADRO accepts 67-byte software sensor packets. LEAKSHIELD accepts 51-byte
pump and flow packets. Both use bulk OUT endpoint 2. Only the LEAKSHIELD
checksum includes the ID. Values last until replaced or power is cut.
Real expiry times and unit handling remain **open**.

## Model limits

A repeatable 24-second cycle varies the readings. Fan and pump speeds
respond immediately to power. The response is linear. QUADRO and D5 NEXT
apply configured limits and fallback power. QUADRO can follow another fan.
Aquaero shares presets across assigned outputs and scales them to each range.
All three use linear interpolation for curves and a proportional estimate
for temperature targets. Startup behaviour, full PID control, hysteresis,
alarms and physical inertia remain **open**.

Temperature offsets affect readings. Other settings can round-trip without
a visible effect, including lighting, display and calibration fields.
The profiles make no prediction about physical safety or durability.
