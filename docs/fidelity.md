# Fidelity

See [models and limits](models.md) for the synthetic devices.

This page lists each behaviour the virtual OCTO reproduces, with its evidence and where the specs give it.
It is for anyone who needs to know how far a result on the simulator holds for a real OCTO.

## Contents

- [Marks and sources](#marks-and-sources)
- [USB identity and descriptors](#usb-identity-and-descriptors-descriptorspy)
- [Reports and their pipes](#reports-and-their-pipes-reportspy-devicepy)
- [Settings in force, save and power](#settings-in-force-save-and-power-memorypy)
- [Control](#control-firmwarepy)
- [Fans, pump and water](#fans-pump-and-water-plantpy)
- [Transports](#transports)
- [Faults](#faults-simulator-only)
- [Assumptions still in use](#assumptions-still-in-use)
- [Not simulated](#not-simulated)

## Marks and sources

The marks are those of [the behaviour spec](spec/behaviour.md): **seen**, **measured**, **reported**, **decoded**, **assumed**, **open**.
The codes B, P, A, F, D, S, X, R and W are the sources named there.
R stands for the bench runs on the real OCTO of 12 Dec 2026, by test.
R:e1 to R:e5 are the runs of 22 Dec 2026 on six fans and a D5 pump: rising steps, falling steps, single changes, long holds, start boost.
[Bench replay](../bench/README.md#offline-replay) says what they hold.
W stands for the paired Windows guest runs and the simulator-only tests.

"Run" means the end-to-end runs in a Fedora guest on 2026-12-09, with kernel 7.3.8 and `coldplatectl` 0.5.0.
Their transcripts are not published.

## USB identity and descriptors (`descriptors.py`)

| Behaviour | Mark | Source |
|---|---|---|
| Full speed; device descriptor, 65-byte configuration set, HID descriptor, endpoints `0x81`, `0x02`, `0x83` as dumped | seen | wire.md 1.1–1.3; X `usb-descriptors.bin`, `lsusb-v.txt`. Run: guest `lsusb -v` equals `lsusb-v.txt` but for the bus and device numbers, over usbredir and USB/IP |
| HID report descriptor, 60 bytes | seen | wire.md 2; X `hid-report-descriptor-hidraw5.bin` |
| Strings 0–5 as dumped; the serial string is `10000-00001` | seen; serial made up | wire.md 1.4; descriptors README |
| Strings answer whatever the language ID; string `0xEE` (`MSFT100`, vendor code 7) | seen at the IDs read; other IDs assumed (one language) | descriptors README; wire.md 1.4 |
| Missing string indexes stall | assumed | USB 2.0 |
| BOS of 33 bytes with the MS OS 2.0 platform capability only, as read | seen | `descriptors/bos.bin`; wire.md 1.5. No USB 2.0 extension, as in the real `lsusb -v` |
| MS OS 2.0 set (178 bytes, WinUSB on interface 0) on vendor request 7, index 7 | seen | `descriptors/msos20.bin`; wire.md 1.5 |
| MS OS 1.0 index 4 and 5 answer zeros (40 and 146 bytes), cut to wLength; `C0` and `C1` both taken | seen (`C1` for index 5 only) | descriptors README |
| Other vendor requests stall | assumed | hosts.md 5.4 |
| Device qualifier and other-speed configuration stall | seen | descriptors README |
| Debug, interface, endpoint and IAD descriptor requests stall; so do other configuration and BOS indexes | assumed | USB 2.0 |
| GET_STATUS device `00 00`; GET_CONFIGURATION answers the value | seen | `status-device.bin`, `configuration.bin` |
| GET_STATUS interface `00 00`; endpoint `01 00` while halted | assumed | [design.md "Choices"](design.md#choices-on-open-points) |
| SET_CONFIGURATION 0 or 1, SET_INTERFACE alt 0, CLEAR/SET_FEATURE endpoint halt; requests to interfaces and endpoints stall in configuration 0 | assumed | USB 2.0; wire.md 1.3 |
| SET_IDLE and SET_PROTOCOL acknowledged; GET_IDLE and GET_PROTOCOL answer the stored value | assumed | wire.md 3; [design.md "Choices"](design.md#choices-on-open-points) |
| SET_ADDRESS acknowledged | assumed | hosts.md 2: it never reaches the device |
| Remote wakeup and test mode stall | assumed | bmAttributes has no remote-wakeup bit, wire.md 1.3 |

## Reports and their pipes (`reports.py`, `device.py`)

| Behaviour | Mark | Source |
|---|---|---|
| Status `0x01`, 327 bytes on interrupt IN `0x83`, five pieces of 64 and one of 7 | seen | wire.md 3; usbredir.md run 2 |
| Status every 1010 ms | measured mean 1009.988 ms over 299 intervals | R:a12, W |
| First report one period after power-on | assumed | open-questions a12; [design.md "Choices"](design.md#choices-on-open-points) |
| A waiting report no host has started is replaced by the newest; a started one finishes first | assumed | open-questions a13 |
| GET_REPORT input 1 answers a freshly built status | assumed | open-questions a8; wire.md 3 |
| GET_REPORT answers `min(wLength, length)` bytes | assumed; the Windows software asks names with wLength 1631 and takes 1013 bytes (W) | open-questions a9; wire.md 3 |
| Settings `0x03` (1631) and names `0x08` (1013) read and write on EP0; read back as written | seen | wire.md 3, 6, 8. Run: `coldplatectl dump` equals the fixtures; set and name read back |
| Names stored as sent: a 24-byte slot with no `00`, bytes above `0x7F` | measured | R:b20; wire.md 8 |
| Settings out of range (P above 32767, minimum above maximum, curve points out of order or shared) stored as written | measured | R:b13, R:b14 |
| Save: output report 2, the 11 recorded bytes | seen | wire.md 7; P:99-100 |
| Feature report 2 taken as a save (the kernel driver's form) | acknowledgement and status checksum measured, flash persistence assumed | R:b2, wire.md 3 |
| GET_REPORT or SET_REPORT of an undeclared ID stalls | assumed | hosts.md 5.4 |
| A refused settings or names write (wrong ID, length, CRC, structure word) is acknowledged and changes nothing | assumed | open-questions b3, b4 |
| Bulk `0x04`, `0x0C`, `0x0A` with a bad CRC or length are acknowledged and ignored | assumed | open-questions b7 |
| Sound bars levels, Flash and Slider triggers, Shift trigger and level pairs in `0x0A` | seen on the host | W, wire.md 9.3 |
| Last valid sound payload exposed in `ctl state` until restart | simulator aid | no LED output modelled |
| Screen lighting `0x0B`: LED controller record, LED count, 90 slots of `00`, green, red, blue; no checksum | seen on the host | W, wire.md 9.5 |
| A `0x0B` packet that is not 364 bytes, or names a record above 11 or an LED count outside 1..90, is acknowledged and ignored | assumed | wire.md 9 |
| Last valid screen packet per LED controller record exposed in `ctl state` until restart | simulator aid | no LED output modelled |
| An unknown bulk selector is acknowledged | assumed | wire.md 9 |
| CRC-16/USB over bytes 1..n−3, big-endian at the end | seen | wire.md 4 |
| Status fields: serial, hardware 1000, firmware 1021, `0x0F`, uptime, starts, operating seconds, temperatures, software sensors, supply, totals, flow, fan records, controller records, alarm words | seen | wire.md 5, 5.1–5.3, 10 |
| Status words `0x21` + 2n: fan n's current in 0.5 mA, 0 when the fan draws nothing; the current field is the word / 2, floored | decoded hint (30 of 32 slots in four reports) | wire.md 5.4 |
| Status `0x31` tracks sensor 1 inversely. Interpolate 31.96–33.87 °C before offsets and use the dump outside that range | measured correlation, conversion and offset order assumed | R:a14, X |
| Status `0x20`, `0x33..0x3C` and other unknowns keep the dumped bytes | seen changing, meaning open | wire.md 5.4 |
| Status `0x65 + n` echoes software sensor units and clears on expiry | measured on slot 16 with units 3, 5, 8. Other slots assumed | R:b8 |
| Fan flags byte written whole from the firmware; other bits 0 | seen | wire.md 5.1 |
| The model sums fan currents and powers for `0x77` and `0x79` | seen together in 275 of 300 reports, sampling and precision open | R:a14, X |
| Status fan power word = output, 100 % while boosting | seen | wire.md 5.1 flag `0x04`; behaviour.md "Start boost" |
| Query `C8 64` on bulk OUT; 12-byte answer on bulk IN `0x81` with the profile at byte 9 | seen | wire.md 9.4; hosts.md 1. Run: `coldplatectl info` |
| Answers queue in order; a read shorter than 12 bytes overflows with the cut answer | assumed | open-questions a22 |
| Profile byte read from the settings in force | assumed | behaviour.md "Profiles" (model D:329-331) |
| Query bytes 10–11 are `00 00` | seen; byte 9 position assumed | wire.md 9.4 |
| Serial halves 5 digits each, at most 65535 | decoded | wire.md 1.4, 10; hosts.md "Contradictions" |
| A software sensor or override shows from the next status report | seen | P:399; wire.md 9.1 |
| A request between ticks acts at the last tick's time; a software sensor packet is the exception and counts its 15 s from its arrival | assumed; the 15 s seen | [design.md "Clock"](design.md#clock); behaviour.md "Software sensors" |
| USB reset or SET_CONFIGURATION keeps settings, overrides and software sensors; clears the interrupt buffer and bulk answers | assumed; a USB replug kept unsaved settings, no restart (seen, R:b6) | open-questions b21 |
| Normal USB control delay 4 ms plus 2 ms per 64-byte reply chunk. Settings 55 ms, names 35 ms, save 5 ms. `--unpaced` skips them. Faults can replace or add delay | fitted to measured timings, short-gap failure opt-in | W, R:b1, R:b6 |
| A latency fault delays a whole status report, every piece by the same time; pieces never overtake | simulator choice | [design.md "device.py"](design.md#devicepy) |
| Endpoints answer whatever the configuration value | assumed | none |

## Settings in force, save and power (`memory.py`)

| Behaviour | Mark | Source |
|---|---|---|
| Factory flash from the dump: settings, names, starts 4222, operating seconds 53169021 | seen | X `feature-03.bin`, `feature-08.bin`, `input-01.bin` |
| A settings or names write takes effect at once | seen; measured in the first report (R:b13, R:b14) | P:94-95, 314-315 |
| A save copies settings and names to flash | seen | P:99-115 |
| Power cut: unsaved settings and overrides gone; saved ones back | seen | P:112; behaviour.md "Settings in force" |
| Names written with no save fall back to factory names at the next power-on; names earlier saves covered are lost too | seen; factory names partly assumed | P:333-334 |
| Factory names: `Fan 5 `..`Fan 8 ` with a trailing space, `Sensor 1`, a space in slot 25 | seen | wire.md 8; P:333 |
| Factory names: `Fan 1 `..`Fan 4 `, LED controllers, sensors 2–4, flow, software sensors | assumed | taken from the dump's texts |
| The first status after a save carries the new checksum | measured at 0.02–1.04 s. Exact internal delay open | R:b1, R:b2, P:58 |
| Status `0x0F` after an unsaved write: the checksum of the settings in force before it | measured | R:b1; P:58 |
| A names write leaves `0x0F` alone | measured | R:b1 |
| After a power-on `0x0F` shows the settings served | seen | golden.md |
| Start count +1 per power-on; uptime from 0 in 0.1 s steps | seen | P:59-60 |
| Operating seconds +1200 each time the uptime passes a multiple of 1200 s | seen | P:61 |
| Operating seconds +1 per start | decoded | behaviour.md "Operating seconds" |
| The part of 1200 s left at a power cut is lost | open, chosen | open-questions a17 |
| `old-settings` fault serves an older saved copy in RAM | seen twice, cause open | B:200-207 |
| A profile switch is a settings write plus a save; without the save it is lost at a power cut | seen | P:465-467, 112 |

## Control (`firmware.py`)

| Behaviour | Mark | Source |
|---|---|---|
| Power preset: output = preset exactly, no fitting, no fallback | measured | behaviour.md "Power preset" (B:12-14, 157-158). Run: fan 8 preset 37 % gave 37.00 % in `status`, sysfs and the simulator |
| Curve: 16 points, straight lines, ends held | measured | behaviour.md "Curve controller" (B:17-19) |
| Curve interpolation truncates the change toward zero. For equal or reversed temperatures use the preceding temperature plus 0.01 °C | measured examples, general rule decoded | R:b13, X |
| Curve stops at 0 % and starts at the startup temperature (`>=`); hysteresis has no effect | measured | B:20-25, 274 |
| Running state: above 0 % the second before, in any mode, a follower's too; hold minimum does not count | measured | B:27-29; R:b13 |
| A switch from target or follow to the curve runs if the controller output was above 0 | measured | R:b13 |
| A switch from preset 0 to the curve stays stopped | measured | B:37-38 |
| Running at power-on | assumed (model) | B:440; F:84-92; open-questions d4 |
| Target controller: P, I, D, reset time, hysteresis dead band, signed 32-bit wrapping, I sum 0..100 % | measured | behaviour.md "Target temperature controller" (B:43-120) |
| P read signed 16-bit. I and D unsigned | P measured with both error signs, I and D assumed | R:b14 |
| Target loop every 25 ms, standing still without a source value or outside target mode | measured | B:45, 62-65 |
| Curve, fallback, follow and boost evaluated every 25 ms tick on live readings | assumed | behaviour.md "Timing"; open-questions b16 |
| Fitting: min + c × (max − min) / 10000, truncated toward zero (a floor while min ≤ max) | measured and decoded | behaviour.md "Rounding" (B:35; X; R:b14) |
| Fitting with minimum above maximum uses the formula as is | measured | R:b14 |
| Fallback exact, not fitted; 0 % switches off | measured | B:154-158 |
| Follow: mode 3..10 takes fan 1..8's controller output and output; own limits ignored; own boost acts | measured | behaviour.md "Follow another fan" (B:122-125); X |
| Follow loops and modes above 10 keep the last controller and output | assumed (model) | F:176-193; open-questions b14 |
| Start boost gives 100% with flag `0x04`. It can continue after a nonzero RPM appears | measured on output 8 | R:d10, behaviour.md "Start boost" |
| 3 % boost cycle about 6 s (measured 5 to 6 s). The measured fans peak higher: fan 2 read 760 to 950 rpm, the model about 600 | measured, model close | B:150, R:e5 |
| No-speed flag `0x08` 5 s after output above 0 with no speed signal; cleared at output 0 or a speed signal; kept across preset and mode changes | seen and measured | P:71; B:228-232; R:b1, R:b13 |
| Speed alarm on the no-speed flag. Enabling the alarm while the flag is already set raises it by the next status report | measured | B:220; R:b17 |
| Temperature alarm after 2 s strictly above the limit, the limit signed; a missing sensor after 2 s | measured; strict assumed | B:217-218; R:b17 (1.7 to 2.7 s), R:b18 (1.8 to 2.8 s); F:312 |
| Flow alarm strictly below the limit after 2 s | assumed | F:319; B:219, 435 |
| `0x137` alarms now; `0x13B` alarms seen until the switch goes off | seen and measured | P:89-90; B:222-224; R:b17, R:b18 |
| No alarm changes an output | measured | B:225-226; R:b17 |
| Signal output: 0 and 3 on while no alarm, 2 on while one is, 1 a 1 s pulse per new alarm | assumed | behaviour.md "Alarms"; B:432; open-questions d8 |
| Sources 0..3 sensors, 4 flow, 5..20 software sensors, `0xFFFF` none | seen; 4 reported; 7..20 assumed | behaviour.md "Controller sources" |
| Software sensors: dropped at the first 25 ms tick 15 s or more after the last real value arrived (15.000 to 15.024 s); `0x7FFF` neither renews nor clears; units 3, 5 and 8 gave the same curve output | measured on slot 16, other slots and units assumed | P:400-402, B:163, R:b8 |
| A controller uses the number in 0.01 °C regardless of the unit | measured for 3, 5 and 8 | R:b8 |
| `0x8000` and `0x7FFE` are values | measured | R:b8 |
| Temperature offsets added to the reported value and the controller input | assumed | open-questions d9; P:125 |
| Flow = floor(pulses per hour × 10 × (10000 + correction) / (pulses × 10000)); no meter gives 0 and a fallback | assumed; 0 without meter seen | open-questions d7; P:67 |
| A controller reads the flow in 0.1 l/h as 0.01 °C | assumed | P:175-178 |
| Add offsets, multiply by scale, divide by 1000 and clamp to 0..10000. Positive fractions round down | measured for presets | R:b9, B:175-182 |
| Doubling the scale leaves fallback at 40%. Followers ignore their own override | measured | R:b10, B:123-124 |
| Overrides neutral at power-on | assumed | B:185-187; open-questions d1 |
| Status echoes the override per fan, and the controller output before fitting | seen | P:73-82 |
| Strip channels 8 and 9 echo the override and output 10000 | assumed | P:83; X |
| No software sensor value at power-on | seen and measured | X; B:196-198 |

## Fans, pump and water (`plant.py`)

| Behaviour | Mark | Source |
|---|---|---|
| Headers 1–6 `virtual_fan:1` to `virtual_fan:6`, 7 `virtual_d5`, 8 empty | measured hardware | R:e1 to R:e5 |
| `virtual_fan`: speed and current of each fan at 16 powers from 6 to 100 %, straight lines between | measured | R:e1, R:e2 |
| `virtual_fan` starts at 10 %, not at 9 %; still turns at 6 %, stops at 5 % | measured | R:e1 to R:e3 |
| `virtual_fan` start kick, acceleration, slowing and the current while they last | fitted to measured series | R:e3 |
| `virtual_fan:1` draws 7 to 8 mA standing with power, the others 0 | measured | R:e1, R:e2 |
| Fans 2, 3, 5 and 6 settle near 420 rpm at 30 % from below and near 445 from above. The model has one speed for both | measured, not modelled | R:e1, R:e2 |
| `virtual_d5`: about 800 rpm up to 30 %, 4813 rpm at 100 %, 20 points; never stops | measured | R:e1, R:e2 |
| `virtual_d5` runs at full speed at 0 %, where the OCTO sends no PWM signal | measured, cause assumed | R:e1, R:e2 |
| `virtual_d5` changes speed by at most 1100 rpm/s | fitted to measured series | R:e3 |
| Both keep their speed curve whatever the supply, the air or the coolant does. After a power cut they start from rest | assumed | none |
| Speed readout of both: a new value each second. A change above 100 rpm shows at once, a smaller one closes by 1/32 a second. 0 about 3 s after the pulses stop | fitted to 65 measured series, 0.7 rpm RMS | R:e1 to R:e4 |
| A minority of stops read 0 after 1 to 1.6 s. The model always takes 3 s | measured, not modelled | R:e3 |
| Start boost on these headers ends 2 s after the first speed reading; the no-speed flag clears at that reading | measured | R:e5 |
| Fans start at 10 % and stop at 5 % | measured (fan 1) | B:151 |
| Generic headers use full speed × output. Each second leaves 70% of the gap | assumed (demo) | D:856-910 |
| Generic speed signal 2 s after a start, held 3 s after a stop | assumed (demo) | D:856-910 |
| Optional `spare` fan on output 8 stayed stopped at 5% and 8%, started at 10%, reached 1394 rpm at full output and drew about 81 mA there | measured on one fan | R:d10 |
| Boost from rest at 25% and 40% gave four full-power reports. RPM first rose in the third. Cutting output gave two or three further speed readings | measured on one fan | R:d10 |
| The spare model interpolates RPM and current. It estimates acceleration, readout lag, start current, 4 s boost and 2–3 s speed hold | assumed fit, no electrical waveform | R:d10, [bench replay](../bench/README.md#offline-replay) |
| Sensor, controller and output fields sometimes reflected different updates within the same report. The simulator samples on a single 25 ms tick | measured timing difference | R:b16 |
| Empty header: 0 rpm, supply voltage above 0 % | seen and measured | B:433-434; X fan 8; R:b1, R:b13, R:b14 |
| Voltage = supply (12.16 V) above 0 %, 0 V at 0 % | decoded | behaviour.md "Output to speed" (X) |
| Generic current full_ma × output^1.6 (20 mA unless set), kept in 0.5 mA | assumed fit | X; wire.md 5.4 |
| Generic stalled fan draws 7 mA (word 14 at `0x21` + 2n) | measured; the word decoded | B:152; wire.md 5.4 |
| Pump draws 0 mA. It has its own supply. With every fan output at 0 % its current word read 5 to 6 (2.5 to 3 mA), which the model leaves out | measured | X; R:e1, R:e2 |
| Power = floor(V × I / 1000) | decoded | X |
| Torque from the power and speed words, 0 at 1 rpm or below | seen formula; the words differ from the device's finer readings | P:70; open-questions a18 |
| Water starts at 33.5 °C and drifts within 20..45 °C; sensors 2–4 not connected | assumed (demo); sensors seen | D; X |

## Transports

| Behaviour | Mark | Source |
|---|---|---|
| usbredir: hello with caps `0xFE`, then interface_info, ep_info, device_connect after the peer's hello | decoded, bytes seen | usbredir.md "Connection order", rows 1-5 |
| usbredir: 64-bit ids when both sides set cap 5 | decoded | usbredir.md "Header" |
| usbredir: endpoint 0 in ep_info with max packet 0, as usbredirhost sends it | decoded; seen working in the guest check of 2026-12-09 | usbredir.md "ep_info"; host.c 470-487 |
| usbredir: interrupt pieces with ids from 0 per stream, 64 × 5 + 7 | seen | usbredir.md run 2 |
| usbredir: status codes, cancels, resets, set_configuration and alt settings as usbredirhost answers them | decoded | usbredir.md; host.c |
| usbredir: a control packet left hanging times out after 5000 ms | decoded | usbredirhost control timeout |
| usbredir: a reset with no transfer since the last does nothing | decoded | host.c 1656-1680 |
| usbredir: after a reset the device stays in configuration 1 with its alt settings; halts, idle rate and protocol clear | decoded | usbredir.md "reset received"; host.c 803-818, 1693-1696, 1729-1740 |
| usbredir: the answer to `C8 64` goes out after the bulk OUT that carried it completes | assumed | usbredir.md "Bulk transfers" |
| usbredir: interrupt pieces go out in order, a late one holding back those after it | decoded | redirect.c 834-916 |
| usbredir: the `halt` fault on status sends `interrupt_receiving_status` stall, as QEMU usb-host passthrough would show it; usbredirhost would clear the halt itself and resubmit | simulator choice | host.c 1316-1337, 1621-1623 |
| USB/IP: protocol 1.1.1, bus ID `99-1`, full speed, the device record from the descriptors | seen for speed; ID made up | existing-fake.md "Operations"; wire.md 1.1 |
| USB/IP: RET_SUBMIT carries devid, direction and ep 0 | decoded | Linux usbip-host |
| USB/IP: refusals ST_NODEV and ST_DEV_BUSY | decoded | usbipd |
| USB/IP: stall as EPIPE, error EPROTO, short read EOVERFLOW | decoded for EPIPE; rest assumed | hosts.md 2 |
| USB/IP: unlink answers ECONNRESET for a waiting URB, 0 after completion | decoded | existing-fake.md |
| USB/IP: URBs on one IN or bulk endpoint complete in order; a bulk IN answer waits for the bulk OUT that asked for it | assumed | USB 2.0 pipes |
| One host at a time: while a usbredir guest or a USB/IP importer has the device, the other transport lists nothing, refuses an import (ST_DEV_BUSY) or waits to plug in | assumed | a real OCTO is on one bus |
| No zero-length packet after a multiple of 64 bytes | assumed | [design.md "Choices"](design.md#choices-on-open-points) |
| Linux enumerates, binds `aquacomputer_d5next` and `hid-generic`, reads hwmon values equal to the simulator's state | run | hosts.md 3. Run: `sensors`, `coldplatectl probe` match the real probe but for live values |

## Faults (simulator only)

The faults stand in for host-side troubles. None claims device behaviour
except where marked. A fault's `value` and `count` are checked when it is set.
A value that is not a number, not finite or out of range is refused.

| Fault | Mark | Source |
|---|---|---|
| `garbage`, `slow`, `checksum`, `stall`, `hang`, `disconnect`, `firmware`, `silent`, `reject` | also in Coldplate's earlier fake OCTO | existing-fake.md "Faults" |
| `short`, `long`, `serial`, `stale`, `halt`, `latency` | for host tests, not in the earlier fake | existing-fake.md "Faults to add" |
| `old-settings` | seen twice | B:200-207 |
| `factory-names` | seen | P:333-334 |
| `eproto`: feature 3 and 8 fail after a bulk packet | reported | open-aqua, P:432-441; open-questions a11 |
| `busy`: a settings or names read within `value` ms (5) of the reply to an accepted settings write stalls | settings: seen once in 3 at 0 ms, cause open. Names and the time window assumed | R:b6 |
| A USB reset, detach or power cut clears both write timers and the short-gap count. Turning off `wedge` clears its count and timer only | simulator choice | R:b6, recovery seen after a replug |
| `wedge`: the second time a settings write comes within `value` ms (100) of the one before, that write hangs and is not taken; then every feature request and the output-report save stall; status reports go on; a USB reset, a detach, a power cut or switching the fault off clears it | seen once, trigger open; the output-report save stalling and a reset clearing it assumed (only a replug was seen) | R:b6 |

## Assumptions still in use

- Speed between measured points, spin-up, noise, current and water drift.
  The calibration describes one installation.
- The evaluation rate of the curve, fallback, follow and boost.
- The signal output in every mode.
- The flow from pulses, the flow alarm's delay, and the flow as a source.
- Temperature offsets in reports and controller input.
- Running state at power-on.
- The change to `0x0F` takes effect at save time in the model.
  The device only shows it at the next report.
- Factory names other than those seen.
- Answers to malformed writes, undeclared report IDs, class requests and
  most standard requests.
- Torque from the reported words, where the device uses finer readings.
- Whether a status report waits for a slow host.

## Not simulated

- RGBpx: the LED settings are stored and read back, and the last sound
  and screen packets are kept, but nothing lights.
- Firmware update and factory reset.
- The aquabus and any device behind it.
- Electrical limits (25 W per output, 100 W in all).
- USB suspend, resume and remote wakeup; low or high speed.
- Isochronous transfers and bulk streams.
- Why the device twice started with old settings: the fault only replays
  it.
- The physical signal output: its state is in `ctl state` only.
