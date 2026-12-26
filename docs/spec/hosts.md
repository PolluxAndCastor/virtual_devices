# Hosts

This page lists every request each host sends the OCTO, in order, and what
the device must answer. It is for anyone who makes the simulator answer a
host, or traces why a host fails against it.

Three hosts are covered: the Linux kernel at plug-in, Coldplate, and the
Windows software in a Windows VM. Byte layouts are in [wire.md](wire.md);
device behaviour is in [behaviour.md](behaviour.md). This page says who
asks what, and when. It also says what breaks if the answer is wrong, late
or a stall.

Contents:

- [Conventions](#conventions)
- [1. What every host meets](#1-what-every-host-meets)
- [2. Transports: what reaches the simulator](#2-transports-what-reaches-the-simulator)
- [3. Linux kernel at plug-in](#3-linux-kernel-at-plug-in)
- [4. Coldplate](#4-coldplate)
- [5. Windows in a VM, and the Windows software](#5-windows-in-a-vm-and-the-windows-software)
- [6. Answers that must be exact](#6-answers-that-must-be-exact)
- [Open points](#open-points)
- [Contradictions](#contradictions)
- [Checked](#checked)

## Conventions

The evidence marks are defined in
[behaviour.md](behaviour.md#evidence-and-sources). For Linux, QEMU and
Windows, **reported** means their source or documentation. **decoded**
also covers code paths.

Some short forms name files in Coldplate's own test kit, which is not
published: `refvm`, `usbmon` and `fake`.

| Short form | Source |
|---|---|
| `P:n`, `A:n` | Coldplate `docs/devices/octo-protocol.md`, `docs/architecture.md`, line n |
| `octo.rs:n`, `hidraw.rs:n`, `usbfs.rs:n` | Coldplate `crates/coldplate-device/src/` |
| `server.rs:n`, `session.rs:n` | Coldplate `crates/coldplate-engine/src/` |
| `ctl:n` | Coldplate `crates/coldplatectl/src/main.rs` |
| `versions.rs:n`, `bulk.rs:n`, `settings.rs:n`, `names.rs:n` | Coldplate `crates/coldplate-proto/src/` (`octo/` for the last three) |
| `refvm:n`, `usbmon:n` | Coldplate `internal_use/tests/customer_uses/lib/refvm_session.py`, `usbmon.py` |
| `fake:n` | Coldplate `internal_use/tests/customer_uses/tools/fake_octo.py` |
| `lsusb`, `probe`, `desc`, `rdesc`, `in01`, `f03`, `f08` | `fixtures/octo-1021/` files, as in [wire.md](wire.md) |
| `K-aqc` | Linux `drivers/hwmon/aquacomputer_d5next.c` |
| `K-usbhid`, `K-hidraw` | Linux `drivers/hid/usbhid/hid-core.c`, `drivers/hid/hidraw.c` |
| `K-hub`, `K-msg`, `K-cfg` | Linux `drivers/usb/core/hub.c`, `message.c`, `config.c` |
| `K-vhci`, `K-stub` | Linux `drivers/usb/usbip/vhci_hcd.c`, `stub_rx.c` |
| `Q-redir` | QEMU `hw/usb/redirect.c` |
| `W7` | Microsoft USB team blog, "How does USB stack enumerate a device?" (Windows 7 era) |
| `W8` | Microsoft USB team blog, "USB 2.1, 2.0, 1.1 device enumeration changes in Windows 8" |
| `MSOS` | Microsoft Learn, "Microsoft OS Descriptors for USB Devices" and the MS OS 2.0 specification |
| `W` | [windows-guest.md](../windows-guest.md): Windows 11 with the physical and virtual devices, 12 Dec 2026 |
| `R:b1` and the like | bench runs on the real OCTO, 12 Dec 2026, by test; reports in `local/bench/` (not published) |
| `descriptors/` | `fixtures/octo-1021/descriptors/`: descriptors read from the real OCTO on 9 Dec 2026 |

Linux and QEMU sources were read from their `master` branches on
2026-12-09. Functions are named, not lines, as lines drift. The two
Microsoft posts were read through a mirror.

Setup packets are the 8 bytes on the wire: bmRequestType, bRequest, wValue
(low, high), wIndex (low, high), wLength (low, high).

## 1. What every host meets

| Item | Value | Evidence |
|---|---|---|
| Speed | full speed, 12 Mbit/s | seen (lsusb) |
| EP0 | 64-byte packets | seen (lsusb, desc) |
| Interface 0 | vendor class `ff/00/00`, bulk IN `0x81`, bulk OUT `0x02`, 64 bytes each; inside an IAD of class `ff` | seen (lsusb) |
| Interface 1 | HID `03/00/00`, interrupt IN `0x83`, 64 bytes, bInterval 5 (5 ms at full speed); no interrupt OUT | seen (lsusb) |
| Reports | input `0x01` 327 bytes; output `0x02` 11; feature `0x03` 1631; feature `0x08` 1013, all lengths with the ID | seen (rdesc, probe) |
| Status report rate | about once a second, interrupt IN only | seen (P:45; probe: "3 in 3 s") |
| Status report on the wire | five packets of 64 and one of 7 | decoded (327 = 5 × 64 + 7) |
| Device status | `0x0000`, bus powered, no remote wakeup | seen (lsusb) |
| Configuration bmAttributes | `0x01`: bit 7 missing, no remote wakeup | seen (lsusb). Linux and Windows both work with it (seen: Linux binds; the Windows software ran on the real device in the reference VM, P:104) |
| Device query answer for the dump | `64 27 10 00 01 03 E8 03 FD 01 00 00` | decoded from in01 (`0x03..0x0E`) and f03 (`0x65C` = 1) with P:443-456 |

## 2. Transports: what reaches the simulator

The simulator is never on a real bus. Some requests stop in the transport.

| Request | USB/IP (Linux `vhci-hcd` as client) | usbredir (QEMU as client) |
|---|---|---|
| Port reset | handled inside `vhci-hcd`, never sent (decoded, K-vhci `vhci_hub_control`) | sent as a `reset` packet (decoded, Q-redir `usbredir_handle_reset`) |
| SET_ADDRESS | answered inside `vhci-hcd`, never sent (decoded, K-vhci `vhci_urb_enqueue`) | answered inside QEMU, never sent (decoded, Q-redir `usbredir_handle_control`) |
| GET_DESCRIPTOR device at address 0 | sent as an ordinary EP0 request (decoded, K-vhci) | sent as a control packet |
| SET_CONFIGURATION, GET_CONFIGURATION, SET_INTERFACE, GET_INTERFACE | sent as ordinary EP0 requests; a real `usbip-host` server would handle them itself (K-stub `tweak_special_requests`), so the simulator must answer them | sent as their own packet types (`set_configuration`, `get_configuration`, `set_alt_setting`, `get_alt_setting`), not as control packets (Q-redir) |
| CLEAR_FEATURE(ENDPOINT_HALT) | ordinary EP0 request | control packet |
| Interrupt IN `0x83` | one URB of the host's length (Linux: 327); one RET_SUBMIT may carry the whole report | QEMU sends `start_interrupt_receiving` once; the device pushes `interrupt_packet`s. QEMU joins them until a packet shorter than 64 or the guest's buffer is full (Q-redir `usbredir_handle_interrupt_in_data`). So the report must go as 64, 64, 64, 64, 64, 7 |
| Bulk IN `0x81` | one URB per read | one `bulk_packet` request per read. Buffered bulk receiving is used only for devices on QEMU's quirk list (FTDI and the like), not for the OCTO (decoded, Q-redir `usbredir_check_bulk_receiving`) |
| A request the host gives up on | `CMD_UNLINK`; answer `RET_UNLINK` and never complete that URB | `cancel_data_packet`; answer that packet as cancelled |
| A stall | RET_SUBMIT status `-32` (`EPIPE`) | status `usb_redir_stall` |

A stall, a late answer and an unlink are what the "If stalled or late"
columns below mean.

## 3. Linux kernel at plug-in

All of section 3 is **reported** (kernel source) or decoded from it,
except where marked. No Linux enumeration was recorded with usbmon in the
sources; lsusb and sysfs show only its results (seen).

### 3.1 USB core enumeration

Defaults: the "new scheme", 64-byte first read (K-hub `use_new_scheme`,
`hub_port_init`). Control timeouts are 5 s (`USB_CTRL_GET_TIMEOUT`,
`USB_CTRL_SET_TIMEOUT`).

| # | Request | Setup | Answer | Exact? | If stalled or late |
|---|---|---|---|---|---|
| 1 | port reset | none | none | | USB/IP: not seen. usbredir: a `reset` packet |
| 2 | GET_DESCRIPTOR device, address 0 | `80 06 00 01 00 00 40 00` | the 18-byte device descriptor (desc `0x00..0x11`) | bDescriptorType 1 and bMaxPacketSize0 64 must be right; the rest is read again in #5 | retried up to 3 times per attempt, the whole port init up to 4 times (`GET_MAXPACKET0_TRIES`, `PORT_INIT_TRIES`); then "device descriptor read/64, error". A reply over 5 s is a timeout |
| 3 | port reset (new scheme does it after #2) | none | none | | as #1 |
| 4 | SET_ADDRESS | `00 05 nn 00 00 00 00 00` | none | | never reaches the simulator |
| 5 | GET_DESCRIPTOR device | `80 06 00 01 00 00 12 00` | 18 bytes | **yes**: VID, PID, bcdDevice, string indexes and class choose every later step | "device descriptor read/all, error"; enumeration fails |
| 6 | GET_DESCRIPTOR BOS head (bcdUSB `0x0210` ≥ `0x0201`) | `80 06 00 0F 00 00 05 00` | 5 bytes | yes | ignored; no LPM (`usb_get_bos_descriptor`) |
| 7 | GET_DESCRIPTOR BOS | `80 06 00 0F 00 00 21 00` | 33 bytes ([wire.md](wire.md) 1.5) | yes. It has no USB 2.0 extension, so Linux turns on no LPM | ignored |
| 7a | GET_DESCRIPTOR device qualifier (bcdUSB ≥ `0x0200`, full speed, any high-speed hub in the system) | `80 06 00 06 00 00 0A 00` | a stall (**assumed**, lsusb showed none) | no | `usb_get_descriptor` asks 3 times on a stall. 10 valid bytes would log "not running at top speed" and nothing else (K-hub `check_highspeed`, `hub_port_connect`). **seen** 3 times in [usbredir.md](usbredir.md) run 2 |
| 8 | GET_DESCRIPTOR configuration head | `80 06 00 02 00 00 09 00` | 9 bytes | yes | "can't read configurations"; no driver binds |
| 9 | GET_DESCRIPTOR configuration | `80 06 00 02 00 00 41 00` | 65 bytes (desc `0x12..0x52`) | **yes**: endpoints, HID descriptor length 60, IAD | as #8 |
| 10 | GET_DESCRIPTOR string 0 | `80 06 00 03 00 00 FF 00` | `04 03 09 04` (assumed, [wire.md](wire.md) 1.4) | the first ID is used for all strings | Linux falls back to `0x0409` |
| 11 | string 2, product | `80 06 02 03 09 04 FF 00` | "OCTO" | text shows in sysfs `product` | a short reply is asked again with wLength 2, then bLength (K-msg `usb_string_sub`); a failure leaves the string empty |
| 12 | string 1, manufacturer | `80 06 01 03 09 04 FF 00` | "Aqua Computer GmbH & Co. KG" | it forms `HID_NAME` (seen, uevent) | as #11 |
| 13 | string 3, serial | `80 06 03 03 09 04 FF 00` | "10000-00001" | **yes**: it becomes `HID_UNIQ`, which Coldplate uses to tell devices apart (`hidraw.rs:52-57`) | as #11 |
| 14 | SET_CONFIGURATION 1 | `00 09 01 00 00 00 00 00` | zero-length status | | no interface driver binds |
| 14a | strings 4, 2, 5 (iConfiguration, iInterface 0 and 1), then 3 again | `80 06 0n 03 09 04 FF 00` | as #11 | string 3 is read again by `usbhid_probe` and becomes `HID_UNIQ` | as #11 |

Order:

- #2 to #7 in `hub_port_init`;
- #7a in `hub_port_connect`;
- #8 to #13 in `usb_enumerate_device`;
- #14 from the generic driver's `usb_choose_configuration`;
- #14a from `usb_set_configuration` (`usb_cache_string`) and
  `usbhid_probe`.

The order #2 to #14a, SET_IDLE and the report descriptor were **seen** in
[usbredir.md](usbredir.md) run 2. The kernel sends no GET_STATUS or `0xEE`
string request during this (decoded).

### 3.2 Interface 0

No kernel driver takes a vendor class interface. Nothing is sent to it
(decoded). User space claims it through usbfs; a claim sends nothing on
the wire (decoded, `usbfs.rs:392-405`).

### 3.3 usbhid on interface 1

`usbhid_probe` → `usbhid_parse`, then the HID bus binds a driver.

| # | Request | Setup | Answer | Exact? | If stalled or late |
|---|---|---|---|---|---|
| 15 | SET_IDLE, duration 0, all reports | `21 0A 00 00 01 00 00 00` | zero-length status, or a stall | no | the result is not checked (`usbhid_parse`). Stall or ack both work. What the OCTO does is **open** |
| 16 | GET_DESCRIPTOR report | `81 06 00 22 01 00 3C 00` | the 60 bytes of rdesc | **yes**: every report length comes from it | asked up to 4 times while the reply is short (`hid_get_class_descriptor`); then the interface gets no HID device |

usbhid does not read reports at start: `usbhid_init_reports` exists but
nothing in usbhid calls it (decoded, K-usbhid).

The interrupt URB is 327 bytes long: the largest input report with its ID
(`usb_hid_start`, `hid_find_max_report`). With no interrupt OUT, usbhid
allocates no OUT URB.

### 3.4 aquacomputer_d5next

It matches `0c70:f011` (K-aqc `aqc_table`). Probe (`aqc_probe`):

1. `hid_parse`, then `hid_hw_start(HID_CONNECT_HIDRAW)`: creates the
   hidraw node. No USB traffic.
2. `hid_hw_open`: submits the interrupt IN URB on `0x83`. From now on the
   host polls `0x83` every 5 ms for as long as the driver is bound. The
   device NAKs until it has a report.
3. Registers hwmon `octo`. No GET_REPORT, no write (decoded: probe calls
   neither `aqc_get_ctrl_data` nor `aqc_send_ctrl_data`).

Steady state:

| Trigger | Requests | Answer the OCTO must give | Exact? |
|---|---|---|---|
| none | interrupt IN `0x83`, resubmitted after each completion | status `0x01`, 327 bytes, about once a second | the driver reads only reports with ID 1 and at least 226 bytes (`OCTO_MIN_STATUS_REPORT_SIZE`); serial `0x03`, firmware `0x0D`, sensors and fans at their offsets |
| read of `tempN_input`, `fanN_input`, `powerN_input`, `inN_input`, `currN_input` | none | served from the last report | if the last report is older than 2 s, the read fails with `ENODATA` (`STATUS_UPDATE_INTERVAL`). So the status rate must stay below one per 2 s gap |
| read of `temp1..4_offset`, `fan9_pulses`, `pwm1..8` | GET_REPORT feature 3, `A1 01 03 03 01 00 5F 06` | 1631 bytes from ID `03` | the driver checks only that the call succeeded, not length or checksum (`aqc_get_ctrl_data`); the value at its offset must be right |
| write to those files | GET_REPORT feature 3; SET_REPORT feature 3 `21 09 03 03 01 00 5F 06` with a fresh CRC; then SET_REPORT **feature** 2 `21 09 02 03 01 00 0B 00`, data `02 00 00 00 02 00 00 00 00 34 C6` (`aqc_send_ctrl_data`) | store the settings; whatever the device does with feature 2 is **open** (P:105, "not tried by Coldplate") | a stall on feature 2 makes the sysfs write fail after the settings were already written |

A feature read or the settings write waits until 200 ms after the
previous control report (`CTRL_REPORT_DELAY`, `aqc_delay_ctrl_report`).
The feature 2 save follows the settings write at once, with no wait
(`aqc_send_ctrl_data` delays once, before the settings write). Which
program reads those files at plug-in is **open**. A program reading
`tempN_offset`, `fan9_pulses` or `pwmN` would cause a GET_REPORT feature 3
at its own poll rate. lm-sensors and desktop applets are candidates. Coldplate's `probe` reads only the input files
(`ctl:2309-2360`, probe), so it causes none.

If `aquacomputer_d5next` is not loaded, `hid-generic` binds instead. It
does not open the device; the interrupt IN is polled only while a hidraw
node is open (decoded: `hidraw_open` calls `hid_hw_open`).

### 3.5 Errors on Linux

| What the simulator does | What Linux does | Source |
|---|---|---|
| stalls interrupt IN `0x83` | CLEAR_FEATURE(ENDPOINT_HALT) `02 01 00 00 83 00 00 00`, then resubmits; if that fails, a port reset | K-usbhid `hid_irq_in`, `hid_reset` |
| fails `0x83` with a protocol error or timeout | retries after 13, 26, 52, 104 ms…; still failing after 1 s, a port reset (`usb_queue_reset_device`) | K-usbhid `hid_io_error` |
| answers a control request after 5 s | the call ends with `ETIMEDOUT`; USB/IP sends CMD_UNLINK | K-msg |
| stalls a GET_REPORT or SET_REPORT | the hidraw ioctl returns `EPIPE` | K-usbhid `usbhid_get_raw_report` |
| never sends a status report | hwmon reads return `ENODATA` after 2 s; nothing else happens | K-aqc `aqc_read` |
| a port reset of a bound device | on usbredir only: `reset` packet, then #2, #5, the configuration and BOS again (`usb_reset_and_verify_device`), SET_CONFIGURATION, and usbhid's `hid_post_reset`: GET_DESCRIPTOR report (compared byte for byte) and SET_IDLE | K-hub, K-usbhid |

Any other user-space program may send standard requests at any time. For
example, `lsusb -v` read the strings, the BOS and GET_STATUS (seen: lsusb
shows them). It showed no device qualifier; that the device stalls it is **assumed**.
The kernel also asked the real OCTO for it at each plug-in (#7a). A "not
running at top speed" line in the kernel log would mean it answered.

## 4. Coldplate

Coldplate never writes descriptors and never resets the device. All it
sends goes through hidraw (interface 1) and usbfs (interface 0, bulk).
Everything in this section is **decoded** from Coldplate's code unless
marked. Its traffic was recorded with usbmon for comparison with the
Windows software (refvm:5-7, R01). That recording is not documented
request by request.

### 4.1 How Coldplate's calls reach the wire

| Call | Wire | Timeout | Source |
|---|---|---|---|
| `read_input_report` | none: reads what the interrupt URB already got; `poll` with the timeout, buffer 4096 | caller's | `hidraw.rs:203-230` |
| `get_feature_report(3, 1631)` | GET_REPORT `A1 01 03 03 01 00 5F 06` | 5 s in the kernel | `hidraw.rs:232-258`, `octo.rs:165-168` |
| `get_feature_report(8, 1013)` | GET_REPORT `A1 01 08 03 01 00 F5 03` | 5 s | `octo.rs:177-180` |
| `set_feature_report` | SET_REPORT `21 09 03 03 01 00 5F 06` or `21 09 08 03 01 00 F5 03` | 5 s | `hidraw.rs:260-295` |
| `write_output_report(save)` | SET_REPORT **output** `21 09 02 02 01 00 0B 00`, data `02 00 00 00 02 00 00 00 00 34 C6`: hidraw tries the interrupt OUT, finds none, and falls back | 5 s | `octo.rs:190-192`, K-hidraw `hidraw_send_report`, K-usbhid `usbhid_output_report` |
| `OctoBulk::open` | none (opens `/dev/bus/usb/BBB/DDD`, claims interface 0) | | `octo.rs:205-210`, `usbfs.rs:362-405` |
| `query` | bulk OUT `0x02` `C8 64`; then bulk IN `0x81`, buffer 64 | 500 ms each | `octo.rs:228-241` |
| `send_software_sensors` | bulk OUT `0x02`, 51 bytes, selector `0x04` | 500 ms | `octo.rs:212-221` |
| `send_overrides` | bulk OUT `0x02`, 63 bytes, selector `0x0C` | 500 ms | `octo.rs:223-226` |
| interface release (drop) | none on the wire | | `usbfs.rs:457-461` |

Pacing on one hidraw handle (`hidraw.rs:314-362`, A:273-282):

- Control reports (feature reads, feature writes, saves) go out one at a
  time, at least 200 ms apart. Status reads and bulk packets are not held.
- A write is read back 200 ms after it (`octo.rs:170-187`).
- A feature read refused with `EPIPE`, `EIO` or `EAGAIN` is sent once more
  after 200 ms. A feature write refused with `EPIPE` or `EAGAIN` likewise.
  A save and anything that timed out are not sent again.

### 4.2 The service: opening the device

| Step | When | Sends | Must get | Source |
|---|---|---|---|---|
| 1 find | every 3 s while no device is open | nothing (sysfs: a hidraw whose `HID_ID` is `0003:00000C70:0000F011`) | | `server.rs:796-830`, `hidraw.rs:15-32` |
| 2 listen | each loop, 20 ms polls | nothing; reads status reports from the hidraw node opened read-only | a report with ID 1, ≥ 327 bytes, firmware ≥ 1000 and not 1. One good report is enough; 3 bad ones in a row, or 2.5 s with none, make it wait and say why | `server.rs:832-904`, `versions.rs:91-142`, A:29-31 |
| 3 open | right after the first good report | opens the hidraw node read-write and takes an `flock`; claims interface 0 | | `server.rs:396-419`, `octo.rs:138-142` |
| 4 query | at once | `C8 64` on `0x02`, then reads `0x81` | exactly 12 bytes, byte 0 `0x64`, firmware at 7..8 ≥ 1000 (`bulk.rs:124-135`, `session.rs:2903-2905`). Serial, hardware and firmware from it name the device | `server.rs:402`, `octo.rs:228-241` |
| 5 read settings | ≥ 200 ms after any earlier control report | GET_REPORT feature 3 | exactly 1631 bytes, ID `03`, a valid CRC-16/USB, structure `0x0002` at `0x01` (`settings.rs:84-109`) | `session.rs:2906` |
| 6 read names | 200 ms later | GET_REPORT feature 8 | exactly 1013 bytes, ID `08`, a valid CRC (`names.rs:175-194`) | `session.rs:2908` |
| 7 put an alarm back | only if Coldplate switched one off before a loss or restart, and the settings checksum still matches | SET_REPORT feature 3, 200 ms, GET_REPORT feature 3 | the read-back equals the write byte for byte | `session.rs:2910-2933`, A:290-300 |

Steps 3 to 7 run in one call; a failure in any ends the open. The device
is then tried again from step 1 after 3 s (`server.rs:916-1018`).

### 4.3 The service: steady state

The service loop reads a status report with a 20 ms poll. Each status
report it accepts starts a *sample* (`server.rs:1065-1099`,
`server.rs:1190-1200`). So Coldplate's packets follow the device's report
rate, not a timer of its own.

| Trigger | Sends | Source |
|---|---|---|
| each status report | if any software sensor has a source: one `0x04` packet (51 bytes). The values are those of this sample | `session.rs:4801-4810`; A:22-25 |
| each status report | if the override wanted differs from the one the report shows at `0xE5 + 8n` (and firmware ≥ 1017): one `0x0C` packet (63 bytes). So the device's report must echo what it was sent, or Coldplate sends the packet every second | `session.rs:4811-4851`, `versions.rs:5` |
| a status report showing a restart (start count at `0x18`, uptime at `0x14`) or settings checksum at `0x0F` it did not write, two reports in a row | GET_REPORT 3 and 8 in the same second; for a restart, the node is opened again (back to step 3 of 4.2); software sensors and overrides are resent | `session.rs:3249-3310`, A:322-372 |
| every 5 s | GET_REPORT feature 3, then feature 8, unless a save is owed or reports are being refused | `server.rs:1443-1450`, `session.rs:3016-3060` |
| a change from the window or `coldplatectl` | SET_REPORT feature 3 or 8; 200 ms; GET_REPORT of the same report; compared byte for byte | `session.rs:4553-4569`, `octo.rs:170-187` |
| 3.8 s after the last settings or names write | the save, SET_REPORT output 2 | `octo.rs:21`, `session.rs:5218-5235`; save scheduling at `session.rs:1942`, `3607`, `4045`, `4628` |
| a profile switch from the Profiles page | `C8 64` and its 12-byte answer; GET_REPORT feature 8; SET_REPORT feature 3 with the stored profile; read-back; save 3.8 s later | `session.rs:4030`, `4138-4155`; A:392-403 |
| a profile loaded by a global profile, hotkey or rule | `C8 64` and its answer; SET_REPORT feature 3; read-back; save 3.8 s later | `session.rs:1939-1943` |
| logind says the host is about to sleep | an owed save at once | `session.rs:5238-5250`, A:351-357 |
| the service stops | an alarm put back if owed; an owed save at once | `session.rs:844-858`, `5262-5273` |

Coldplate answers to these Windows habits the same way: query before a
switch, save 3.8 s after the last write (P:104, P:465-467).

### 4.4 coldplatectl

`coldplatectl` reads the device itself. For writes it goes through a
running service when one answers (A:302-308); the table is the case with no
service. `STATUS_TIMEOUT` is 3 s (`ctl:44`).

| Command | Opens | Sends, in order | Source |
|---|---|---|---|
| `status` | hidraw read-only | nothing; waits up to 3 s for a status report | `ctl:778-852` |
| `get` | hidraw read-only | GET_REPORT 3; GET_REPORT 8 | `ctl:872-898` |
| `set` | hidraw read-write | GET_REPORT 3; for alarm checks a status read; SET_REPORT 3; 200 ms; GET_REPORT 3; 3.8 s; save. `--no-save` leaves the save out | `ctl:943-981`, `914-934` |
| `name` | hidraw read-write | GET_REPORT 8; SET_REPORT 8; 200 ms; GET_REPORT 8; 3.8 s; save | `ctl:1033-1067` |
| `restore FILE` | read-only without `--apply` | GET_REPORT 3; perhaps a status read | `ctl:1448-1522` |
| `restore --apply` | read-write | as `set` | `ctl:1448-1522` |
| `info` | hidraw read-only, then interface 0 | `C8 64`; bulk IN read; release | `ctl:1537-1548` |
| `feed` | hidraw read-only, then interface 0 | each second: one `0x04` packet, then a status read (up to 3 s) | `ctl:2732-2776` |
| `override` | hidraw read-only, then interface 0 | a status read (firmware ≥ 1017); GET_REPORT 3 when pumps are checked; each second a `0x0C` packet and a status read; at the end a neutral `0x0C` packet unless `--keep`; release | `ctl:2778-2890` |
| `dump` | hidraw read-only | a status read; GET_REPORT 3; GET_REPORT 8, retried at the length the report descriptor gives if the first fails or does not parse | `ctl:2892-2975` |
| `probe` | hidraw read-only | nothing but status reads for 3 s | `ctl:2154-2237` |

Coldplate releases interface 0 straight after a bulk packet in `info`,
`override` and `feed`. The open-aqua project reports that this makes later hidraw
feature requests fail with `EPROTO` on its device (**reported**,
P:432-441). Coldplate never saw it (P:438-441).

### 4.5 Answers Coldplate checks

| Answer | Check | On failure | Source |
|---|---|---|---|
| status report | ID 1; ≥ 327 bytes; firmware at `0x0D` ≥ 1000 and ≠ 1; serial and firmware the same as the first report since opening | 3 bad ones in a row: waits and says why. Another serial or firmware: report left out; twice lost that way, all are taken until a restart | `versions.rs:91-142`, `server.rs:1101-1135`, P:47-51 |
| status rate | a report at least every 5 s while open (3 s for `coldplatectl`) | "Lost the OCTO: it stopped sending status reports"; reconnect after 3 s | `server.rs:40`, `1065-1099` |
| status `0x0F` after a save | shows the saved settings' checksum within 5 s | a warning in the event log, once per save | A:371; the device does so 0.02 to 1.04 s after a save (seen, P:58) |
| software sensor slots `0x45 + 2n` | show the value sent the second before | 20 reports in a row without: a warning and a notification | A:372 |
| override words at `0xE5 + 8n` | echo the last `0x0C` packet | the packet is sent again every sample | `session.rs:4826-4851` |
| query answer | 12 bytes, byte 0 `0x64` | "unexpected answer to the device query"; the open fails | `octo.rs:235-240`, `bulk.rs:124-135` |
| query firmware | ≥ 1000 | not opened; tried again after 1 min, doubling to 15 min | A:32, `server.rs:994-1010` |
| settings read | 1631 bytes, ID 3, CRC, structure 2 | open fails; at a 5 s refresh, the third failure in a row loses the device | `settings.rs:84-109`, `session.rs:3016-3035` |
| names read | 1013 bytes, ID 8, CRC | as above | `names.rs:175-194` |
| read-back after a write | equal to the write, every byte | "the device did not take the settings as sent: n bytes read back differently" | `octo.rs:244-254` |

### 4.6 Stalls and late answers under Coldplate

| What the simulator does | What Coldplate does |
|---|---|
| stalls a GET_REPORT | one retry after 200 ms; then the operation fails as in 4.5 |
| stalls a SET_REPORT feature | one retry after 200 ms, then the read-back |
| stalls the save | an error; in the service loop, the device is lost (`session.rs:5227`, `server.rs:1440-1442`) |
| answers a control request after 5 s | the kernel times out (`ETIMEDOUT`); no retry |
| stalls a bulk OUT packet, or takes over 500 ms | at open: "its bulk USB interface … does not answer" (`server.rs:1462-1477`); in a sample: the device is lost |
| no 12-byte answer within 500 ms of the query | as above |
| silence on `0x83` for 2.5 s before opening | "sends no status reports"; logged after 7.5 s (A:31) |
| silence on `0x83` for 5 s while open | the device is lost (4.5) |

### 4.7 What the old fake had to answer

`fake_octo.py` was built so that Linux and Coldplate accept a USB/IP device
(fake:1-30). What it answers is what that pairing needs (decoded from
fake:704-783, fake:827-835). Details are in
[existing-fake.md](existing-fake.md).

| Request | The fake's answer |
|---|---|
| GET_DESCRIPTOR device, configuration (index 0), string, BOS | from the dump; strings 1 to 5; string 0 `04 03 09 04`; a missing string is a stall |
| GET_DESCRIPTOR HID or report, to interface 1 | the HID descriptor from the configuration, or rdesc |
| GET_STATUS | `00 00` |
| GET_CONFIGURATION | `01` |
| GET_INTERFACE (`0x81 0x0A`) | `00` |
| SET_CONFIGURATION, SET_INTERFACE, CLEAR_FEATURE, SET_FEATURE, SET_ADDRESS | success |
| SET_IDLE, SET_PROTOCOL | success |
| GET_REPORT feature 3, feature 8, input 1 | the report; anything else is a stall |
| SET_REPORT feature 3, feature 8, output 2 | applied when valid; anything else, feature 2 included, is a stall |
| any vendor request | a stall: the MS OS 2.0 request that its own BOS announces fails |
| bulk OUT | the selectors `0x04`, `0x0C`, `0x0A`; `C8 64` queues the 12-byte answer for bulk IN |
| interrupt IN | one status report per second |

## 5. Windows in a VM, and the Windows software

### 5.1 What was recorded

The reference VM got the real OCTO through QEMU USB passthrough with a
usbmon-format pcap (`refvm:1-7`, usbmon:1-6). The run named each transfer
and checked writes against the known ones:

- The only reports written: SET_REPORT feature 3, feature 8 and output 2
  (usbmon:48-71). Bulk OUT `0x02` selectors: `0x04`, `0x0A`, `0x0C`, `0xC8`
  (usbmon:18).
- Standard requests, and the class requests `0x0A` (SET_IDLE) and `0x0B`
  (SET_PROTOCOL), pass the check without a note (usbmon:58-63). So whether
  Windows sent them is not stated.
- Reads tracked: GET_REPORT feature 3 and 8 (refvm:286-290). Interrupt IN
  status reports (refvm:274-277).

The earlier captures are not published. Run W recorded Windows 11 against both
devices. See [the paired runs](../windows-guest.md#physical-and-virtual-octo)
for the comparison and the requests handled by the bridge.

### 5.2 Windows enumeration

The VM's controller is QEMU's, so SET_ADDRESS never reaches the simulator,
and port resets arrive as usbredir `reset` packets (section 2).

| # | Request | Setup | Answer | Exact? | If stalled or late | Evidence |
|---|---|---|---|---|---|---|
| 1 | port reset | | | | | reported (W7) |
| 2 | GET_DESCRIPTOR device, address 0 | `80 06 00 01 00 00 40 00` | 18 bytes; only bMaxPacketSize0 is used | the first 8 bytes | errors ignored if ≥ 8 bytes came; else back to #1, 3 times, then "Unknown Device" | reported (W7) |
| 3 | second port reset | | | | | reported (W7); W8 drops it only for high speed, so a full-speed device still gets it |
| 4 | SET_ADDRESS | | | | never reaches the simulator | reported (W7), decoded (Q-redir) |
| 5 | GET_DESCRIPTOR device | `80 06 00 01 00 00 12 00` | 18 bytes | **yes**; bLength and type checked | back to #1, 3 times | reported (W7); wLength 18 seen (W) |
| 6 | GET_DESCRIPTOR configuration | `80 06 00 02 00 00 FF 00` | all 65 bytes | **yes** | short: asked once more; error: back to #1, 3 times | reported (W7: 255 bytes); seen (W) |
| 7 | GET_DESCRIPTOR string `0xEE` (MS OS 1.0), langid 0 | `80 06 EE 03 00 00 12 00` | `MSFT100`, vendor code 7 (seen, `descriptors/`) | | Windows notes the result in `HKLM\SYSTEM\CurrentControlSet\Control\UsbFlags\0C70F0110100` (`osvc`) and does not ask again for this VID, PID and bcdDevice | reported (W7, MSOS). Windows 11 did not ask, with MS OS 2.0 in the BOS (seen, W) |
| 8 | GET_DESCRIPTOR string 0 | `80 06 00 03 00 00 FF 00` | the language list | | | reported (W7); wLength **assumed** |
| 9 | GET_DESCRIPTOR BOS head, then whole (bcdUSB > `0x0200`) | `80 06 00 0F 00 00 05 00`, then `… 21 00` | 5, then 33 bytes | **yes**; checked: type `0x0F`, capabilities ≥ 1, lengths | head fails: skipped. Head works but the whole fails: enumeration fails. A capability that fails its check: the BOS is ignored | reported (W8: "immediately after the Language ID query") |
| 10 | MS OS 2.0 descriptor set (Windows 8.1 and later, from the BOS) | `C0 07 00 00 07 00 B2 00` | the 178-byte set (seen, `descriptors/msos20.bin`; [wire.md](wire.md) 1.5) | **yes**: it names the driver of interface 0 | **assumed**: interface 0 then gets no driver, and the Windows software cannot reach its bulk endpoints | decoded from the BOS and MSOS; seen (W) |
| 11 | GET_DESCRIPTOR string 3 (serial), langid `0x0409` | `80 06 03 03 09 04 FF 00` | "10000-00001" | printable ASCII, no comma, ≤ 255 bytes, bLength even and > 2 | an invalid serial is dropped and enumeration goes on; the device then gets a port-based instance ID | reported (W7); wLength **assumed** |
| 12 | GET_DESCRIPTOR string 2 (product), langid `0x0409` | `80 06 02 03 09 04 FF 00` | "OCTO" | shown as the bus-reported description | | reported (W7) |
| 13 | GET_DESCRIPTOR device qualifier | `80 06 00 06 00 00 0A 00` | a stall (a full-speed-only device) | | success would mean "could run faster"; after the stall Windows went on (seen, W) | reported (W7: only on a USB 1.1 hub at full speed with bcdUSB ≥ `0x0200`); the stall seen (`descriptors/`) |

Windows checks the order of none of these against the device. W8 warns
devices not to rely on the order. The simulator must answer each request
whenever it comes.

Windows 11 sent, in this order (seen, W):

1. device descriptor with wLength 64, then 18;
2. configuration 255;
3. BOS 255 (at a boot 5, then 33);
4. the MS OS 2.0 set;
5. strings 3, 0 and 2;
6. the device qualifier;
7. SET_CONFIGURATION 1;
8. strings 2 and 5, 4 bytes first, then whole;
9. GET_STATUS;
10. SET_IDLE 0;
11. the report descriptor with wLength 124.

A reboot of the guest sent the same.

### 5.3 Drivers (expected; seen against the simulator)

| Step | Who | Requests | Evidence |
|---|---|---|---|
| composite parent | class `EF/02/01` with an IAD loads `usbccgp` | SET_CONFIGURATION 1 (a `set_configuration` packet over usbredir), then strings 2 and 5 | seen (W) |
| interface 0 (`USB\VID_0C70&PID_F011&MI_00`) | WinUSB (`winusb.inf`) through the compatible ID `USB\MS_COMP_WINUSB`, with `DeviceInterfaceGUIDs` `{99c4bbb0-e925-4397-afee-981cd0702166}` from the MS OS 2.0 set. No INF of the Windows software is needed | nothing until a program opens it | seen (W) |
| interface 1 (`MI_01`) | `hidusb` under `hidclass`; a "HID-compliant vendor-defined device" | GET_DESCRIPTOR report `81 06 00 22 01 00 7C 00` (the device answers 60 bytes); SET_IDLE 0 `21 0A 00 00 01 00 00 00`, a stall tolerated; then interrupt IN reads on `0x83` without end, a buffer of 327 bytes | seen (W); the stall tolerated **assumed** |

HID transfers from a Windows program (**reported**, Microsoft HID
documentation, as remembered here; the wire forms are **seen**, P:94-104):

| Program call | Wire |
|---|---|
| `ReadFile` on the HID handle | nothing new: `hidclass` hands over reports from its own interrupt reads |
| `HidD_GetFeature` | GET_REPORT feature, `A1 01 0n 03 01 00 …`. Seen with wLength 1631 for the names report `0x08` (W): Windows sizes feature reads by the longest feature report (decoded) |
| `HidD_SetFeature` | SET_REPORT feature, `21 09 0n 03 01 00 …`. Seen with the report's own length: 1631 for `0x03`, 1013 for `0x08` (the run kept only writes of those lengths, refvm:331-340, and found names writes, P:314-315) |
| `WriteFile` | interrupt OUT if the interface has one; the OCTO has none, so SET_REPORT output on EP0 |
| `HidD_SetOutputReport` | SET_REPORT output on EP0, always |
| `HidD_GetInputReport` | GET_REPORT input on EP0. Whether the Windows software calls it is **open** |

The save was seen as SET_REPORT output 2 (P:104). Which of the two calls
made it cannot be told from the wire.

### 5.4 The Windows software's traffic (seen)

| When | Sends | Evidence |
|---|---|---|
| its start | a `0x0C` overrides packet | seen (P:423-424); not in W (see "Contradictions") |
| install, service start, reboot | nothing written | seen once (W) |
| its service, running alone | interrupt IN only: no bulk packet, no query in 18 minutes | seen (W, no software sensor or override set up) |
| its window opens | GET_REPORT feature 3 and 8, once each | seen (W) |
| its start, once of four times: its background service with the device present | SET_REPORT feature 3 with the stored default profile, then the save, without reading the device first. When it does this is **open** | seen on 2026-12-03 (P:473-477) |
| any time it runs | GET_REPORT feature 3 and 8 | seen (refvm:286-290). When, beyond the window's opening, is **open** |
| always, as Windows polls | interrupt IN `0x83`: status reports | seen (refvm:274-277, P:45) |
| while a software sensor has a source | a `0x04` packet, 51 bytes, every 1.00 to 1.02 s (0.91 to 1.36 s at the extremes) | seen (P:341-345) |
| a software sensor gets a source | the `0x04` packets start; a names write renames the sensor after its source | seen (P:388, P:531) |
| a software sensor loses its source | `0x7FFF` in its slot at once; with no source left, no more packets | seen (P:388) |
| an override changes | a `0x0C` packet | seen (P:423-424) |
| an LED controller gets a sound effect with a source | `0x0A` packets, 51 bytes, about 31 a second during playback, slower during silence in the tone run | seen (P:291-296, W) |
| an LED controller gets AMBIENTpx | `0x0B` packets, 364 bytes, one per such controller about every 31 ms, also while the window is closed. They stop 0.2 s after the effect changes, without a closing packet | seen (W, wire.md 9.5) |
| a settings change | SET_REPORT feature 3, the whole report. The save follows 3.73 to 3.99 s after the last write (582 times). The write also carries the followers' chart speed copied from their leader, and may lower curve points by 0.01 % | seen (P:104; W) |
| a names change | SET_REPORT feature 8, Latin-1, one byte a character. No save of its own: the save comes at the next settings change or at close | seen (P:328-329; W) |
| a profile switch | `C8 64`, reads the 12-byte answer; GET_REPORT feature 8; SET_REPORT feature 3 with the stored profile, its number at `0x65C`; the save | seen (P:445-447, P:465-467) |
| choosing the profile already active | `C8 64` and its answer; GET_REPORT feature 8; no write | seen (P:469-471) |
| an import | SET_REPORT feature 8 (even unchanged); 0.9 s later SET_REPORT feature 3; 3.85 s later the save | seen (P:518) |
| an export, the device description, the profiles' contents | nothing on USB | seen (P:481, P:523-531) |
| a flow sensor type choice | SET_REPORT feature 3 with only `0x06..0x07` changed; the save 3.83 s later | seen (P:534-536) |
| its window closes | the save, once | seen (P:104) |

Never seen and not to be expected: firmware update and factory reset
traffic (not recorded on purpose). What those requests are is **open**. Any
request not in this file should get a stall (**assumed**).

### 5.5 Stalls and late answers under Windows

| Case | What Windows does | Evidence |
|---|---|---|
| a stall or error on #2 to #6 of 5.2 | back to the port reset, 3 times; then "Unknown Device" | reported (W7) |
| a stall on the MS OS 2.0 request | interface 0 without a driver (**assumed**) | |
| a stall on SET_IDLE | ignored | **assumed** |
| a stall on interrupt IN | `hidclass` resets the pipe and reads again | **assumed** |
| every SET_REPORT stalls | it resent the settings write about every 11 ms, 97 times, then the save 43 times. No error shown; the field kept the new value. It did not resend once writes were taken again | seen (W) |
| a late answer to a GET_REPORT or SET_REPORT; a stalled GET_REPORT | **open** | |
| no status report for 25 s | it kept the last values, showed no warning, and went on when reports came back | seen (W) |
| a stalled or late bulk packet or query | **open**; WinUSB's default pipe timeout is none, so a late answer waits (**assumed**, WinUSB defaults) | |

## 6. Answers that must be exact

| Answer | Hosts that depend on it | Why |
|---|---|---|
| device descriptor | all | VID, PID, bcdDevice pick the drivers; bMaxPacketSize0 |
| configuration set (65 bytes) | all | interfaces, endpoints, report descriptor length |
| report descriptor (60 bytes) | Linux, Windows | report lengths: hidraw and hidclass size their buffers from it |
| serial string | Linux (`HID_UNIQ`), Windows (instance ID), Coldplate | must equal the status and query serial (**assumed**, [wire.md](wire.md) 1.4) |
| BOS and the MS OS 2.0 set | Windows | the driver of interface 0 |
| status report: ID, length 327, serial, firmware, start count, uptime, `0x0F` | Coldplate, kernel | identity, restart watch, save watch |
| status rate ≤ 2 s apart | kernel, Coldplate | `ENODATA` after 2 s; Coldplate's "silent" after 2.5 s, lost after 5 s |
| settings and names: length, ID, CRC, structure | Coldplate, the Windows software | Coldplate refuses anything else |
| read-back equal to the write | Coldplate | it compares every byte |
| query answer: 12 bytes, `0x64` first, firmware ≥ 1000 | Coldplate | no open without it |
| override and software sensor echo in the status report | Coldplate | resend and warnings |

## Open points

- Whether the device answers `GET_REPORT` input 1.
- The device's answer to SET_IDLE, SET_PROTOCOL, GET_STATUS of interface
  and endpoint, GET_INTERFACE.
- GET_REPORT with a wLength other than the report's length. The Windows
  software sends 1631 for names (W).
- A SET_REPORT of wrong length, CRC or structure; an unknown report ID.
- Why a read 0 ms after a write was once refused (R:b6).
- Why every feature request stalled after a write sent straight after
  another (R:b6, [wire.md](wire.md) 3). Hosts keep 200 ms anyway.
- The phase and jitter of the status report on `0x83`.
- Bulk IN: whether anything but `C8 64` queues an answer. What happens to
  an answer the host never reads, and to a second query before the first
  is read.
- What a USB bus reset or SET_CONFIGURATION does to the device's state:
  overrides, software sensor values, unsaved settings. A replug of the USB
  lead with the 12 V on kept unsaved settings and did not restart the
  device (R:b6).
- The `EPROTO` after releasing interface 0 right after a bulk packet
  (open-aqua): its cause, and whether to model it.
- When the Windows software reads settings and names beyond the window's
  opening (W).
- Whether the Windows software keeps a bulk IN read pending.
- Whether the Windows software sends the query at a start with a software
  sensor or override set up.
- What the Windows software does on a late answer or a stalled read.
- When the Windows software's background service writes the default profile:
  not at install, start or reboot in one run (W).
- Windows 10 enumeration and physical USB resets under Windows 11.
- Which Linux programs read `tempN_offset`, `fan9_pulses` or `pwmN` at
  plug-in, causing feature reads.
- USB suspend: neither host is known to suspend the device (Linux showed
  "control on", probe); the simulator's answer to a suspend is open.

## Contradictions

- Coldplate's `docs/architecture.md` says a names write "is saved at once"
  (A:268). The code saves 3.8 s later: `session.rs:4628` and
  `session.rs:4045` set the save for `now + SAVE_DELAY`, and `coldplatectl
  name` waits `SAVE_DELAY` before it (`ctl:1067`, `ctl:914-934`).
- The kernel driver's comment says the Windows software sends the save
  "after every change" and sends it as a feature report (K-aqc, P:105).
  Recordings show it as an output report, 3.73 to 3.99 s after the last
  settings write, and not after a names write (P:104, P:328-329).
- The report descriptor declares report 2 as output only, yet the kernel
  driver sends it as a feature report (rdesc, K-aqc `aqc_send_ctrl_data`).
- The old fake announces MS OS 2.0 in its BOS (vendor code 7) but stalls
  every vendor request (fake:83, fake:704-747). A Windows guest would see
  the capability and then fail the request.
- The old fake stalls SET_REPORT feature 2, the kernel driver's save. So a
  `pwmN` write against it reports an error after the settings are written
  (fake:731-735, K-aqc).
- `docs/architecture.md` says the service takes a sample "once a second"
  (A:22). While a device is open, the code takes one per status report the
  device sends (`server.rs:1065-1099`), so the rate is the device's.
- The Windows software sent an overrides packet at its start in the
  reference VM (P:423-424). In W its service sent no bulk packet in 18
  minutes, with no software sensor and no override set up. Which holds when
  is open.
- The old fake's serial 99999-00001 cannot be held in the status report's
  16-bit halves; it reads 65535-00001 there (fake:15-16), while its string
  descriptor says 99999-00001. The status serial and the string disagree.

## Checked

This page was checked against its sources on 2026-12-09.

- 3.1: the kernel sends a device qualifier request. `hub_port_connect`
  calls `check_highspeed` for a full-speed device with bcdUSB ≥ `0x0200`.
  It does so whenever any high-speed hub exists, and `usb_get_descriptor`
  tries 3 times. [usbredir.md](usbredir.md) run 2 saw the three requests.
  Row #7a covers them; row #14a covers the strings run 2 saw after
  SET_CONFIGURATION.
- 3.4: not every control report of the kernel driver waits 200 ms. The
  feature 2 save goes straight after the settings write
  (`aqc_send_ctrl_data`).
- Contradiction 1 (names saved at once) holds against the code:
  `session.rs:4045`, `4628` and `ctl:1067` confirm the 3.8 s delay.
  [behaviour.md](behaviour.md) follows the code.
