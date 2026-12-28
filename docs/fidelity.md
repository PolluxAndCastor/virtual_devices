# OCTO fidelity

How far a result on the virtual OCTO holds for a real one with firmware 1021.

Byte layouts and control rules, with their evidence, are in Coldplate's
[OCTO protocol notes](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/octo-protocol.md).
The simulator follows them. This page holds what they lack: further measurements,
what is modelled, and what is still open. [Hosts and transports](usb.md) covers USB
traffic, [Device models](models.md) the other devices.

## Evidence and sources

| Mark | Meaning |
|---|---|
| seen | In a USB recording, or read from the device, a dump included |
| measured | Behaviour measured on the device |
| reported | Another project or a published document says so |
| decoded | Worked out from byte positions, dump numbers or source code |
| assumed | Not shown. "Model" means Coldplate's demo model does it and nothing contradicts it |
| open | Not known |

| Code | Source |
|---|---|
| P | Coldplate's OCTO protocol notes |
| X | The dump in `fixtures/octo-1021/`. Its serial is replaced |
| R:b…, R:d10 | [Bench](../bench/README.md) runs on output 8 of a real OCTO, firmware 1021, 12 Dec 2026 |
| R:a12, R:a14 | Status reports captured from the same OCTO, 12 Dec 2026 |
| R:e1 to R:e5 | Outputs 1 to 7 of that OCTO, 22 Dec 2026: rising steps, falling steps, single changes, long holds, start boost |
| W | [Windows guest runs](usb.md#the-windows-software), 12 and 13 Dec 2026 |
| V | `status-01` and `status-02` in `fixtures/golden/vectors.json`: two status reports from Coldplate's tests |

The R reports are not published. Their samples are in `fixtures/golden/`, and
[offline replay](../bench/README.md#offline-replay) compares the simulator with them.

`vectors.json` holds 117 byte vectors from Coldplate commit `d816c6d`. Paths and line
numbers in it belong to that commit. `provenance` says where a vector's bytes came from,
`evidence` how well its rule is known. Made-up vectors show a documented rule. Limits:

- Some of those tests claim recordings the protocol notes do not have: a scale on strip 2
  (`bulk-ov-06`), the colour gradient record, which aqdctl reported from a high flow NEXT, strip
  brightness 0, 10, 99.5 and 100 %, and software sensors in kelvin or in °F with an offset.
- Whether the settings tests use recorded values or only recorded positions is **open**.
- No vector covers sound or screen packets, or a bad checksum.

## USB identity

The simulator serves the descriptors read from a real OCTO, byte for byte (**seen**).
[The descriptor folder](../fixtures/octo-1021/descriptors/README.md) lists each request.
In a Fedora guest `lsusb -v` matched the real one except for bus and device number, over
usbredir and USB/IP (9 Dec 2026).

| Fact | Evidence |
|---|---|
| Configuration `bmAttributes` is `0x01`: bit 7, which USB requires, is clear. Linux and Windows accept it | seen |
| No interrupt OUT endpoint, so saves go over the control pipe | seen |
| Device qualifier and other-speed configuration stall. Device status is `00 00`, the configuration `01` | seen |
| The USB serial string equals the serial in status and query | assumed |
| Each serial half fits 16 bits, so 65535 is the highest | decoded |
| Any language ID gets the same strings. Unknown strings, descriptors, reports and vendor requests stall. So do remote wakeup and test mode | assumed |
| SET_IDLE, SET_PROTOCOL and SET_ADDRESS are acknowledged. Interface status is `00 00`, a halted endpoint's `01 00` | assumed |
| In configuration 0, requests to interfaces and endpoints stall. Bulk and interrupt endpoints answer whatever the configuration | assumed |

## Reports and timing

| Fact | Evidence |
|---|---|
| Status every 1009.988 ms on average over 299 intervals. The simulator uses 1010 | measured, R:a12 |
| It goes out as five packets of 64 bytes and one of 7 | seen |
| Settings read and write take about 55 ms, a names read or write 35 ms | measured, R:b1, R:b6, W |
| Other control replies: 4 ms plus 2 ms per 64 bytes, a save 5 ms. `--unpaced` skips all delays | fitted to W |
| Reads 100, 50 and 10 ms after a settings write worked, three of three each. Of three at 0 ms one was refused with `EPIPE` after 4.3 ms | measured, R:b6. The Coldplate service was reading too, cause open |
| GET_REPORT of names with length 1631 returns 1013 bytes | measured, W |
| P above 32767, minimum above maximum and curve points shared or out of order are stored as written | measured, R:b13, R:b14 |
| A name of 24 letters without a closing zero, and bytes above `0x7F`, are stored as sent | measured, R:b20 |
| The save sent as feature report 2, as the Linux driver does, is acknowledged and updates `0x0F` | measured, R:b2. Whether it reaches flash is open |
| Fields of one report can come from different moments. In 16 timed changes, one 19 ms before the report showed only the new controller word. At 21 ms sensor and controller were new, the power old. The second report always had all three | measured, R:b16. The simulator samples all at one 25 ms tick |

**The wedge** (**seen** once, R:b6, cause **open**). Two settings writes 56 ms apart were both
taken. After a read and a third write, a fourth sent straight after it hung for 5 s and was
not taken. Then every feature request failed with `EPIPE`, settings and names alike. Status
reports and control went on. Only unplugging USB, with the 12 V on, cleared it. RAM still
held the third, unsaved write and the start count had not risen. The Coldplate service was
reading too. The faults `busy` and `wedge` replay this.

## Status bytes

What the protocol notes leave out. "Four reports" are X, its `probe.txt` a second later, and V.

| Offset | Fact | Evidence |
|---|---|---|
| `0x01`, `0x09`, `0x11` | `00 02`, `00 01 00 65`, `00 01 00` in all four | open |
| `0x20` | 1 or 2 | open |
| `0x21 + 2n` | Fan n's current in 0.5 mA. Halved and floored it equals the current field in 30 of 32 slots, else it is 1 off. The simulator writes both this way | decoded, a hint |
| `0x31` | Falls as sensor 1 rises: about 38056 at 32.13 °C, 37039 at 33.87 °C, and it varies at a fixed temperature. The simulator interpolates from 31.96 to 33.87 °C before offsets, else sends the dump's bytes | measured, R:a14. Conversion and offset order assumed |
| `0x33` to `0x37` | About −35, −34, −33 | open |
| `0x39`, `0x3B` | `A9 62` to `A9 70`, `5C 55` or `5C 5A` | open |
| `0x77`, `0x79` | Both equal the fan sums together in 275 of 300 reports | seen, R:a14 |
| `0x135`, `0x139`, `0x13D` | Zero in all four | open |
| `0x141`, `0x143`, `0x145` | 10000, 10000, `FF FF`. The last is no checksum | open |
| `0x1C` | A start adds 1 to the operating seconds, modulo 1200: minus the start count they leave 1199 in X and V. A start may add 1 or 1201 | decoded |

Other findings (**decoded**):

- All 13 fitted outputs in V are rounded down, as are the 32.87 and 33.23 % in X.
- Fan power is voltage × current, rounded down. A fan's voltage is the supply above 0 %, else 0.
- Torque comes from finer readings than the reported words. V has 28 where 14 cW at 478 rpm give 27.97.

Unknown bytes keep the dump's values. In the settings these are also `0x04` and `0x302`, both
zero, and in the names `0x001`, `00 02`. The dump's LED records hold attenuation 15 and 25 and
curves up to 1000, unlike what the Windows software writes. Where they come from is **open**.

## Settings, save and power

| Fact | Evidence |
|---|---|
| After an unsaved write `0x0F` shows the checksum of the settings before it: `119C`, `5C1F`, `8A9A` for three in a row. A names write leaves it alone. The first report after a save shows the current one | measured, R:b1 |
| After a power-on it shows the settings served | seen, V |
| Unsaved settings survive a USB replug with the 12 V on, without a restart | seen, R:b6 |
| Save bytes 1 to 8 other than the known ones save nothing. Byte 4, `02`, may name what to save | assumed |
| The rest of a 1200 s step of operating time is lost at a power cut | open, chosen |
| Factory names of fans 1 to 4, LED controllers, sensors 2 to 4, flow and software sensors are the dump's | assumed |

## Control

| Fact | Evidence |
|---|---|
| Switching from target or follow to a curve below its startup temperature keeps the fan running if its controller output was above 0. Target 10.93 % led to 54 %, running for 16 s. Following 28.57 % led to 53.91 % | measured, R:b13 |
| A curve point that shares or undercuts the temperature before it counts as 0.01 °C above it. Two points at 32.00 °C gave 42.07 % at 32.00 and 48.08 % at 32.01. With 33.00 then 32.00 the step came at 33.01 | measured, R:b13, rule decoded |
| Curve interpolation rounds the change from the left point toward zero | measured, R:b13 |
| P is signed. `0x8000` and `0xFFFF` gave 0 at +2 K. `0x8000` gave 12.80 % at −0.10 K, `0xFFFF` 0.01 % at −5 K | measured, R:b14 |
| With minimum 60 % above maximum 40 % the formula holds and rounds toward zero: 10.50 % gave 57.90 %, 10.39 % gave 57.93 % | measured, R:b14 |
| Preset 33.33 % at scale 1.234 gave 41.12 %. Output offset +70 % gave 100 %, input offset −50 % gave 0 % | measured, R:b9 |
| Scale 2 leaves a 40 % fallback at 40 % | measured, R:b10 |
| Software sensor 16 at 31.01 °C gave 54.03 % on a curve with unit 3, 5 or 8. Other sensors and units are taken alike | measured, R:b8, rest assumed |
| Preset 0 % gives 0 % even with hold minimum | assumed, model |
| The I sum goes on inside the hysteresis band. A new reset time applies to the running loop count | assumed, model |
| I and D are unsigned | assumed |
| A loop of followers, or a mode above 10, keeps the last output | assumed, model |

**Known difference.** The protocol notes now say an overridden preset is capped at 100 %
*before* the scale: 80 + 40 % at scale 0.3 gave 30 % (**measured**, firmware 1021). The
simulator caps after it and gives 36 %.

## Alarms

| Fact | Evidence |
|---|---|
| A sensor not connected raises its alarm 1.7 to 2.7 s after the switch goes on, sensors 3 and 4 in bits 10 and 11 of both words. The simulator takes 2 s | measured, R:b17 |
| Above the limit it takes 1.8 to 2.8 s. The limit is signed: −1.00 °C raised it at 32.8 °C | measured, R:b18 |
| Whether a reading equal to the limit counts was inconclusive. The simulator needs one above it | assumed, R:b18 |
| The speed alarm switched on while the no-speed flag is set comes in the next report | measured, R:b17 |
| An alarm switched off is gone from both words in the next report | measured, R:b17, R:b18 |
| The no-speed flag also comes at 1 %, and a change of preset or mode above 0 keeps it and its 5 s | measured, R:b1, R:b13 |
| The flow alarm comes strictly below the limit after 2 s | assumed |

## Fans, pump and water

Outputs 1 to 6 start with models of six real fans, output 7 with an EK-Loop D5 G3 PWM pump.
Output 8 is empty. They describe one installation.

| Fact | Evidence |
|---|---|
| Speed and current of each at up to 20 powers, straight lines between | measured, R:e1, R:e2 |
| The fans start at 10 %, not at 9, still turn at 6 % and stop at 5 % | measured, R:e1 to R:e3 |
| Fan 1 draws 7 to 8 mA standing with power, the others 0 | measured, R:e1, R:e2 |
| Fans 2, 3, 5 and 6 settle near 420 rpm at 30 % from below and near 445 from above. The model has one speed | measured, not modelled |
| Kick at the start, run-up, run-down and the current meanwhile | fitted, R:e3 |
| The D5 reads about 800 rpm from 1 to 30 % and 4813 at 100 %. At 0 % it runs at full speed, as the OCTO then sends no PWM signal | measured, R:e1, R:e2, cause assumed |
| It changes by at most 1100 rpm a second | fitted, R:e3 |
| It draws 0 mA from the OCTO, having its own supply. With every fan at 0 % its current word read 5 to 6, which the model leaves out | measured, R:e1, R:e2 |
| The OCTO shows a new speed each second. A change above 100 rpm shows at once, a smaller one closes by 1/32 a second, in steps of about 2 rpm. 0 comes about 3 s after the pulses stop | fitted to 65 series, 0.7 rpm RMS, R:e1 to R:e4 |
| Some stops read 0 after 1 to 1.6 s | measured, R:e3, not modelled |
| Start boost ends 2 s after the first speed reading, which also clears the no-speed flag | measured, R:e5 |
| In the 3 % boost cycle fan 2 peaked at 760 to 950 rpm, the model at about 600 | measured, R:e5 |
| Supply, air and coolant leave the speeds alone. After a power cut all start from rest | assumed |
| The `spare` fan starts at 10 %, not at 8, and reached 1394 rpm and about 81 mA at full power. After the output was cut two or three more speed readings came. Its acceleration, lag, start current and 4 s boost are estimates | measured, R:d10, the rest assumed |
| An empty output 8 read 0 rpm and 12.17 V in every report from 1 to 58 % | measured, R:b1, R:b13, R:b14 |

Generic headers (`fan:RPM`, `pump:RPM`), the water's drift and the noise are **assumed**, taken
from Coldplate's demo.

## Choices on open points

All **assumed**. The code follows them until somebody measures.

| Point | Choice |
|---|---|
| Curve, fallback, follow and boost | Evaluated every 25 ms on live readings |
| First status report | One period after power-on |
| Report while no host polls | The newest replaces one not yet started. A started one finishes first |
| GET_REPORT of input 1 | A freshly built status |
| GET_REPORT with another length | The shorter of the two lengths |
| Bad settings, names, bulk packets | Acknowledged, ignored, counted `refused`. An unknown bulk selector is counted `unknown` |
| Screen packets | Ignored unless 364 bytes with record 0 to 11 and 1 to 90 LEDs |
| A request between two 25 ms ticks | Acts at the last tick's time. A software sensor's 15 s count from its arrival |
| Several queries before a read | Answers queue in order. A read below 12 bytes overflows |
| Query profile byte | From the settings in force |
| USB reset, SET_CONFIGURATION | Settings, overrides and software sensors stay. Waiting reports and bulk answers go |
| Power-on | Overrides neutral, controllers running, target state 0 |
| Sensor offsets | Added to the reading and to the controller's input |
| Flow | Pulses per hour × 10 × (1 + correction) / pulses per litre, rounded down. A controller reads 0.1 l/h as 0.01 °C |
| Signal output | Acts on alarms raised now. Mode 1 gives a 1 s pulse for each new one |
| Strips | Report the override's scale and brightness 10000 |

## Not simulated

- LEDs. The settings are stored, and `ctl state` shows the last sound and screen packets.
- The signal output's electrical side. Its state is in `ctl state`.
- Firmware update, factory reset, the aquabus, electrical limits, USB suspend and other speeds.
- Why the real device twice started with old settings. The fault `old-settings` only replays it.

## Open questions

The numbers are those the [bench](../bench/README.md#tests) uses. A host would notice c3. A value
may differ from the device with a8 to a10, a12, a14, a20, a22, b3, b4, b6, b7, b11, b17, b21, c4,
c5, d1 to d4, d7, d9 and d10. The rest are edge cases no known host sends.

**By reading only**

| # | Question | Cheapest way |
|---|---|---|
| a7 | GET_STATUS of interface and endpoint, GET_INTERFACE | A passive capture, as the driver holds interface 1 |
| a8, a9 | GET_REPORT of input 1, of undeclared IDs, of other lengths | `HIDIOCGINPUT`, `HIDIOCGFEATURE` with 64, 1630, 1632, 4096 bytes |
| a10 | Two reads with no gap and no write before | Two, then 50 in a row, counting `EPIPE` |
| a11 | `EPROTO` after interface 0 is released, reported by open-aqua | `coldplatectl info`, then `get`, 20 times |
| a12, a13 | Phase of the first report, drift against the uptime. Whether a report waits for a host | Reports with host times. Unbind the driver for 10 s |
| a14, a15 | The unexplained [status bytes](#status-bytes) | 24 hours of reports, also after a restart and a save. Compare the 1019 sample in the driver's repository |
| a17 | `0x1C` across a start | Read `0x14`, `0x18`, `0x1C` before and after |
| a18 | Rounding of current, power and torque | Fit 24 hours of reports |
| a20 | Linux plug-in on the real device: SET_IDLE answer, order | usbmon at a boot |
| a22 | Bulk IN without a query, two queries, a short read | Hold a read for 60 s. The query changes nothing |
| a23 | Query bytes 9 to 11 | Query and settings together over days |
| a24, a25 | Serial string against status serial. Unknown settings bytes | Compare, record only "equal" |
| a26 | `bcdDevice` against hardware 1000. Firmware 1019 and 1020. The maker's changelog lists USB fixes in 1018 and 1019 (**reported**) | Dumps in public issues |
| a27 | Which Linux programs read `tempN_offset`, `fan9_pulses` or `pwmN` | usbmon at a boot |

**By writing to a real OCTO**, under the rules in [Safety](safety.md): output 8 and software
sensor 16 only, a baseline before, a restore after. The Coldplate service feeds the pump's software
sensors. Only the device's owner stops it, and a test that sends bulk packets beside it fights it.

| # | Question |
|---|---|
| b3, b4 | Settings or names with a bad checksum or length, or structure 3, which may change how the device reads the layout: last, and only with the owner present |
| b5 | A save with a bad checksum |
| b6 | Why a read at 0 ms was refused and what caused [the wedge](#reports-and-timing). In the simulator only |
| b7 | Software sensor and override packets with a bad checksum or length |
| b11 | Override echo on channels 0 to 5, only with neutral values plus an input offset of 0.01 K, and on channel 9. **Never channel 6, the pump** |
| b12 | Strip words with a scale, and with strips on |
| b14 | Modes above 10, sources 21 to `0xFFFE`, I or D above 32767, profile 0 or 5, signal output 4. The profile unsaved, the signal output only with nothing connected |
| b15 | D large enough to overflow |
| b16 | How often curve, fallback, follow and boost are evaluated. Curve, follow and target outputs moved in the same report as a 0.01 K change of sensor 1 (**measured**, R:b13, R:b14) |
| b17, b18 | The flow alarm's bit and delay. A reading equal to the limit |
| b19 | Unknown LED effects stored and read back. aqdctl reports yes |
| b21 | What a bus reset alone does to overrides, software sensors and unsaved settings |
| b22 | USB suspend. Linux was seen to keep the device on |

**With the Windows software in a VM**

| # | Question |
|---|---|
| c3 | When it reads settings and names beyond opening the window, whether it keeps a bulk read pending, whether it asks for an input report |
| c4 | When its service writes the default profile. Seen once in four earlier starts, not in W |
| c5 | What it does on a late answer, a stalled read, a bad checksum |
| c6, c10 | The sound trigger formula. What LEDs do with sound, screen packets and the AMBIENTpx background colour, and when packets stop |
| c8 | Windows 10, suspend, a physical bus reset |

**With a power cut or bench hardware**, never in the pump's circuit

| # | Question |
|---|---|
| d1, d2 | Overrides after a cut. Whether an unsaved write stores the settings before it, whether a feature 2 save lasts, and `0x0F` then |
| d3 | Whether earlier saved names are lost, and whether a names save was taken |
| d4 | Running state, I sum and D memory at power-on |
| d5, d6 | Why old settings came back. The rest of a 1200 s step |
| d7 | Flow from pulses and correction, flow as a source, the flow alarm with real flow |
| d8 | The signal output in each mode, on alarms now or earlier, and its pulses per alarm |
| d9 | Sensor offsets in reports and control, read signed, below 0 °C |
| d10, d11 | The electrical waveform of a fan. Small speeds or voltage swings on an empty header |
| d12 | Factory settings and names of a new OCTO. Never by a factory reset |
| d13 | Strip brightness and effects on an RGBpx strip |

Also open, without a test: what firmware below 1017 does with an override, the colour gradient's default flags `0x0007`
(the notes give `0x08` and `0x10`), and whether endpoint 0 stalls or stays silent while a request hangs.

**Not to try on a real OCTO:**

- a firmware update or a factory reset, whose requests stay unknown;
- unknown settings bytes changed on purpose. `0x03` may be a bus address;
- saves with other bytes 1 to 8, or unknown bulk selectors. Either could start something that
  cannot be undone.
