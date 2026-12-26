# Golden byte vectors

This page describes the byte vectors from Coldplate's tests, which the
simulator is checked against. It is for anyone who writes or reads a
simulator test that uses them.

The data is in
[`fixtures/golden/vectors.json`](../../fixtures/golden/vectors.json). This
page says what each vector holds and how well it is known. The field
layouts are in [wire.md](wire.md).

The vectors come from [Coldplate](https://github.com/sknowledge1/Coldplate)
commit `d816c6d`. Paths below are relative to the Coldplate checkout.
`octo/` means `crates/coldplate-proto/src/octo/`.

Contents:

- [Evidence words](#evidence-words)
- [JSON shape](#json-shape)
- [Transports](#transports)
- [Serial numbers](#serial-numbers)
- [Vectors](#vectors)
- [Rules the tests show without bytes](#rules-the-tests-show-without-bytes)
- [Tests left out](#tests-left-out)
- [Open points](#open-points)
- [Contradictions](#contradictions)
- [Checked](#checked)

## Evidence words

The marks are defined in [behaviour.md](behaviour.md#evidence-and-sources).
Here **seen** covers a USB recording of the Windows software.

Each vector has two such marks:

- `provenance`: where its bytes came from. Either "recorded on device", "from the Windows software", "reported (aqdctl)" or "made up".
- `evidence`: how well Coldplate's protocol notes (`docs/devices/octo-protocol.md`) know the rule the vector shows.

A made-up vector is kept only when it shows a documented rule.

## JSON shape

```json
{"about": "...", "coldplate_commit": "d816c6d",
 "vectors": [{
   "id": "settings-fan8-preset",
   "source": {"file": "...", "test": "...", "line": 284},
   "kind": "settings",
   "direction": "host-to-device",
   "transport": "HID feature report 0x03, 1631 bytes, ...",
   "whole": false,
   "fields": [{"offset": "0x2AE", "hex": "0e 74"}],
   "base": "what the bytes outside the fields hold",
   "meaning": "...",
   "provenance": "...",
   "evidence": "..."}]}
```

- If `whole` is true, `hex` is the whole report or packet.
- If `whole` is false, `fields` give the offsets and bytes. `base` says what the rest holds.
- Hex is bytes separated by spaces. Offsets count from the report ID byte, or from byte 0 of a bulk packet or LED record.
- Status and query-answer vectors also have `simulator_hex` and `serial_note` (see Serial numbers).
- `values` holds decoded numbers where the test reads them.

The file holds 117 vectors. It parses with
`python3 -I -c 'import json;json.load(open("fixtures/golden/vectors.json"))'`.

Each checksum the tests assert matches CRC-16/USB: `34 C6`, `62 3E`,
`A8 09`, `18 0A` and `2C 05`. Some tests assert only some bytes of a packet.
For those, the whole packet is built from the neutral packet with a
computed CRC, and the `meaning` says so.

## Transports

| Kind | Transport | Length | Checksum | Evidence |
|---|---|---|---|---|
| `status` | HID input report `0x01`, interrupt IN `0x83`, about once a second | 327 | none (the last two bytes of both recorded reports are `FF FF`) | seen |
| `settings`, `settings-led-record`, `settings-led-colour` | HID feature report `0x03`, GET_REPORT / SET_REPORT | 1631 | CRC-16/USB of bytes 1..0x65C, big-endian at `0x65D` | seen |
| `names` | HID feature report `0x08` | 1013 | CRC at `0x3F3` | seen |
| `save` | HID output report `0x02` | 11 | CRC at 9 | seen |
| `bulk-software-sensors` | bulk OUT `0x02`, interface 0 | 51 | CRC of 1..48 at 49 | seen |
| `bulk-overrides` | bulk OUT `0x02` | 63 | CRC of 1..60 at 61 | seen |
| `query` | bulk OUT `0x02` | 2 | none | seen |
| `query-answer` | bulk IN `0x81` | 12 | none | seen |

Source: `docs/devices/octo-protocol.md`, sections Interfaces, Checksum,
Status report, Settings report, Names report, Bulk packets.
CRC code: `crates/coldplate-proto/src/checksum.rs`, lines 1-35.
`checksum.rs` has no tests of its own.

## Serial numbers

No vector holds a real serial number.

- Both recorded status reports hold `30 39 00 2A` (12345-00042) at bytes 3..6. Coldplate put this placeholder in place of the real serial (header of each `testdata/*.hex`).
- The device-answer test uses the same placeholder at bytes 1..4.
- Each of these vectors keeps the test's bytes in `hex`. `simulator_hex` has `27 10 00 01` (10000-00001) there instead.
- The status report has no checksum, so nothing else changes.
- Both status reports also hold `27 10 27 10` at `0x141`. That is not a serial, and its meaning is open.

## Vectors

### Save and query

| id | Bytes | Meaning | Provenance | Source |
|---|---|---|---|---|
| `save-01` | `02 00 00 00 02 00 00 00 00 34 C6` | save command | Windows software | `octo/mod.rs` 59, constant line 47 |
| `query-01` | `C8 64` | device query | Windows software; a constant, in no test | `octo/bulk.rs` 113 |
| `query-answer-01` | `64 30 39 00 2A 03 E8 03 FD 02 00 00` | `0x64`, serial, hardware 1000, firmware 1021, profile 2, `00 00` | shape recorded on device; the values may be the test's | `octo/bulk.rs` 233 |

### Status reports (device to host)

| id | What | Provenance | Source |
|---|---|---|---|
| `status-01` | whole report, firmware 1021, before a restart | recorded on device | `testdata/status-firmware-1021.hex`; `octo/status.rs` 366, 378 |
| `status-02` | whole report, five minutes after the device started again | recorded on device | `testdata/status-after-restart.hex`; `session.rs` 6966 |
| `status-alarm-01` | `0x137 = 00 00`, `0x13B = 00 80`: fan 8 alarm raised earlier | made up | `session.rs` 5837 |
| `status-temps-01` | sensor 1 34.00 °C, sensors 2-4 `7F FF` | made up | `session.rs` 6291 |

Decoded values of the two recorded reports. Units as in octo-protocol.md.

| Field | Offset | `status-01` | `status-02` |
|---|---|---|---|
| hardware | `0x07` | 1000 | 1000 |
| firmware | `0x0D` | 1021 | 1021 |
| settings checksum | `0x0F` | `0x3FF8` | `0x32E3` |
| uptime, 0.1 s | `0x14` | 1586 | 2990 |
| starts | `0x18` | 4188 | 4192 |
| seconds run | `0x1C` | 52610987 | 52624191 |
| sensor 1, 0.01 °C | `0x3D` | 3297 | 3254 |
| sensors 2-4, software sensors | | `7FFF` | `7FFF` |
| supply, 0.01 V | `0x75` | 1217 | 1217 |
| total current, mA | `0x77` | 26 | 24 |
| total power, 0.01 W | `0x79` | 28 | 26 |
| flow | `0x7B` | 0 | 0 |
| fan power, 0.01 % | fan base | 2951 2951 2954 2954 2954 2954 3000 0 | 2810 2810 2807 2807 2807 2807 2916 0 |
| fan current, mA | +4 | 12 3 2 3 4 2 0 0 | 12 2 2 3 3 2 0 0 |
| fan power, 0.01 W | +6 | 14 3 2 3 4 2 0 0 | 14 2 2 3 3 2 0 0 |
| fan speed, rpm | +8 | 478 392 397 383 395 391 800 0 | 490 399 404 392 404 398 802 0 |
| torque, 0.01 Ncm | +10 | 28 7 4 7 9 4 0 0 | 27 4 4 7 7 4 0 0 |
| flags | +12 | all 0 | all 0 |
| controller output, 0.01 % | `0xE5`+8n+6 | 2734 2734 2737 2737 2737 2737 3000 0 | 2588 2588 2585 2585 2585 2585 2697 0 |
| overrides | `0xE5`+8n | 0, 0, 1000 on all ten | same |
| strips: scale, output | `0x125`, `0x12D` | 1000, 10000 | same |
| alarms now, seen | `0x137`, `0x13B` | 0, 0 | 0, 0 |

The tests assert the torques, fan 1's 478 rpm, `0x3FF8`, 1586 and 4188
(`octo/status.rs` 366-384). The other values are decoded here from the same
bytes.

Checks that hold in both reports (decoded):

- Total current and power equal the sums over the fans.
- Fan power = 3 % + controller output × 0.97, rounded down, exactly (2734 gives 2951 from 2951.98). This matches the minimum 3 %, maximum 100 % example in octo-protocol.md (`0xE5` rows). It holds for fans 1-6 in both reports and for fan 7 in `status-02`.
- Fan 7 in `status-01` has power 3000 and controller output 3000. That fits a power preset of 30.00 %, applied as it is (measured, octo-behaviour.md). The fan's mode is not in the report, so this is assumed.
- Fan 7 (the pump) shows 800 rpm with 0 mA and 0 W. The Windows software reading for this was not recorded (open).

Bytes the protocol notes do not explain (open). The status vectors carry
them in `values.undocumented_bytes`.

| Offset | `status-01` | `status-02` |
|---|---|---|
| `0x01` | `00 02` | `00 02` |
| `0x09` | `00 01 00 65` | same |
| `0x11` | `00 01 00` | same |
| `0x20`..`0x3C` | `02 00 18 00 06 00 05 00 08 00 08 00 06 00 00 00 00 92 C3 FF DC FF DE FF DF A9 70 5C 55` | `01 00 18 00 05 00 04 00 07 00 07 00 05 00 00 00 00 93 BB FF DD FF DE FF DF A9 6F 5C 55` |
| `0x65`..`0x74` | zeros | zeros |
| `0x135`, `0x139`, `0x13D`..`0x140` | zeros | zeros |
| `0x141` | `27 10 27 10` | same |
| `0x145` | `FF FF` | same |

### Settings fields (host to device)

Every vector in this group has `base` set to the test's blank report:
zeros, `0x00 = 03`, `0x02 = 02`, then sealed. The tests write one setting.
Then they compare the bytes (`octo/settings.rs` 270-280).
`changing_a_setting_touches_only_its_own_bytes_and_the_checksum`
(`octo/settings.rs` 501) checks that each setting changes only its own
bytes and the CRC. That rule is Coldplate's own, but the simulator's write
path should keep it too.

Fan 8 has setup at `0x51` and its channel base at `0x2AE`.

| id | Offset | Bytes | Meaning | Provenance | Line |
|---|---|---|---|---|---|
| `settings-fan8-preset` | `0x2AE` | `0E 74` | power preset 37.00 % | Windows software | 284 |
| `settings-fan8-mode-follow` | `0x2AD` | `09` | mode: use fan 7's settings | made up | 289 |
| `settings-fan8-mode-curve` | `0x2AD` | `02` | mode: curve | made up | 289 |
| `settings-fan8-min` | `0x52` | `03 E8` | minimum 10.00 % | Windows software | 300 |
| `settings-fan8-max` | `0x54` | `23 28` | maximum 90.00 % | Windows software | 300 |
| `settings-fan8-fallback` | `0x56` | `13 88` | fallback 50.00 % | Windows software | 300 |
| `settings-fan8-chart-max` | `0x58` | `08 34` | chart speed 2100 rpm | Windows software | 300 |
| `settings-fan8-hold-min` | `0x51` | `01` | hold minimum (bit 0) | Windows software | 300 |
| `settings-fan8-start-boost` | `0x51` | `02` | start boost (bit 1) | Windows software | 300 |
| `settings-fan8-source-none` | `0x2B0` | `FF FF` | no source | Windows software | 315 |
| `settings-fan8-target` | `0x2B2` | `0D DE` | target 35.50 °C | Windows software | 315 |
| `settings-fan8-p` / `-i` / `-d` | `0x2B4` / `0x2B6` / `0x2B8` | `04 D2` / `03 DB` / `00 7B` | P 1234, I 987, D 123 | Windows software | 315 |
| `settings-fan8-reset` | `0x2BA` | `00 7D` | reset time 12.5 s | Windows software | 315 |
| `settings-fan8-hysteresis` | `0x2BC` | `00 32` | 0.50 K | Windows software | 315 |
| `settings-fan8-startup` | `0x2C0` | `0A BE` | curve start 27.50 °C | Windows software | 331 |
| `settings-fan8-p1-temp` | `0x2C2` | `0A AA` | point 1 at 27.30 °C | Windows software | 331 |
| `settings-fan8-p1-power` | `0x2E2` | `01 5E` | point 1 at 3.50 % | Windows software | 331 |
| `settings-fan8-p16-temp` | `0x2E0` | `11 58` | point 16 at 44.40 °C | Windows software | 331 |
| `settings-fan8-p16-power` | `0x300` | `26 AC` | point 16 at 99.00 % | Windows software | 331 |
| `settings-sensor2-offset` | `0x0C` | `FF 06` | sensor 2 offset -2.50 °C | Windows software | 365 |
| `settings-flow-correction` | `0x08` | `FE 0C` | flow correction -5.00 % | Windows software | 365 |
| `settings-pulses-10` / `-1000` | `0x06` | `00 0A` / `03 E8` | Coldplate's pulse limits | made up | 376 |
| `settings-sensor1-offset-min` | `0x0A` | `FA 24` | offset -15.00 °C, Coldplate's limit | made up | 376 |
| `settings-strips-off` | `0x305` | `00 02` | strips switched off | Windows software | 443 |
| `settings-led6-first` | `0x466` | `10` | LED controller 6, first LED 16 | Windows software | 448 |
| `settings-led12-colour6-value` | `0x64E` | `FF` | LED controller 12, colour 6 value 255 | Windows software | 448 |
| `settings-signal-output` | `0x64F` | `02` | signal output: on while alarm | Windows software | 468 |
| `settings-alarm-temp1` | `0x650` | `01 00` | sensor 1 alarm (bit 8) | Windows software | 468 |
| `settings-alarm-fan2` | `0x650` | `00 02` | fan 2 alarm (bit 1) | Windows software | 468 |
| `settings-alarm-flow` | `0x650` | `10 00` | flow alarm (bit 12) | Windows software | 468 |
| `settings-alarm-limit-temp2` | `0x654` | `11 94` | sensor 2 limit 45.00 °C | Windows software | 468 |
| `settings-alarm-limit-flow` | `0x65A` | `01 90` | flow limit 40.0 l/h | Windows software | 468 |
| `settings-profile` | `0x65C` | `02` | active profile 2 | Windows software | 468 |
| `settings-alarms-all` | `0x650` | `1F FF` | every known alarm on | made up | 409 |
| `settings-alarm-fan8` | `0x650` | `00 80` | fan 8 alarm (bit 7) | made up | `session.rs` 5837 |
| `brightness-*` (6) | `0x304` | `00` `1A` `4C` `7F` `FE` `FF` | 0, 10, 30, 50, 99.5, 100 % | Windows software | `octo/rgbpx.rs` 947 |
| `settings-pulses-S-C` (20) | `0x06` | see the table below | flow sensor choice | Windows software | `octo/flow.rs` 103 |

The brightness is percent × 2.55 as a double, rounded half to even
(`octo/rgbpx.rs` line 12). 10 % gives 26, 30 % gives 76 and 50 % gives 127.

Pulses per litre written at `0x06`. Only `0x06..0x07` change, and the save
follows 3.83 s later (seen, octo-protocol.md, section "Kept on the
computer").

| S | Sensor | C1 water > 7 mm | C2 water ≤ 7 mm | C3 DP Ultra > 7 mm | C4 DP Ultra ≤ 7 mm |
|---|---|---|---|---|---|
| 1 | high flow 2 | 144 | 148 | 147 | 151 |
| 2 | high flow LT | 164 | 173 | 167 | 177 |
| 3 | high flow | 153 | 159 | 157 | 163 |
| 4 | Digmesa 5.6 mm | 256 | 256* | 262 | 262* |
| 5 | Digmesa 3.3 mm | 509 | 509* | 522 | 522* |

\* Cannot be chosen in the Windows software. The value repeats the > 7 mm cell.

### Names (host to device)

| id | Offset | Bytes | Meaning | Provenance | Source |
|---|---|---|---|---|---|
| `names-fan8` | `0x0AB` | `"Header 8 xy"` + 13 × `00` | slot 7 (fan 8), zero padded | Windows software | `octo/names.rs` 255 |

`octo/names.rs` 236 asserts these slot offsets (recorded):

| Slot | Offset |
|---|---|
| fan 1 | `0x003` |
| LED controller 1 | `0x0C3` |
| sensor 1 | `0x1E3` |
| flow | `0x243` |
| second slot | `0x25B` |
| software sensor 1 | `0x273` |
 A slot is 24 bytes and holds at most 23
characters (`octo/names.rs` lines 10-13).

### Bulk software sensors (host to device)

| id | Bytes | Meaning | Provenance | Source |
|---|---|---|---|---|
| `bulk-sw-01` | whole, CRC `62 3E` | sensor 1 = 35.38 % (unit 5), the rest `7FFF` | Windows software | `octo/bulk.rs` 147 |
| `bulk-sw-02` | whole, CRC `A8 09` | 1.23 °C (unit 3), number 26 (unit 0), 12 W (unit 7) | Windows software | `octo/bulk.rs` 163 |
| `bulk-sw-03` | `1: 00 0C`, `3: 00 7B`, `33: 04`, `34: 06` | 12 rpm, 12.3 l/h | Windows software | `octo/bulk.rs` 178 |
| `bulk-sw-04` | `1: 80 02`, `3: 7F FE` | values beyond the ends go as the ends | made up | `octo/bulk.rs` 190 |
| `sw-value-01`..`16` | word at 1, unit at 33 | host value to word (below) | mixed | `session.rs` 6162 |

The `sw-value` vectors come from `software_sensors_get_value_times_scale_plus_offset_as_measured`.
That test checks values, not packets. The bytes were put into sensor 1's slot here.

| Host value | Word | Unit | Provenance |
|---|---|---|---|
| 0 °C × 2 + 25.5 | 2550 | 3 | made up |
| 0 °C + 400 / - 400 | 32766 / -32766 | 3 | made up |
| 0 °C + 1.235 | 123 | 3 | made up (cut off, seen rule) |
| 0.29 °C, -45.25 °C | 29, -4525 | 3 | made up |
| 35.38 % | 3538 | 5 | Windows software |
| 12.34 W | 12 | 7 | Windows software |
| 26.00, no unit | 26 | 0 | made up |
| 12.34 l/h, l/min, gal/h, gal/min | 123, 7404, 467, 28027 | 6 | Windows software |
| 100 °F | 3777 | 3 | made up |
| 100 °F + 12 | 4444 | 3 | made up; see Contradictions |
| 300 K | 2685 | 3 | made up; the Windows software offers no K source |

### Bulk overrides (host to device)

| id | Content | Provenance | Source |
|---|---|---|---|
| `bulk-ov-01` | neutral: offsets 0, scale 1000 ×10, CRC `18 0A` | Windows software | `octo/bulk.rs` 200 |
| `bulk-ov-02` | fan 8 input offset 100, CRC `2C 05` | Windows software | `octo/bulk.rs` 200 |
| `bulk-ov-03` | fan 8: 100, 100, 2000 | Windows software | `octo/bulk.rs` 200 |
| `bulk-ov-04` | strip 1 scale 1235; strip 2 offsets forced to 0 | Windows software (ch 8); made up (ch 9) | `octo/bulk.rs` 221 |
| `bulk-ov-05` | fan 8: 150, -1000 (`FC 18`), 1200 | made up | `session.rs` 6626 |
| `bulk-ov-06` | strip 2 scale 500 | made up (see Contradictions) | `session.rs` 6782 |
| `bulk-ov-07` | fan 8 2080, 2080, 208; strip 1 scale 208 | made up, rule seen | `session.rs` 6818 |

Channels 0-7 are fans 1-8. Channels 8 and 9 are strips 1 and 2, which take
the scale only. Words sit at input 1 + 2n, output 21 + 2n, scale 41 + 2n.
The device echoes what it holds at status `0xE5` + 8n (seen).

### LED controller records (inside settings `0x03`)

Each record is 70 bytes at `0x307` + 70n. All are from `octo/rgbpx.rs`.

| id | Effect | Provenance | Line |
|---|---|---|---|
| `led-rotating-rainbow` | `0x03` as chosen, LEDs 0-14 | Windows software | 980 |
| `led-sound-bars` | `0x15` as chosen | Windows software | 980 |
| `led-colour-gradient` | `0x21` as chosen | test says recorded; the gradient is reported by aqdctl | 980 |
| `led-factory-colour-sequence` | `0x0B`, LEDs 30-44, read from the device | recorded on device (also records 2 and 8 of `fixtures/octo-1021/feature-03.bin`) | 1000 |
| `led-removed` | 0, one LED | Windows software | 1012 |
| `led-colour-change-add` / `-remove` | `0x05` after adding and removing colours | Windows software | 1039 |
| `led-colour-switch-before` / `-after` | `0x12` before and after adding a limit | Windows software | 1059 |
| `led-bar-graph-before` / `-after` | `0x0D` before and after adding a limit | Windows software | 1059 |
| `led-gradient-limits` | parameters 3-6 = 2, 388, 775, 775 | reported (aqdctl); bytes built from the asserted values | 1079 |
| `led-colour-*` (6) | 4-byte colours: hue (2), saturation, value | Windows software | 1020 |

Colours: `00FF00` → `01 FF FF FF`, `0000FF` → `03 FF FF FF`, `FFFFFF` →
`00 00 00 FF`, `800000` → `00 00 FF 80`, `FF8080` → `00 00 7F FF`, `FF00FF`
→ `04 FF FF FF`. The hue is degrees × 1535 / 360, rounded down
(`octo/rgbpx.rs` 263-288).

## Rules the tests show without bytes

| Rule | Test | Evidence |
|---|---|---|
| Effect codes `0x06` and `0x19`..`0x20` are refused by Coldplate | `octo/rgbpx.rs` 1102 | reported (aqdctl): the device stores them, LEDs dark |
| A settings write is read back and must match byte for byte, or Coldplate reports "did not take the settings as sent". The simulator's GET_REPORT after SET_REPORT must return the same bytes | `coldplate-device/src/octo.rs` 256-267, `write_settings` 171-176 | Coldplate's code; seen that the device does so |
| Coldplate sends nothing to firmware 1 (update mode) or below 1000. Two odd status reports pass, and the third gives the verdict | `session.rs` 6731, 6750, 6769; `versions.rs` 3-7 | Coldplate's rule |
| No override packet goes to firmware below 1017 | `session.rs` 6705; `versions.rs` 5 | Coldplate's rule; source open |
| A restart is detected when the uptime falls and the starts count rises, and `0x0F` then shows the settings in force | `session.rs` 6966 with `status-01`, `status-02` | seen (octo-protocol.md `0x0F`, Starting again in octo-behaviour.md) |
| Coldplate takes a `0x0F` value as its own only when it is the checksum of its latest write; the checksum of an earlier write of its own counts as a change made elsewhere | `session.rs` 7218 | Coldplate's rule. The device's `0x0F` also changes at an unsaved write, to the checksum in force before it (seen, octo-protocol.md line 58; [wire.md](wire.md) 5.5) |
| A temperature reading includes the sensor's offset: 30.00 °C + 15.00 gives 45.00 against a 40.00 limit | `octo/alarm.rs` 336 | assumed by Coldplate |
| The flow reading scales with pulses per litre: 2065 at 169 pulses would be 348 at 1000 (2065 × 169 / 1000, rounded down) | `octo/alarm.rs` 336 | assumed by Coldplate |
| A fan at 0 % shows no "no speed" flag (`0x08` at fan base + 12) | `octo/alarm.rs` 336 | seen (octo-protocol.md, fan flags) |
| Signal output 3 ("on, off while alarm") counts as acting at once | `octo/alarm.rs` 336 | seen (octo-behaviour.md) |

## Tests left out

| Test | Why |
|---|---|
| `octo/setting.rs` 751 | checks types only, no bytes |
| `octo/settings.rs` 389, 409, 423, 517 | Coldplate's diff and restore checks; only made-up bytes |
| `octo/alarm.rs` 336 | builds settings from values; the rules are listed above |
| `coldplate-device/src/octo.rs` 260 | 4 made-up bytes, read-back check only |
| `session.rs`, other tests | engine logic on made-up reports; no new bytes |
| `checksum.rs` | has no tests |
| `octo/backup.rs`, `octo/flow.rs` apart from line 103 | no tests with bytes |

## Open points

- Whether the settings-field tests use the values recorded or only the recorded positions. The protocol notes name other values: for example, sensor 2's limit was seen at 62.5 °C (`0x186A`), but the test uses 45.00 (`11 94`). The recordings are not in the repository.
- The status bytes listed as unexplained above: `0x01`, `0x09`..`0x0C`, `0x11`..`0x13`, `0x20`, `0x31`..`0x3C`, `0x65`..`0x74`, `0x135`, `0x139`, `0x13D`..`0x146`. A simulator must send something there. Bench measurements link `0x31` to sensor 1 ([wire.md](wire.md) 5.4). They link `0x74` to the unit of software sensor 16 ([wire.md](wire.md) 5). The words at `0x21`..`0x30` fit fan currents in 0.5 mA ([wire.md](wire.md) 5.4).
- Why fan 7 shows speed with 0 mA and 0 W.
- The device-answer bytes 10..11 and whether the profile byte follows `0x65C` at once. The test's profile 2 may be made up.
- The colour gradient default flags `0x0007`. The notes give only `0x08` and `0x10` for this effect.
- The Coldplate vectors omit sound packet `0x0A` and screen packet `0x0B`. The simulator's `tests/test_device.py` uses [tone recordings](../windows-guest.md#sound-bars-on-the-virtual-octo), [independent inputs](../windows-guest.md#independent-sound-inputs) and one [screen tick](../windows-guest.md#screen-lighting-on-the-virtual-octo). The physical response is open.
- The settings report the device holds from the factory. `led-factory-colour-sequence` is named "factory", but the notes say the factory state was never read.
- How the device answers a settings or names write with a bad CRC or a wrong length. No test covers it.
- The HID report descriptor, USB descriptors and the 1013-byte names dump are not in Coldplate's tests. They are in `fixtures/octo-1021/`.

## Contradictions

- `a_strip_override_scales_its_brightness_as_recorded` (`session.rs` 6782) sets strip 2 (channel 9) and is named "as recorded". The protocol notes say channel 9 is assumed and was never set (octo-protocol.md, Overrides). Only channel 8 was seen.
- `software_sensors_get_value_times_scale_plus_offset_as_measured` (`session.rs` 6162) adds the offset in °F before the conversion (100 °F + 12 gives 44.44 °C). The protocol notes say the order of scale, offset and conversion is open.
- The same test converts kelvin (300 K gives 2685). The protocol notes say the Windows software offers no K source. So that row cannot be "as measured".
- `choosing_an_effect_writes_the_record_recorded_for_it` says the colour gradient record was recorded. The protocol notes say the colour gradient is reported by aqdctl, from a high flow NEXT.
- `a_strip_brightness_is_stored_as_recorded` names 0, 10, 30, 50, 99.5 and 100 % as recorded. The protocol notes give the seen values as 1, 30, 50 and 90 % (`0x304` row). Only 30 % and 50 % appear in both.

## Checked

This page was checked against its sources on 2026-12-09.

- The settings checksum at status `0x0F` does not change only after a
  save. The test at `session.rs` 7218
  (`settings_with_the_checksum_of_an_older_write_of_coldplates_are_not_taken_for_its_own`)
  checks which checksum Coldplate counts as its own. Octo-protocol.md line
  58 saw `0x0F` change at unsaved writes too.
- Fan power: all 13 values are the floor exactly, not just within 0.01 %.
- Every whole vector with a checksum passes when recomputed.
- `led-factory-colour-sequence` equals record 2 of the fixture byte for
  byte, and record 8 apart from byte +0.
