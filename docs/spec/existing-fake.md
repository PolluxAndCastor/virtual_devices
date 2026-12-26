# The existing fake OCTO: an audit

Coldplate's own test kit has an older, simpler fake OCTO, `fake_octo.py`,
served over USB/IP. That test kit is not published. virtual_OCTO replaces
the fake. This page audits the fake, to explain where virtual_OCTO comes
from and why it differs.

It is for anyone who moves Coldplate's old test harness to the simulator,
or who wonders why the simulator departs from the old fake. It says what
the fake does and where it matches the documented device. It also says
where it does not, and what virtual_OCTO keeps, rewrites or adds. Line
numbers refer to the fake as audited.

Contents:

- [Sources and marks](#sources-and-marks)
- [Architecture](#architecture)
- [What it gets right](#what-it-gets-right)
- [Where it differs from the device](#where-it-differs-from-the-device)
- [USB/IP implementation](#usbip-implementation)
- [Faults and control API](#faults-and-control-api)
- [How the Coldplate harness uses it](#how-the-coldplate-harness-uses-it)
- [Bugs in the fake itself](#bugs-in-the-fake-itself)
- [Open points](#open-points)
- [Keep, rewrite, add](#keep-rewrite-add)
- [Checked](#checked)

## Sources and marks

FAKE, CHECK, LIB, F01, F02 and ISO live in Coldplate's unpublished test kit.

| Short | File |
|---|---|
| FAKE | `Coldplate/internal_use/tests/customer_uses/tools/fake_octo.py` (1068 lines) |
| CHECK | `Coldplate/internal_use/tests/customer_uses/tools/usbip_check.py` |
| LIB | `Coldplate/internal_use/tests/customer_uses/lib/fake_octo.py` |
| F01 | `Coldplate/internal_use/tests/customer_uses/workflows/f01_fake_service.py` |
| F02 | `Coldplate/internal_use/tests/customer_uses/workflows/f02_fake_faults.py` |
| ISO | `Coldplate/internal_use/tests/customer_uses/lib/isolation.py` |
| PROTO | `Coldplate/docs/devices/octo-protocol.md` |
| BEH | `Coldplate/docs/devices/octo-behaviour.md` |
| FW | `Coldplate/crates/coldplate-ui/src/firmware.rs` (the `--demo` model) |
| FIX | `fixtures/octo-1021/` in this repository (serial already replaced) |
| R | bench runs on the real OCTO, 12 Dec 2026, by test, as R:b1; reports in `local/bench/` (not published) |

A number after a short name is a line, as `FAKE 412`.

What the fake does is read from its code; the line says where. The marks
of [behaviour.md](behaviour.md#evidence-and-sources) apply to what the real
device does. Here FIX counts as read from the device, and **measured** comes
from BEH.

## Architecture

One Python process. Threads, no asyncio. All in FAKE.

| Part | Lines | What it is |
|---|---|---|
| Constants | 46-83 | dump folder `fixtures/octo-dump` (47), serial `99999-00001` (48), bus id `99-1`, bus 99 dev 1 (49-50), USB/IP version `0x0111` (51), report lengths 327/1631/1013 (58), save report bytes (59), fan bases (60), setup and channel offsets (61), override block `0xE5` (62), `0x7FFF` (63), 15 s software sensor life (64), 40 loops a second (65), fault table (67-80), string table (82), BOS bytes (83) |
| CRC | 86-102 | CRC-16/USB; `checksum_ok`, `sealed` |
| `Target` | 138-162 | the target-temperature loop, ported from FW |
| `Header` | 165-194 | what hangs on a fan header: `fan`, `pump` or `empty`, with a speed model and a current model |
| `Device` | 197-542 | settings, names, saved copies, overrides, software sensors, controllers, alarms, faults, counters, event log; builds the status report |
| `on_curve` | 545-553 | linear curve lookup, as FW 140-158 |
| `Connection` | 561-798 | one imported USB/IP session: URB loop, control, bulk, interrupt, unlink, fault hooks |
| `Server` | 811-909 | TCP listener, devlist and import, descriptors, the ticker thread |
| Control socket | 914-996 | JSON lines over a Unix socket |
| CLI | 999-1064 | `serve` and `ctl` |

Threads:

| Thread | Lines | Job |
|---|---|---|
| main | 890-909 | accepts TCP, 0.5 s accept timeout, one thread per socket |
| per socket | 844-876 | devlist or import; an import then runs `Connection.serve` (613-640) |
| ticker | 883-888 | every `--interval` s (default 1.0): `Device.step()`, then `Connection.tick()` |
| control | 959-982 | Unix socket accept loop, one thread per client |
| timers | 602-611, 764 | `threading.Timer` for slow answers |

Locks: `Device.lock` (RLock, 214) guards device state. `Server.urb_lock`
(RLock, 823) guards pending, held and answer queues. `Connection.send_lock`
(568) serialises socket writes.

Environment commands (`env`, 935-945):

| Command | Meaning |
|---|---|
| `water` | sensor 1 in °C |
| `flow` | l/h |
| `drift` | sensor 1 swings 30 ± 1.5 °C over 600 s with ±0.03 noise (366) |
| `sensors` | {n: value or "none"} |
| `headers` | {n: "kind:max_rpm"} |

Default headers (215-216):

- fans 1-6 with top speeds 1715, 1477, 1405, 1363, 1490, 1392 rpm;
- header 7 a pump: 800 rpm at ≤20 %, 4800 at 100 % (177);
- header 8 empty.

## What it gets right

| Behaviour | Fake | Device source |
|---|---|---|
| CRC-16/USB over byte 1 to the last two, big-endian | 86-102 | PROTO 32-41, seen |
| Status report: 327 bytes, ID 1, no checksum | 58, 479-527 | PROTO 45, seen |
| Status cadence about 1 s on interrupt IN 0x83 | 883-888, 784-798 | PROTO 45, seen |
| Serial as two halves at status `0x03` | 202-203 | PROTO 55, seen |
| Uptime at `0x14` in 0.1 s | 486 | PROTO 59, seen |
| Starts at `0x18`, +1 at a power cut | 212, 241, 487 | PROTO 60, seen |
| Operating time at `0x1C` in 1200 s steps | 488 | PROTO 61, seen (steps); but see the restart bug below |
| Temperatures at `0x3D`, `0x7FFF` when absent | 489-490 | PROTO 62, seen |
| Software sensors at `0x45`, raw as sent | 491-492 | PROTO 63, seen |
| Fan block layout, 13 bytes at `0x7D`… | 60, 495-511 | PROTO 68-71, seen |
| Fan power = floor(V × I) in 0.01 W | 499 | decoded from FIX `input-01.bin`: fans 1-6 give 15, 3, 3, 4, 4, 3 from 12.16 V and 13, 3, 3, 4, 4, 3 mA |
| Torque = power / ω, truncated, 0.01 Ncm | 501 | PROTO 70, seen; truncation decoded from FIX (25, 5, 5, 8, 7, 5 match `int`) |
| Totals `0x77`, `0x79` are sums of the fans | 512-523 | PROTO 65-66, seen (87 % of reports); FIX sums match exactly (30 mA, 32) |
| Voltage 0 when the output is 0 | 503 | FIX fan 8 at 0 %: 0 V, seen |
| Pump header current 0 | 192 | FIX fan 7: 0 mA, 0 W at 33.23 %, seen (that setup only) |
| Flag `0x04` while boosting, `0x08` 5 s after output without speed, cleared at output 0 | 508-511, 461-464 | PROTO 71, seen; BEH 228-232, measured |
| Override words and controller output at `0xE5` + 8n | 514-518 | PROTO 73-82, seen |
| A follower's `0xE5` controller word shows the leader's | 453, 518 | decoded from FIX: fans 1, 2, 4, 5, 6 follow fan 3 and all read 3080 |
| Alarm words `0x137` now, `0x13B` since start, kept until the switch goes off | 465-476, 525-526 | PROTO 85-90, seen |
| Settings GET/SET as feature report 3, whole, in force at once | 287-303 | PROTO 92-95, seen |
| Names GET/SET as feature report 8, whole | 304-307 | PROTO 312-315, seen |
| Save is output report 2, the 11 fixed bytes | 59, 311-318 | PROTO 99-100, seen |
| Saved copies survive a power cut; unsaved writes are lost | 209-210, 236-245 | BEH 192-198, measured |
| Overrides and software sensors gone after a power cut | 225-227 | BEH 196-198, measured; overrides assumed (BEH 185-186) |
| Software sensor packet `0x04`, 51 bytes, CRC, `0x7FFF` neither sets nor renews | 328-335 | PROTO 341-352, 401, seen |
| Software sensor lapses after 15 s from its own last value | 64, 437-439 | PROTO 400, seen (15.0-15.1 s) |
| Override packet `0x0C`, 63 bytes, three blocks of ten | 336-339 | PROTO 404-414, seen |
| Device query `C8 64` answered with 12 bytes on bulk IN 0x81 | 325-327, 346-349 | PROTO 443-456, seen |
| Query answer: `0x64`, serial halves, 1000, firmware, profile, zero | 348-349 | PROTO 449-456, seen |
| No answer waits on bulk IN without a query | 775-782 | assumed; CHECK 266 relies on it |
| Power preset: output = preset, limits ignored; input offset added | 396-400 | BEH 12-15, 175-182, measured |
| Override formula (controller + out offset) × scale, clamp 0-100 | 393-394, 421 | BEH 167-173, measured |
| Fallback power exactly, not fitted, when the source has no value | 401-405 | BEH 154-159, measured |
| No source (`0xFFFF`) or absent sensor falls back at once | 380-386 | BEH 164, measured |
| Curve: linear between points, held past the ends | 545-553 | BEH 17-19, measured |
| Curve runs or stops; startup temperature restarts it; a running curve follows below it | 419-422 | BEH 22-38, measured |
| Output = min + c × (max − min); hold-minimum when stopped | 423-429 | BEH 20, 25, measured |
| Target loop: 40 a second, P and D summed then floored, I part in 1/131072, D memory steps every N-th loop, hysteresis dead band, P overflow wraps | 138-162 | BEH 43-71, 96-114, measured |
| Target loop stands still outside target mode or without a value | 407-414 | BEH 62-65, measured |
| Settings writes do not reset run state or D memory | 297-303 | BEH 29-30, 111-114, measured |
| Followers take the leader's controller and output; own override, limits and hold ignored; own start boost acts; chains; self-follow keeps output | 441-459 | BEH 122-133, measured |
| Start boost: 100 % while output > 0 and no speed signal | 457-459 | BEH 137-144, measured |
| Empty header with boost stays at 100 % | 180-182, 457-459 | BEH 149, measured |
| Fan starts at 10 %, keeps turning down to 5 % | 180 | BEH 151, measured (fan 1) |
| Stalled fan current 7 mA | 194 | BEH 152, measured |
| No alarm changes an output | 465-476 | BEH 225-226, measured |
| Profile is only the byte `0x65C`; the device keeps no profile store | 349 | PROTO 458-471, 523-530, seen |
| Device descriptor, configuration (65 bytes), HID descriptor, report descriptor served from the dump | 817-822 | FIX `usb-descriptors.bin`, `lsusb-v.txt`, seen |
| Strings 1-5 | 82 | FIX `lsusb-v.txt`: manufacturer, `OCTO`, serial, `Default`, `Device`, seen |
| BOS, 33 bytes | 83 | FIX `lsusb-v.txt` 99-117: the same bytes, seen |
| Device qualifier stalls | 827-836 | assumed for a full-speed device; FIX `lsusb-v.txt` prints no qualifier, so the real one gave none |
| GET_STATUS (device) answers `0x0000` | 715-716 | FIX `lsusb-v.txt` 118-119, seen |

## Where it differs from the device

### Identity and serial

| Topic | Fake | Device | Fix |
|---|---|---|---|
| Serial halves | default `99999-00001`; `serial_halves` clamps each half to 65535 (105-107), so reports say `65535-00001` while the USB string and `HID_UNIQ` say `99999-00001` (82, 1047) | halves are 16-bit and print as the string (PROTO 55, seen); the two always agree (assumed: one number) | default `10000-00001` (`0x2710 0x0001`, FIX); refuse a half above 65535 instead of clamping |
| Hardware word `0x07` | copied from the dump (206) | 1000 (PROTO 56, seen) | keep; FIX holds 1000 |
| Firmware fault | changes status and query only (281-283) | the USB `bcdDevice` stays `0x0100` in FIX (seen); whether it follows firmware is open | keep |

### Status report

| Field | Fake | Device | Fix |
|---|---|---|---|
| `0x0F` saved checksum | changes only at a save (316) | also changes at an unsaved write, to the checksum in force before it (PROTO 58, seen on 2026-12-03; measured, R:b1); a names write leaves it | model the measured rule; `save-only` stays a host-test switch |
| `0x1C` operating time | `operating + 1200 × floor(uptime / 1200)` from the dump base (213, 488); a restart resets `started`, so steps earned before it are lost and the value falls | a running total in 1200 s steps (PROTO 61, seen steps, assumed meaning); each start adds 1 modulo 1200 (decoded, [behaviour.md](behaviour.md) "Operating seconds") | keep a running total that survives restarts; add 1 per start |
| Output power rounding | `round(power × 100)` (502) | FIX fan 1: controller 3080, min 3 %, max 100 % gives 3287.6; the device reports 3287 (decoded: truncation; also all 13 fitted outputs of Coldplate's two recorded reports, [golden.md](golden.md)) | truncate |
| Controller rounding | `round(controller × 100)` (518), float curve (416-418) | FIX pump channel 7 at 33.87 °C: the curve gives 3117.99, the device reports 3117 (decoded, one report: truncation) | integer curve maths, truncating |
| Strip blocks `0x125`, `0x12D` | writes only the scale word (519-521); brightness word left from the dump | last word is the brightness lit with (PROTO 83, assumed); its link to `0x304` and the scale is open (PROTO 576) | add as assumed; mark it so |
| Undocumented bytes | `0x01-0x02`, `0x09-0x0C`, `0x11-0x13`, `0x20-0x3C`, `0x135-0x136`, `0x139-0x13A`, `0x13D-0x146` copied static from the dump | open; FIX reads `0x0002` at `0x01`, and `2710 2710 FFFF` at `0x141` | copy from FIX; list them as open |
| Temperature offsets | adds settings `0x0A + 2n` to the reported value (370) | stored there (PROTO 125, seen); that the report includes it is assumed | keep, marked assumed |
| Flow `0x7B` | from the pump's speed, 40-150 l/h (374-378), unless `env flow` | 0 in every report: no flow meter fitted (PROTO 67, seen); unit 0.1 l/h reported | default 0; flow only from a configured flow meter |
| Flow meter settings | `0x06` pulses per litre and `0x08` correction ignored | they shape the reading (PROTO 123-124, seen as stored); how is assumed | model pulses → flow when a meter is simulated |
| Pump at 0 % | still turns 800 rpm (177) | not a device fact: an environment choice | make the pump curve configurable |
| GET_REPORT of input 1 on EP0 | answered with the status report (726) | open: not in any recording | keep; mark assumed |

### Settings, names, flash and RAM

| Topic | Fake | Device | Fix |
|---|---|---|---|
| Settings write validation | accepts only 1631 bytes, good CRC, `0x0002` at `0x01` (300) | open: what the device does with a bad write | keep, mark assumed; make each check switchable |
| A refused write | answered with status 0 all the same (741-745) | open | keep; record it |
| Save validation | only the exact 11 bytes (313) | open whether the device checks the CRC or the bytes | keep, assumed |
| Save as a feature report (SET_REPORT type 3, ID 2) | stalls (732-735) | the kernel driver sends this after each write (PROTO 105, reported). Acknowledgement and status checksum change measured (R:b2) | accept it as a save, persistence assumed |
| Names at power loss | restores the last saved names (240) | an unsaved names write leaves factory names after a cut (PROTO 333, seen), and likely spoils earlier saved names (PROTO 334, assumed) | names invalid between a names write and the next save; factory names table |
| Factory names | none | `Fan 5 `…`Fan 8 ` with a trailing space, `Sensor 1`, a space in slot 25 (PROTO 333, seen; factory assumed); others open | add the known ones; mark the rest open |
| Settings from weeks before at a start | not modelled | seen twice (PROTO 110-115; BEH 200-207); cause open | add as a fault |
| Flash across simulator restarts | none: every process start reads the dump | the device keeps flash | add a state file |
| Uptime and starts at process start | dump values, no start counted | n/a | count a start on launch |

### Controllers

| Topic | Fake | Device | Fix |
|---|---|---|---|
| I part wrap | Python integers, clamped, never wrap (145) | wraps in signed 32 bits (BEH 77-90, measured: I 30000 at 279 K cycles); FW 45-48 wraps | wrap as FW |
| Loops per step | always 40 per `step()` (412), whatever `--interval` | 40 a second (BEH 45, measured) | loops from elapsed time |
| Loop timing inside a second | all 40 loops on one sample at report time | the device loops every 25 ms on live readings | run the loop on its own 25 ms clock |
| Flow as a source (4) | always "no value" (380-386), though the fake reports a flow | falls back with no flow meter (BEH 165, reported); with one, the controller reads the number (PROTO 172-179, assumed) | read the flow when a meter is simulated |
| Software sensor life | checked once a step (437-439), so 15-16 s | 15.0-15.1 s (PROTO 400, seen) | check on a finer clock |
| Curve with unsorted points | `on_curve` assumes sorted | open | keep; note it |
| Invalid mode byte (> 10) | keeps last drive (449-453) | open | keep; note it |
| Curve run state after a start | starts running (229) | open (BEH 440); FW does the same | keep, assumed |
| Target → curve switch | same run rule | not measured (BEH 40-41, 439) | keep, assumed |

### Fans, boost, alarms, signal output

| Topic | Fake | Device | Fix |
|---|---|---|---|
| Boost length on a real fan | ends at the next step once rpm > 0: about one interval | 2-3 s (BEH 148, measured) | speed signal shows only after a spin-up time |
| 3 % cycle | rough: rpm decays with 1.5 s time constant, snaps to 0 under 50 rpm (186-188) | boost, stop at 3 %, speed held about 3 s, boost again: about 6 s cycle (BEH 150, measured) | tune the header model |
| Speed alarm | after 5 s without speed (468) | about 5 s (BEH 220, measured); FW raises at once (302) | keep 5 s |
| Temperature alarm above limit | at once (471) | about 2 s (BEH 217, measured) | delay 2 s |
| Temperature alarm, sensor absent | never: `None` skipped (471) | raised 1.7 to 2.7 s after the switch (R:b17, measured; BEH 218; PROTO 303); FW raises (312) | raise it after 2 s |
| Negative alarm limits | read signed (471) | written signed (PROTO 304); read signed (R:b18, measured) | keep |
| Flow alarm | flow below limit (473) | the same (PROTO 89, assumed bit; BEH 219) | keep |
| Signal output `0x64F` | not modelled | four modes (PROTO 302, seen as stored); behaviour not measured (BEH 432) | add its state to `state`, marked assumed |

### Overrides, software sensors, RGBpx, sound

| Topic | Fake | Device | Fix |
|---|---|---|---|
| Strip overrides (channels 8, 9) | stores offsets too; shows only the scale | scale only, offsets 0 (PROTO 420-421, seen for strip 1) | keep |
| Bad CRC on `0x04` or `0x0C` | ignored, logged "refused" (343) | open | keep, assumed |
| Units byte of `0x04` | ignored | the device keeps the number as sent (PROTO 63, seen) | keep |
| Sound packet `0x0A` | counted when 51 bytes; no CRC check (340-341) | 51 bytes with CRC, about 31 a second during playback (PROTO 291-296, wire.md 9.3, seen) | check the CRC and keep the last payload |
| Unknown bulk packet | its fault target falls back to `sensors` (750) | n/a | give it its own target |
| RGBpx effects | settings bytes only | nothing to observe without LEDs (BEH 377-378) | keep; nothing more to add |
| EPROTO after releasing interface 0 | not modelled | reported by open-aqua (PROTO 432-441) | add as a fault |

### Query

| Topic | Fake | Device | Fix |
|---|---|---|---|
| Packet match | exactly 2 bytes `C8 64` (325) | open for longer packets | keep |
| Queued answers | every query queues one; answers wait until read, FIFO (770-782) | open | keep |
| Short bulk IN read | answer cut to the URB length, rest dropped (782) | a real device would overflow (`-EOVERFLOW`); assumed | return overflow status |
| Profile byte | settings in force, `0x65C` (349) | "active profile" (PROTO 455, seen) | keep |

### Timing

| Topic | Fake | Device | Fix |
|---|---|---|---|
| Report period | `wait(interval)` after each step: drifts by the step time (884) | about once a second (PROTO 45, seen) | fixed-rate clock |
| A report with no URB waiting | skipped (789-790) | open | keep |
| Control report spacing | none | Coldplate waits 200 ms; 150 ms worked (BEH 443, open) | none needed; note it |
| Report split over URBs | one chunk per tick (792-797): a 327-byte report read in 64-byte URBs takes six seconds | the six packets go out on consecutive polls, every 5 ms (bInterval 5, FIX; assumed) | send the rest at once |

## USB/IP implementation

### Operations

| Op | Lines | Behaviour |
|---|---|---|
| `OP_REQ_DEVLIST` 0x8005 | 851-858 | reply `0x0111`, `0x0005`, status 0, count 1, the 312-byte device record and two interface entries `FF 00 00 00`, `03 00 00 00`. Count 0 while imported (Linux usbipd may list it anyway: assumed) |
| `OP_REQ_IMPORT` 0x8003 | 859-872 | reads 32-byte bus id; other than `99-1`, or already imported: status 1, header only. Else status 0 plus the device record |
| Device record | 838-842 | path `/sys/devices/fake-octo/usb99/99-1`, bus id `99-1`, bus 99, dev 1, speed 2 (full), `0c70:f011`, `bcdDevice 0x0100`, class from the device descriptor, configuration 1, one configuration, two interfaces |
| Other op codes | 859-861 | socket closed |

`TCP_NODELAY` is set (845). Listens on 127.0.0.1 by default; `--host 0.0.0.0`
for VMs (1028). `--port 0` takes a free port and writes it to `--ready` (896-898).

### URBs

| Step | Lines | Behaviour |
|---|---|---|
| Header | 616-619 | 48 bytes: command, seqnum, devid, direction, ep |
| `CMD_SUBMIT` | 620-630 | reads flags, length, start frame, packets, interval, setup. Reads OUT data when direction 0 and length > 0. Skips 16 bytes per ISO descriptor when packets > 0 (signed, so −1 is skipped) |
| `CMD_UNLINK` | 631-633, 642-650 | removes the victim from `held` or the IN queues; `RET_UNLINK` −104 (`ECONNRESET`) if found, 0 if not |
| Other command | 634-636 | logged, connection closed |
| Routing | 652-664 | ep 0 control; ep 2 OUT bulk; ep 1 or 3 IN queued; anything else `EPIPE` |
| `RET_SUBMIT` | 594-597 | echoes devid (the protocol says 0 there; vhci ignores it), direction and ep 0, status, actual length, start frame 0, packets 0, errors 0, 8 zero bytes, then IN data |
| OUT actual length | 674-675 | the full length |
| Delays | 602-611, 676-677 | a timer sends the reply later; the URB sits in `held` so an unlink cancels it |
| Hang | 670-673 | URB put in `held`, never answered |
| Drop | 666-669 | socket closed |
| Bulk IN 0x81 | 657-661, 770-782 | URBs queue; each answer goes to the oldest URB |
| Interrupt IN 0x83 | 657-659, 784-798 | URBs queue; the ticker answers one per tick with a fresh report, or the rest of a split one |
| Endpoint halt | none | a stall leaves no halted state; `CLEAR_FEATURE` is accepted and does nothing |

### Control requests

| bmRequestType, bRequest | Meaning | Answer | Lines |
|---|---|---|---|
| `80 06` type 1 | device descriptor | 18 bytes, cut to wLength | 707-711, 828-829 |
| `80 06` type 2 index 0 | configuration | 65 bytes | 830-831 |
| `80 06` type 3 | string 0 (LANGID `0x0409`), 1-5 | UTF-16LE; language ignored; others stall | 126-133 |
| `80 06` type 0x0F | BOS | 33 bytes | 834-835 |
| `80 06` other types | qualifier, other speed, … | stall | 836 |
| `81 06` type 0x21 / 0x22, wIndex 1 | HID descriptor (9) / report descriptor (60) | served | 712-714 |
| `80 00` | GET_STATUS device | `00 00` | 715-716 |
| `80 08` | GET_CONFIGURATION | `01`, even before SET_CONFIGURATION | 717-718 |
| `81 0A` | GET_INTERFACE | `00` | 719-720 |
| `00/01/02` with 01, 03, 05, 09, 0B | CLEAR_FEATURE, SET_FEATURE, SET_ADDRESS, SET_CONFIGURATION, SET_INTERFACE | accepted, no effect | 721-722 |
| `21 0A`, `21 0B` | SET_IDLE, SET_PROTOCOL | accepted | 723-724 |
| `A1 01` (3,3), (3,8), (1,1) | GET_REPORT settings, names, status | report, cut to wLength; read faults apply | 725-730 |
| `A1 01` other | | stall | 728-729 |
| `21 09` (3,3), (3,8), (2,2) | SET_REPORT settings, names, save | status 0; write faults apply | 731-745 |
| `21 09` other | feature 2, … | stall | 733-735 |
| `81 00`, `82 00` | GET_STATUS interface, endpoint | stall | 746-747 |
| `A1 02`, `A1 03` | GET_IDLE, GET_PROTOCOL | stall | 746-747 |
| `C0 07` wIndex 7 | MS OS 2.0 descriptor set | stall | 746-747 |
| anything else | | stall, logged | 746-747 |

The BOS announces an MS OS 2.0 descriptor set, which Windows asks for with
`C0 07 0000 0007 00B2`. The fake stalls that request. The set and what it
does are in [wire.md](wire.md) 1.5. Without it the Windows software may not
reach the bulk interface.

### Not there

- usbredir: none. [usbredir.md](usbredir.md) says what QEMU's usbredir
  needs.
- Packet-sized interrupt data: under usbredir a report goes as 64, 64, 64,
  64, 64, 7 ([usbredir.md](usbredir.md), "Interrupt IN").
- Bus reset: never seen by USB/IP. Under usbredir a reset arrives as a
  message ([usbredir.md](usbredir.md), "reset received").
- More than one importer, by design.

## Faults and control API

### Faults (FAKE 17-30, 67-80, 253-283)

Each takes `targets`, `count` and `value`. A count runs down per trigger
(274-277). `disconnect` defaults to count 1 (263-264). Groups: `reads` =
status, settings, names, query; `writes` = write-settings, write-names,
save, sensors, overrides.

| Fault | Default targets | Effect | Lines | Keep |
|---|---|---|---|---|
| `garbage` | status, settings, names, query | random bytes; status keeps byte `01` | 698-699, 760-761, 794-795 | yes |
| `slow` | settings, names, query, writes | reply late by `value` ms (1500); a late query answer waits for the next read | 692-694, 762-764 | yes |
| `checksum` | settings, names | last two bytes XOR `5A A5` | 700-701 | yes |
| `stall` | writes | `EPIPE`, nothing applied | 688-689 | yes |
| `hang` | writes | never answered until unlinked | 686-687 | yes |
| `disconnect` | writes | TCP dropped at the write; state kept | 684-685 | yes |
| `firmware` | none | status and query report `value` (9999) | 281-283 | yes |
| `silent` | status | no status reports; URBs stay queued | 786-787 | yes |
| `reject` | writes | acknowledged, not kept | 739-740, 755-757 | yes |

Faults to add:

- short or long status report;
- a status report with another serial or firmware (Coldplate drops those,
  PROTO 47-51);
- stale repeated report;
- old settings at a start (PROTO 110-115);
- factory names at a start;
- `EPROTO` on feature reports after interface 0 is released (PROTO
  432-436, reported);
- a halted endpoint that needs `CLEAR_FEATURE`;
- link latency for the VM path.

### Control socket (FAKE 914-996)

JSON object per line in, `{"ok": true, …}` or `{"ok": false, "error": …}`
per line out.

| `cmd` | Fields | Reply | Lines |
|---|---|---|---|
| `state` | | see below, plus `attached`, `port` | 917-921 |
| `events` | | last 400 lines `time kind: text` | 922-923 |
| `fault` | `name`, `on`, `targets` (list or comma string), `count`, `value` | `faults` | 924-930 |
| `clear` | | `faults: {}` | 931-934 |
| `env` | `water`, `flow`, `drift`, `sensors`, `headers` | `environment` | 935-945 |
| `restart` | | drops the connection, power cut; `starts` | 946-949 |
| `disconnect` | | drops the connection | 950-952 |
| `quit` | | stops the server | 953-955 |

`state` (529-542) holds these keys:

- `serial`, `firmware`;
- `settings`, `names`, `saved-settings`, `saved-names` (hex);
- `overrides` (10 × [in, out, scale]);
- `software` (16 raw or null);
- `drive` (8 × controller, output, rpm, boost);
- `temperatures`, `flow`, `alarms` [now, seen];
- `faults`, `counters`, `starts`, `environment`.

Counter kinds (247-249): `write-settings`, `write-names`, `save`, `query`,
`sensors`, `overrides`, `sound`, `refused`, `rejected`, `fault`, `power`,
`attach`, `detach`, `disconnect`.

`ctl` words (999-1021): `fault NAME [on|off] key=value…`; `fanN=kind:rpm`;
`sensorN=value|none`; `targets=a,b`; other values parsed as JSON when they
can be; one JSON argument passes through.

## How the Coldplate harness uses it

What the old harness needs from the old fake. The new simulator is not a
drop-in: the harness must move to it.

- It loads one file, `tools/fake_octo.py`, by path. The simulator is a
  package: the harness calls `virtual_octo.control.control` and takes its
  constants from the `virtual_octo` modules instead.
- It attaches over USB/IP to the host itself. The simulator forbids that
  ([AGENTS.md](../../AGENTS.md)). The harness must attach inside a VM, over
  usbredir or with `usbip attach` in the guest to 10.0.2.2.
- It uses the serial `99999-00001`, which does not fit two 16-bit halves.
  The simulator refuses it.

| Contract | Where | Detail |
|---|---|---|
| Command line | LIB 98-107 | `serve --port 0 --control PATH --ready FILE --interval 1.0 [--fault N[=V]]… [--firmware N] [--settings FILE]`; also `--host`, `--serial`, `--names` (FAKE 1027-1037) |
| Start | LIB 108-117 | stdin and stdout null, stderr to `server.log`, own session; ready when both the port file and the socket exist, within 5 s |
| Control client | LIB 37-39, 119-123 | loads `tools/fake_octo.py` by path and calls its `control(path, request)`; the module must also give `DUMP`, `STATUS_LEN`, `SETTINGS_LEN`, `NAMES_LEN`, `FAN_BASES`, `CHANNEL`, `CHANNEL_LEN`, `NO_VALUE`, `SAVE_REPORT`, `BUSID`, `BUSNUM`, `DEVNUM`, `USBIP_VERSION`, op codes, `EPIPE`, `ECONNRESET`, `SERIAL`, `checksum_ok`, `sealed`, `u16`, `i16`, `put16`, `recv_exact` (CHECK) |
| Attach | LIB 146-161 | old harness only: `sudo usbip --tcp-port PORT attach -r 127.0.0.1 -b 99-1` on the host, which the simulator forbids; attach inside a VM instead |
| Finding it | LIB 64-74 | hidraw whose `HID_UNIQ` is `99999-00001` and `HID_ID` ends `00000C70:0000F011` |
| vhci port | LIB 34, 49-61, 171-172 | devid `00630001`: bus 99, dev 1 must stay |
| Detach and restart | LIB 174-199 | `usbip detach -p`; `restart` then wait for detached and attach again |
| Isolation | LIB 163-169; ISO 60-66 | a view with links to only the fake's hidraw and HID entries, bind-mounted in a user and mount namespace |
| Child runs | LIB 329-347 | refuses unless every hidraw and HID device has `HID_UNIQ=99999-00001` |
| Report serial | LIB 32; F01 36, 64 | the old fake's service saw `65535-00001`; with the simulator it sees `10000-00001`, firmware 1021 |
| State keys read | F01 66-129; F02 113-133, 166, 232, 254 | `settings`, `names`, `temperatures[0]`, `flow`, `drive[0].rpm`, `software[15]`, `software[14]`, `overrides[1]`, `counters`, `attached`; CHECK also `saved-settings`, `faults` |
| Counters read | F01 84, 121; F02 131-133 | `save`, `query`, `write-settings`, `write-names` |
| Faults used | F02 149-296 | every one of the nine, with `targets`, `count`, `value` |
| Values F01 expects | F01 72-128 | water within 0.3 °C, flow within 2 l/h, fan 1 speed within 15 %; fan 1 at 70 % at least 1.8 × as fast as at 30 %; software sensor 16 raw 4250; override `[0, 1000, 1000]` and back to `[0, 0, 1000]` |
| Values CHECK expects | CHECK 202-417 | one device; interfaces `FF` and `03`; bad bus id and second import refused; full speed; descriptors as in the dump; string 3 = `SERIAL`; BOS 33 bytes; qualifier stalls; settings as the dump; names hold `Pump`; status serial `ffff0001`; firmware 1021; water 25-35 °C; reports 0.5-1.6 s apart; flow > 0; query answer `(65535, 1, 1000, 1021, 2)`; no bulk IN answer without a query; fan 8 empty at 40 %: 0 rpm and flag `0x08` by 6.5 s; uptime < 3 s after restart |

What changes with the new defaults:

| Change | Breaks | Way through |
|---|---|---|
| Serial `10000-00001` | LIB 31-32, 72, 339; F01 64; CHECK 225, 247, 264 | set both constants to `10000-00001`, the report serial too (not `65535-00001`). `--serial 99999-00001` is refused |
| A package, not one file | LIB 37-39, 119-123; CHECK | call `virtual_octo.control.control`; take constants from `virtual_octo.reports`, `virtual_octo.usbip` and `virtual_octo` |
| No attach on the host | LIB 146-161 | attach inside a VM: usbredir, or `usbip attach -r 10.0.2.2` in the guest |
| FIX profile 1, not 2 | CHECK 264 | read the profile from the fixture |
| Flow 0 by default | CHECK 256 (F01 77 compares with the fake's own flow, so it holds) | CHECK sets `env flow=…` first |
| Fixture folder `fixtures/octo-1021` | FAKE 47; CHECK 218, 234, 240 | keep `DUMP` pointing at it |

How the service reaches interface 0 inside the isolation view is not in
these sources (open): ISO hides only `/sys/class/hidraw` and
`/sys/bus/hid/devices`.

## Bugs in the fake itself

| Bug | Lines | Effect |
|---|---|---|
| Loops per step fixed at 40 | 65, 412 | any `--interval` other than 1.0 runs the target loop at the wrong rate |
| Operating time reset by `restart` | 223-224, 488 | `0x1C` falls back |
| Split reports one chunk per tick | 792-797 | a 327-byte report read 64 bytes at a time takes six seconds |
| Refused writes acknowledged | 741-745 | a wrong write looks like success; maybe right, but unrecorded as such |
| Unknown bulk packets count as `sensors` | 750 | `sensors` faults hit sound and unknown packets |
| Pump-made flow while flow source reads none | 374-386 | controllers and reports disagree |
| `serial_halves` clamps | 105-107 | string and reports disagree |
| `env headers` replaces the header object | 942-944 | its speed jumps to 0 |
| BOS hard-coded | 83 | not read from the fixture, unlike the other descriptors |

## Open points

- Whether the device answers GET_REPORT of input report 1 on EP0.
- What the device does with a settings or names write of the wrong
  length, a bad CRC, or another value at `0x01`.
- What the device does with a bad save.
- What it does with `0x04` and `0x0C` packets with a bad CRC.
- What it does with a query of another length, two queries before a read,
  and a short bulk IN read.
- Factory names beyond the six seen; factory settings.
- Undocumented status bytes listed above.
- Strip brightness word and its link to `0x304`, `0x306` and the scale.
- Whether interrupt reports wait when the host is not polling.
- Whether the device stalls or NAKs on EP0 while a control request hangs.
- Curve rounding: truncation is decoded from one report only (the fitting
  step is floored in three reports).
- Signal output behaviour.
- Flow meter maths from pulses and correction.
- Sound packet content.

## Keep, rewrite, add

| Part | Verdict | Reason |
|---|---|---|
| USB/IP devlist, import, bus id `99-1`, bus 99 dev 1 | keep | right for vhci; LIB finds the device by them |
| URB loop, `RET_SUBMIT`, unlink with `ECONNRESET`, held URBs | keep | the semantics are right; CHECK covers them |
| Interrupt IN queueing | rewrite | send a split report at once; fixed-rate clock |
| Bulk IN answer queue | keep | right; add overflow status for short reads |
| Control request table | keep, add | add MS OS 2.0, GET_STATUS for interface and endpoint, halt state |
| Descriptors from the fixture | keep | byte for byte; read BOS from FIX too |
| Serial handling | rewrite | `10000-00001`; refuse halves above 65535 |
| Report handlers (settings, names, save) | keep | right; make validation rules switchable and logged |
| Status report builder | rewrite | truncation, `0x0F` on unsaved writes, operating total, flow 0 by default |
| Flash and RAM | rewrite | names invalid until saved, factory names, state file across launches |
| Firmware model (`Target`, `own`, follow, boost) | rewrite as a port of FW | integral wrap, integer curve maths, a 25 ms loop clock |
| Header and fan physics | keep, rewrite parts | it fits BEH thresholds; add spin-up delay, configurable pump |
| Alarms | rewrite | absent sensors, 2 s temperature delay |
| Signal output | add | in `state`, marked assumed |
| Software sensors and overrides | keep | they match PROTO and BEH |
| Query | keep | it matches PROTO |
| Sound packet | keep, add | check the CRC; count the rate |
| Faults (nine) | keep | F02 uses all of them |
| More faults | add | old settings, factory names, other serial, `EPROTO`, halts, latency |
| Control socket and `state` keys | keep | LIB, F01, F02, CHECK read them |
| `ctl` word syntax | keep | used by hand and in docs |
| `env` | keep, add | add flow meter pulses and header layout |
| Event log and counters | keep | F01 and F02 count saves, queries, writes |
| usbredir | add | the QEMU path; packet-sized interrupt data, reset |
| `usbip_check.py` | rewrite | ties to the old dump: profile 2, flow > 0, `65535-00001` |

## Checked

This page was checked against its sources on 2026-12-09.

- Output rounding rests on more than one report. Coldplate's two recorded
  status reports (`fixtures/golden/vectors.json`) floor all 13 fitted
  outputs too. The curve step rests on FIX alone.
- `0x1C`: the known reports show +1 per device start, modulo 1200. The fix
  includes it.
- `serial_halves` (FAKE 105-107) and the default headers (FAKE 215-216)
  match.
