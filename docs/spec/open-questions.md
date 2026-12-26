# Open questions

This page lists every fact the simulator needs to act like the real OCTO
(firmware 1021) that the sources do not give. It is for anyone who wants
to close a gap with a measurement, or to know how far a simulated
behaviour can be trusted.

The questions are grouped by the cheapest way to answer them:

- (a) reading only: status reports, settings and names reads, descriptor
  reads, passive capture with usbmon, the kernel log;
- (b) writing to the real OCTO;
- (c) the Windows software in a VM;
- (d) a power cut or bench hardware.

Each row says why it matters for parity, what is known now, and the
cheapest way to answer it. An answered row says **answered** in "Known now".

Evidence marks are defined in
[behaviour.md](behaviour.md#evidence-and-sources). Short forms are those of
[wire.md](wire.md#conventions), [behaviour.md](behaviour.md) and
[hosts.md](hosts.md#conventions). They include P, B, A, F, D, `desc`,
`descriptors/`, `in01`, `f03`, `f08` and `lsusb`. R stands for the bench
runs on the real OCTO of 12 Dec 2026. W stands for the Windows guest runs
against both devices.

| Priority | Meaning |
|---|---|
| **1** | a host fails or behaves differently without it |
| **2** | a value differs from the device |
| **3** | an edge case no known host sends |

Contents:

- [Rules for answering](#rules-for-answering)
- [(a) Answerable by reading only](#a-answerable-by-reading-only)
- [(b) Answerable only by writing to the real OCTO](#b-answerable-only-by-writing-to-the-real-octo)
- [(c) Answerable only with the Windows software in a VM](#c-answerable-only-with-the-windows-software-in-a-vm)
- [(d) Answerable only with a power cut or bench hardware](#d-answerable-only-with-a-power-cut-or-bench-hardware)
- [Not to answer on the real OCTO](#not-to-answer-on-the-real-octo)
- [Disagreements between spec files](#disagreements-between-spec-files)

## Rules for answering

These come from [AGENTS.md](../../AGENTS.md) and Coldplate's `AGENTS.md`,
"Devices". They describe the real OCTO the bench runs used.

- Reading is always allowed. Any write needs the device owner's consent. It
  needs a baseline of settings and names first, and a byte-for-byte
  restore after.
- Output 7 drives the pump (f08 slot 6 `Pump`; `in01` fan 7 at 929 rpm).
  Never test on it, never touch its minimum.
- Output 8 is the test output: an empty header (`in01` `0xD8`: 0 V, 0 rpm;
  f03 `0x2AD` mode 0, preset 0). Channel 7 of the override packet is
  output 8.
- Software sensor 16 is unused in the dump (no channel names source 20).
  Use it as a test source.
- The Coldplate service feeds the pump's software sensors. Only the device
  owner stops or starts it. A test that sends `0x04` or `0x0C` packets while the
  service runs fights it; stop it first or run inside it.
- No firmware update, no factory reset, on the real OCTO or the simulator.
- Alarms only where nothing depends on them; the signal output has nothing
  connected (B:432).
- Captures and anything with the real serial go in `local/`.

## (a) Answerable by reading only

| # | Question | Why it matters | Known now | Cheapest way | Prio |
|---|---|---|---|---|---|
| a1 | The 178 bytes of the MS OS 2.0 descriptor set | Windows reads it to choose interface 0's driver. Without it the Windows software may not reach the bulk endpoints: no software sensors, overrides or profile query | **answered**: read on 9 Dec, WinUSB on interface 0 with one GUID (seen, `descriptors/msos20.bin`; [wire.md](wire.md) 1.5) | One vendor IN control transfer `C0 07 00 00 07 00 B2 00` through usbfs on EP0 (device recipient: no interface claim needed). It is a descriptor read under MS OS 2.0 rules. Or (c1) | 1 |
| a2 | Raw BOS bytes | Linux and Windows read 5 then 33 bytes and check them | **answered** (seen, `descriptors/bos.bin`) | GET_DESCRIPTOR `80 06 00 0F 00 00 21 00` through usbfs | 1 |
| a3 | String 0: the LANGID list | Linux uses its first ID for every string; Windows asks for it | **answered**: `0x0409` only (seen, `descriptors/string0.bin`) | GET_DESCRIPTOR `80 06 00 03 00 00 FF 00` through usbfs | 1 |
| a4 | Raw bytes of strings 1 to 5 (bLength, padding) | `HID_UNIQ`, Windows instance ID | **answered** (seen, `descriptors/`); string 3's real bytes stay out of the repository | GET_DESCRIPTOR string n, langid `0x0409`, wLength 255. Do not store string 3 in the repository | 2 |
| a5 | Answer to string `0xEE` (MS OS 1.0) | Windows asks once per VID/PID/bcdDevice; a wrong answer can change driver choice | **answered**: `MSFT100`, vendor code 7 (seen, `descriptors/string0xEE.bin`). Windows 11 did not ask (W) | GET_DESCRIPTOR `80 06 EE 03 00 00 12 00` through usbfs | 2 |
| a6 | Device qualifier: stall, or 10 bytes | Linux asks 3 times at every plug-in ([hosts.md](hosts.md) #7a); Windows may ask | **answered**: stall (seen, `descriptors/` README) | Search the kernel log since boot for "not running at top speed" on the OCTO's port (none means no 10-byte answer). Then GET_DESCRIPTOR `80 06 00 06 00 00 0A 00` to tell stall from a short answer | 2 |
| a7 | Other-speed configuration (type 7), GET_STATUS of interface and endpoint, GET_CONFIGURATION, GET_INTERFACE | Hosts may send them; a wrong stall can fail a call | Other-speed configuration stalls; GET_CONFIGURATION answers `01`; device GET_STATUS `00 00` (seen, `descriptors/`). GET_STATUS of interface and endpoint and GET_INTERFACE **open** ([hosts.md](hosts.md) open points) | usbfs control reads with device recipient; interface 1 is held by usbhid, so its recipient requests need a passive capture instead (a20) | 3 |
| a8 | GET_REPORT input `0x01` on EP0 | Windows `HidD_GetInputReport` and any hidraw `HIDIOCGINPUT` send it | **open** ([wire.md](wire.md) 3) | `HIDIOCGINPUT(327)` on the hidraw node: answer or `EPIPE` | 2 |
| a9 | GET_REPORT with wLength other than the report length; GET_REPORT of an undeclared ID (feature 1, 2, 4, input 3) | Hosts that size buffers wrongly; Coldplate's `dump` retries at the descriptor length | `min(wLength, length)` **assumed** ([wire.md](wire.md) 3). The Windows software asks names with wLength 1631 (seen, W) | `HIDIOCGFEATURE` with 64, 1630, 1632, 4096 bytes for ID 3; with IDs 1, 2, 4. All are reads | 2 |
| a10 | Two feature reads with no gap: does the device need 200 ms between control reports? | Decides whether the simulator may stall fast requests, as hosts were told (`CTRL_REPORT_DELAY`) | Reads 150, 100, 50, 10 ms after a write worked; 0 ms after, one of three refused with `EPIPE` (measured, B:443; R:b6). The kernel sends its save with no gap after a write ([hosts.md](hosts.md) 3.4). Two back-to-back reads without a write: **open** | Two `HIDIOCGFEATURE(1631)` back to back, then 50 in a row; count `EPIPE` | 2 |
| a11 | `EPROTO` on feature requests right after interface 0 is released after a bulk packet | open-aqua reported it; a fault the simulator could offer | **reported** (P:432-441); never seen by Coldplate | `coldplatectl info` (query only), then `coldplatectl get` at once, 20 times | 3 |
| a12 | Phase, period and jitter of status reports on `0x83`; drift against uptime `0x14` | Kernel `ENODATA` after 2 s; Coldplate samples on each report; the simulator's clock | The mean was 1009.988 ms over 299 intervals (R:a12). First phase at power-on and long-term drift remain open. | `coldplatectl probe` for 10 min with host timestamps, or a usbmon capture; compare report times with `0x14` | 2 |
| a13 | Does a report wait or drop while no host polls `0x83`? Is the first report after opening fresh or stale? | usbredir and USB/IP hosts start polling late; Coldplate's 2.5 s "silent" check | **open** ([existing-fake.md](existing-fake.md) open points) | With `aquacomputer_d5next` unbound (host change only), open hidraw after 10 s idle; compare the first report's `0x14` with the clock | 3 |
| a14 | Meaning of status `0x20`, `0x31..0x3C` (live bytes); `0x21..0x30` as fan currents in 0.5 mA | Report bytes must follow changing inputs | In 300 reports `0x31` tracks sensor 1 inversely. Totals match the fan sums together in 275. Other live words and exact conversion remain open (R:a14). | Log 24 h of reports; correlate each word with temperature, rpm, supply, uptime, fan current. Compare with the firmware 1019 status report in the kernel repository's `re-docs/PROTOCOLS.md` (P:30) | 2 |
| a15 | Status `0x01..0x02`, `0x09..0x0C`, `0x11..0x13`, `0x135`, `0x139`, `0x13D..0x140`, `0x141`, `0x143` (`0x2710`), `0x145` (`FF FF`) | Static now; may change with state | Constant in four reports ([wire.md](wire.md) 5, 11) | Same 24 h log; also reports right after a restart and after a save | 3 |
| a16 | Status `0x65..0x74`: software sensor units? | If they are units, a fed sensor with unit 3 shows `03` there | **answered** for sensor 16. `0x74` echoed 3, 5 and 8, then cleared on expiry (R:b8). | Read reports while the running service feeds software sensors with a non-zero unit (the pump's sensors). If none is fed, see b9 | 2 |
| a17 | Operating seconds `0x1C` across a start: +1, +1201, or the partial 1200 s | The simulator counts it at each start | +1 per start modulo 1200 (decoded from three reports, [behaviour.md](behaviour.md)) | Read `0x14`, `0x18`, `0x1C` just before a normal shutdown and just after the next boot (the host cuts the 12 V, B:192-197) | 3 |
| a18 | Current word rounding and the resolution behind power and torque | Fan words must match: power = floor(V × I) and torque fit 99 % (P:70) | `status-01` fan 1 torque 28 where the words give 27.97 (decoded, [behaviour.md](behaviour.md)) | Fit 24 h of reports: try current rounded to nearest and power/torque from unrounded current | 3 |
| a19 | Why output 7 reads 0 mA and 0 W with 800 to 929 rpm | The pump fan record | Seen in three reports (`in01`, `status-01`, `status-02`) | **answered**: the pump has its own supply (R:e1, R:e2) | 3 |
| a20 | Linux at plug-in, on the real device: SET_IDLE answer, report descriptor wLength, device qualifier answer, string order | [hosts.md](hosts.md) 3 rests on kernel source; run 2 of [usbredir.md](usbredir.md) used the old fake | **reported** from source; seen only against a probe | usbmon capture at a boot, or of `usbhid` unbind and bind on interface 1 (a host action that resends SET_IDLE and the report descriptor read) | 2 |
| a21 | Control request latency: GET_REPORT 1631 submit to complete; settings write to status | Coldplate times out at 5 s; hosts may race | **answered**: settings read and write about 55 ms, names write about 35 ms; a write shows in the first status report after it (measured, R:b1, R:b6, R:b13) | Timestamps in the a20 or a12 capture | 3 |
| a22 | Bulk IN `0x81` with no query: does anything arrive? Two queries before one read? A read shorter than 12 bytes? | The simulator's bulk IN queue | Nothing else assumed ([wire.md](wire.md) 9) | Claim interface 0 and hold a bulk IN read for 60 s (read only). `C8 64` changes nothing (seen, P:443-456), so two queries then reads of 64 and of 8 bytes are reads too | 2 |
| a23 | The query answer byte 9 and bytes 10..11 | Profile shown by the Windows software | Byte 9 = `0x65C` **assumed**; 10..11 zero (seen, P:455) | Query and settings read together over days; b14 for an unsaved profile | 3 |
| a24 | Whether the USB serial string always equals the status serial | `HID_UNIQ`, Windows instance ID, Coldplate identity | Same in the dump, which replaced both ([wire.md](wire.md) 1.4) | Compare `lsusb -v` iSerial with `coldplatectl status`; record only "equal" | 3 |
| a25 | Unknown settings bytes: `0x03`, `0x04..0x05`, channel `+0x10`, `0x302..0x303`, `0x305`, LED parameters 9..11, unknown flag bits | Only stored and echoed; must not change on their own | Constant ([wire.md](wire.md) 6.7); `0x305` 0 in 697 reads (P:203) | Diff every settings read in Coldplate's logs and new 24 h reads | 3 |
| a26 | bcdDevice against hardware 1000; firmware 1019/1020 differences | Only if the simulator offers other revisions | **open** | Other users' lsusb dumps and status reports in public issues (reported) | 3 |
| a27 | Which Linux programs read `tempN_offset`, `fan9_pulses`, `pwmN` (a GET_REPORT feature 3 each) | Unexpected feature reads at plug-in | **open** ([hosts.md](hosts.md) 3.4) | usbmon at boot, filter GET_REPORT | 3 |

## (b) Answerable only by writing to the real OCTO

All on output 8 (channel 7) and software sensor 16 unless stated. Save a
baseline first; restore and save after; read back.

| # | Question | Why it matters | Known now | Write | Watch | Prio |
|---|---|---|---|---|---|---|
| b1 | The exact rule for status `0x0F` after unsaved writes, names writes and saves | Coldplate's restart and "saved" checks read it (A:322-372); the Windows software is unknown | **answered**: an unsaved write shows the checksum in force before it; a names write leaves it; a save shows the RAM checksum in the first status report after it (measured, R:b1; 0.5 s there, set by the harness's timing; P:58 saw 0.02 to 1.04 s) | Three settings writes without a save (output 8 preset 1 %, 2 %, 3 %), a names write (slot 7), then the save | `0x0F` in every report; settings read-back | 1 |
| b2 | The kernel driver's save: SET_REPORT feature 2 (`21 09 02 03`) | Linux `pwmN` writes send it. A stall fails the sysfs write | **answered** for USB: acknowledged, and `0x0F` changed in the next status report (measured, R:b2). Persistence through power loss is open | Output 8 preset 1 % without a save, then feature 2 with the 11 save bytes | Ack or stall and `0x0F` within 1.04 s | 1 |
| b3 | A settings write with a bad CRC, a length of 1630 or 1632, or structure `0x0003` at `0x01` | The simulator must refuse, ignore or apply as the device does | **open** ([wire.md](wire.md) 3) | A copy of the baseline with output 8 preset 1 %, each fault alone. Structure `0x0003` may change how the device reads the layout: last, and only with the device owner present | Stall or ack; read-back; output 8 words | 2 |
| b4 | A names write with a bad CRC or wrong length | As b3 | **open** | Slot 7 changed, each fault alone | Read-back | 2 |
| b5 | A save with a bad CRC | Whether the device checks it | **open** | `02 00 00 00 02 00 00 00 00 00 00` after an unsaved output 8 write. Never other bytes 1..8: an unknown command byte could be a reset or an update | `0x0F` | 3 |
| b6 | Settings or names write followed at once by a read, or by another write | Stall or delay after a write or save | 10 to 150 ms worked. One of three reads at 0 ms failed with `EPIPE`. Both writes 56 ms apart succeeded. During the second close pair the last write failed and feature requests stalled until a USB replug (seen once, R:b6). The service was reading too. The cause is open | The harness keeps reads at 10, 50 and 100 ms. Exercise the immediate read and close pairs in the simulator | Stall, latency | 2 |
| b7 | Packets `0x04` and `0x0C` with a bad CRC or wrong length | The simulator's packet checks | **open** ([wire.md](wire.md) 9) | Sensor 16 = 12.34 with the CRC broken; channel 7 input offset 100 with the CRC broken; then each with 50 and 52 bytes | Status `0x45 + 30`, `0xE5 + 56` | 2 |
| b8 | What the device does with the unit byte; are `0x8000` and `0x7FFE` values | Status `0x65..0x74` (a16); P:402 | **answered** for sensor 16. Both extremes appeared unchanged. Units 3, 5 and 8 were echoed and gave identical curve outputs (R:b8). | Sensor 16 with units 3, 5, 8; then values `0x8000`, `0x7FFE` | `0x65 + 15`, `0x45 + 30`, its 15 s life | 2 |
| b9 | Override rounding and the clamp of the overridden controller | Controller and output words | **answered** for presets. 3333 × 1.234 gave 4112, and both clamps held (R:b9). | Output 8 preset 33.33 %; overrides scale 1234; output offset 70 %; input offset −50 % | `0xE5 + 56` words, output 8 power | 2 |
| b10 | Does an override act during a fallback? | Model says no (F:238-246) | **answered** for a missing input. The 40% fallback held through scale 2000 (R:b10). | Output 8 curve on sensor 16, fallback 40 %; let sensor 16 lapse; then channel 7 scale 2000 | Output 8 power | 3 |
| b11 | Override echo on channels 0..6 and 9 | Coldplate resends unless echoed ([hosts.md](hosts.md) 4.5) | Channel 7 and 8 seen; others **assumed** (P:418-421) | Channel 9 (strip 2, no LEDs) scale 500. Channels 0..5 only with neutral values plus input offset 0.01 K, never channel 6 (pump) | `0xE5 + 8n` echo | 2 |
| b12 | Strip status word with a scale and with the strips on | Status `0x125`, `0x12D` last word | 1000 and 10000 only (P:83); meaning **assumed** | Channel 8 scale 500; then `0x306` strips on with `0x304` = 50 % (no LEDs fitted, B:377) | `0x125`, `0x12D` | 3 |
| b13 | Running state on a switch from target to curve; of a follower switched to its own curve; curve points out of order or shared | Controller word after a mode change | **answered** for the tested transitions. A running curve placed the second of two shared or reversed points 0.01 °C after the first (R:b13). | Output 8: target mode on sensor 16 above target, then curve below its startup temperature. Then follow fan 3, then curve. Then points swapped | `0xE5 + 62` | 2 |
| b14 | Out-of-range settings: mode 11..255, source 21..`0xFFFE`, P/I/D above 32767, minimum above maximum, profile 0 and 5, signal output 4 | Store and echo, or refuse, or act | Inverted limits work with truncation toward zero. P behaved as signed with errors of either sign. Other gains, modes, sources, signal and profile bounds remain open (R:b14). | Output 8 only for mode, source, gains, limits. Profile 5 unsaved, then the query. Signal output only with nothing connected | Read-back; output 8 words; query byte 9 | 3 |
| b15 | D overflow with large errors | The target loop's wrap | Model wraps (F:60-63); **open** (B:442) | Output 8 target 0 °C, D 30000, sensor 16 at 300 °C | `0xE5 + 62` | 3 |
| b16 | Evaluation rate of curve, fallback, follow and boost | Changes near a report can span two reports | Different sensor, control and power stages in the same report (R:b16). All three caught up by the next report in 16 trials. | Measure the controller tick against USB report construction | Timing within one report | 3 |
| b17 | Alarm bits 10, 11 and the flow bit in `0x137`; the flow alarm delay | Status alarm words | **answered** for bits 10 and 11: raised 1.7 to 2.7 s after the switch, in both words (measured, R:b17). Open: the flow bit and delay (b17-flow not run) | Switch on sensor 3 and 4 alarms (not connected, raised about 2 s later); the flow alarm with limit 1.0 l/h (flow is 0) | `0x137`, `0x13B`, time to the bit | 2 |
| b18 | Negative temperature alarm limits read signed; `>` or `>=` | Alarm words | Signed (measured, R:b18). `>` **assumed** (F:312); the equal step was inconclusive | Sensor 1 limit −1.00 °C (raises after about 2 s if signed); then a limit equal to the reading | `0x137` bit 8 | 3 |
| b19 | Unknown LED effect codes stored and read back | Read-back must match | **reported** by aqdctl (P:262) | LED record 11 effect `0x06`, `0x19`, `0x20` | Read-back | 3 |
| b20 | Names: a 24-byte slot with no `00`; bytes above `0x7F` | Read-back of what the Windows software writes | **answered**: stored as sent (measured, R:b20) | Slot 7 with 24 letters; with `C3 A4` | Read-back | 3 |
| b21 | A USB reset or a SET_CONFIGURATION: what happens to overrides, software sensors, unsaved settings, uptime | usbredir sends `reset` at every guest port reset | A USB replug with the 12 V on kept unsaved settings and did not restart the device (seen, R:b6). Open: a bus reset alone, overrides, software sensors | Channel 7 override, sensor 16 value, an unsaved output 8 write; then `USBDEVFS_RESET` | Next reports; settings read | 2 |
| b22 | USB suspend: does the device sleep, stop reports, keep control | A host could suspend it | Linux keeps it on ("control on", `probe`); **open** | `power/control` to `auto` for 1 min with the hidraw node closed | Fans' speeds after; reports after resume | 3 |

## (c) Answerable only with the Windows software in a VM

See [the paired runs](../windows-guest.md#physical-and-virtual-octo).
Only the name of output 8 was editable on the physical device.

| # | Question | Why it matters | Known now | What to record | Prio |
|---|---|---|---|---|---|
| c1 | Windows enumeration against the real OCTO: order, wLengths, `0xEE`, MS OS 2.0 request and its 178-byte answer, string 0, device qualifier, SET_IDLE, report descriptor wLength | The simulator must answer each; gives a1 and a5 too | **answered** for the forwarded Windows 11 requests. Same control transfers after masking serial, with some string requests reordered. Guest resets stayed in the bridge (W). | A first plug-in into a fresh Windows VM (no `UsbFlags` entry for `0C70F0110100`), from reset to the first status report | 1 |
| c2 | Which driver takes interface 0: WinUSB through MS OS 2.0, or an INF of the Windows software | Whether the simulator's MS OS 2.0 set is enough | **answered**: WinUSB through MS OS 2.0, no INF (seen, W) | Device Manager or `pnputil /enum-devices /connected /drivers` for `MI_00`; its `DeviceInterfaceGUIDs` registry value | 1 |
| c3 | When and how often the Windows software reads settings and names; whether it uses `HidD_GetInputReport`; whether it sends the query at start; whether it keeps a bulk IN read pending | Load and timing the simulator must bear | Window startup read settings and names once each on both. Reconnection read names twice. No input GET_REPORT or completed bulk query in these runs. Pending requests remain open (W). | 10 min with the window open, 10 min closed, a start and a close of the window and of its service | 1 |
| c4 | When its background service writes the default profile | It overwrites the settings | Once of four earlier starts (P:473–477). No automatic write observed in these paired runs with the original profile (W). Trigger open. | Service starts with the device on profile 1, on profile 2, after a settings change elsewhere | 2 |
| c5 | What it does on a stall, a late answer, a bad CRC, a refused write | Fault parity | Every write stalling and 25 s of silence (seen, W; [hosts.md](hosts.md) 5.5). Open: the other faults | Against the simulator, not the real device: each fault of [existing-fake.md](existing-fake.md) once | 2 |
| c6 | Sound trigger formula and physical response | Last valid payload exposed in `ctl state` | Four bytes per controller (seen, W, wire.md 9.3) | Vary tone amplitude and duration, then compare with a physical LED strip | 3 |
| c7 | Names with non-ASCII characters | b20's bytes | **answered**: Latin-1, `ü` as `FC` (seen, W) | Rename fan 8 to `Lüfter 8` | 3 |
| c8 | Windows 10 and 11 specifics: selective suspend of the HID interface, repeat enumeration after reboot | Requests after the first plug-in | Both devices enumerated again on guest reconnection. Reboot with a virtual OCTO read BOS as 5 then 33 bytes. Physical reset, suspend and Windows 10 remain open (W). | A second boot of the same VM with the device attached | 3 |
| c9 | Its own pacing between settings write and read-back | Simulator timing under the Windows software | Save 3.73 to 3.99 s after the last write (seen, P:104); 3.85 s (W) | Timestamps in c3 | 3 |
| c10 | Physical response to screen packets `0x0B`, to the AMBIENTpx Background colour, and to packets that stop | The last packet per record exposed in `ctl state` | Packet layout and rate from the Windows software (seen, W, wire.md 9.5) | Solid screen colours with AMBIENTpx on one record, then another effect, then compare with a physical LED strip | 3 |

## (d) Answerable only with a power cut or bench hardware

A normal shutdown of the measured host cuts the OCTO's 12 V (measured,
B:192-197); it counts as a power cut here. Bench hardware means parts
fitted to output 8 or to a spare input, never to the pump's circuit.

| # | Question | Why it matters | Known now | Way | Prio |
|---|---|---|---|---|---|
| d1 | Overrides after a power loss | The simulator's power-on state | Neutral **assumed** (B:185-187, P:429-430) | Channel 7 scale 2000 with output 8 preset 10 %; shut down; read `0xE5 + 56` at boot | 2 |
| d2 | Whether an unsaved write stores the settings before it; what a power cut does to `0x0F` | The `0x0F` rule (b1) | **open** (P:58) | Output 8 writes without a save; shut down; settings and `0x0F` at boot | 2 |
| d3 | Names after a cut: whether earlier saved names are lost; whether a names save was taken | Flash model | Factory names came back (seen, P:333); earlier names lost **assumed** (P:334) | Names write and save; second names write without a save; shut down; read names | 2 |
| d4 | Curve running state and target controller state (I sum, D memory) at power-on | First reports after a start | Model: running, all 0 (F:84-92); Coldplate counts it stopped (B:440) | Output 8 curve on sensor 1 between the curve's 0 % point and startup temperature, then a shutdown; output 8 in target mode for I and D | 2 |
| d5 | Why the device twice came up with weeks-old settings | A fault mode the simulator may offer | Seen twice (B:200-207, P:110-115); cause **open** | Log settings and status at every boot for weeks; note how each shutdown went | 3 |
| d6 | The partial 1200 s at a cut | `0x1C` | +1 per start decoded (a17) | Reads before and after cuts of known length | 3 |
| d7 | Flow from pulses and correction; the flow source's unit for a controller; the flow alarm with a real flow and its delay | Flow parity once a meter is simulated | **open** (P:67, 172-178; B:435) | A pulse generator or a flow sensor on the flow input; output 8 on source 4 | 2 |
| d8 | The signal output in each mode; raised-now or raised-earlier; pulses per alarm | Behaviour the Windows software shows | **open** (B:432) | A multimeter or logic probe on the signal output; alarms of b17 | 3 |
| d9 | A spare temperature sensor: offsets applied to reports and controllers; read signed; below 0 °C | Sensor words | **open** (P:125); signed **assumed** (P:62) | A 10k sensor on input 2; offset ±1.00 °C; cold spray | 2 |
| d10 | Fan physics on output 8 | Speed, current and boost | **measured** on one spare. It started at 10%, stopped at 5% and drew up to 118 mA on boost. Both boosted starts showed four reports at full power (R:d10). Six fans and a D5 on outputs 1 to 7 (R:e1 to R:e5). | A measurement of the electrical waveform | 2 |
| d11 | A small speed or voltage swing on an empty header | Output 8 words | 0 rpm, 12.15 to 12.16 V in single reports (B:433-434) | Oscilloscope on output 8's tach and supply pins at 11 to 100 % | 3 |
| d12 | Factory settings and names | Power-on state of a fresh simulator | Six names seen (P:333); settings never read | A new OCTO out of the box. Never a factory reset | 3 |
| d13 | Strip brightness and effects | Only the status words matter (b12) | No LEDs (B:377-378) | An RGBpx strip; not needed for USB parity | 3 |

## Not to answer on the real OCTO

- The requests of a firmware update and a factory reset. The simulator
  stalls every request this spec does not list (**assumed**, [hosts.md](hosts.md)
  5.4).
- Settings bytes of unknown meaning changed on purpose (`0x03` may be a bus
  address, Q:96). The simulator stores and echoes them.
- Save reports with other bytes 1..8, and bulk packets with unknown
  selectors: either could start something unrecoverable.

## Disagreements between spec files

Each was settled by a source and fixed in place. The file's "Checked"
section says so.

| Files | Disagreement | Settled by |
|---|---|---|
| [golden.md](golden.md) against [wire.md](wire.md) 5.5, [behaviour.md](behaviour.md) | "`0x0F` changes only after a save" | P:58 (seen): an unsaved write changes it too. The test at `session.rs` 7218 shows Coldplate's own-write rule only |
| [behaviour.md](behaviour.md) against [hosts.md](hosts.md) | Coldplate saves names at once (A:267-269) | The code waits 3.8 s (`session.rs` 4045, 4628; `main.rs` 1067) |
| [hosts.md](hosts.md) against [usbredir.md](usbredir.md) | Linux sends no device qualifier request | Kernel `check_highspeed` and run 2 (seen, three requests) |
| [wire.md](wire.md) against [hosts.md](hosts.md), [behaviour.md](behaviour.md) | The kernel driver's feature 2 save "taken, assumed" | P:105: not tried; since measured: taken (R:b2) |
| [existing-fake.md](existing-fake.md) against [golden.md](golden.md) | Output rounding "from one report only" | 13 more floored values in `status-01`, `status-02` |
| [hosts.md](hosts.md) 3.4 against the kernel source | "Every control report waits 200 ms" | `aqc_send_ctrl_data`: the save follows the write at once |

Still open between sources (not spec files): see each file's
contradictions.

The fan flag bits are settled for the simulator: bit 0 hold minimum, bit 1
start boost (seen). Issue 112's OCTO captures and the driver repository's
own `quadro_contol.hexpat` agree (P:571). Only PR 62 differs.
