# OCTO wire format

This page lists every byte the OCTO (USB `0c70:f011`, firmware 1021) sends,
and every byte a host sends it. It is for anyone who builds or checks the
simulator's reports and descriptors.

It gives enough to rebuild the first and parse the second. Control behaviour
is in [behaviour.md](behaviour.md), except where it decides a byte. Who sends
which request, and when, is in [hosts.md](hosts.md).

Contents:

- [Conventions](#conventions)
- [1. USB device](#1-usb-device)
- [2. HID report descriptor](#2-hid-report-descriptor)
- [3. How hosts carry each report](#3-how-hosts-carry-each-report)
- [4. Checksum](#4-checksum)
- [5. Status report `0x01`](#5-status-report-0x01)
- [6. Settings report `0x03`](#6-settings-report-0x03)
- [7. Save report `0x02`](#7-save-report-0x02)
- [8. Names report `0x08`](#8-names-report-0x08)
- [9. Bulk interface 0](#9-bulk-interface-0)
- [10. Identity numbers](#10-identity-numbers)
- [11. Bytes of unknown meaning](#11-bytes-of-unknown-meaning)
- [Checked](#checked)

## Conventions

The evidence marks **seen**, **measured**, **reported**, **decoded**,
**assumed** and **open** are defined in
[behaviour.md](behaviour.md#evidence-and-sources). Here the dump in
`fixtures/octo-1021/` counts as read from the device.

Short forms name lines in [Coldplate](https://github.com/sknowledge1/Coldplate)
and files in this repository:

| Short form | File |
|---|---|
| `P:n` | Coldplate `docs/devices/octo-protocol.md`, line n |
| `B:n` | Coldplate `docs/devices/octo-behaviour.md`, line n |
| `A:n` | Coldplate `docs/architecture.md`, line n |
| `Q:n` | Coldplate `docs/devices/quadro-protocol.md`, line n |
| `status.rs:n` and the like | Coldplate `crates/coldplate-proto/src/octo/<file>`, line n |
| `checksum.rs:n` | Coldplate `crates/coldplate-proto/src/checksum.rs` |
| `dev/octo.rs:n`, `hidraw.rs:n`, `usbfs.rs:n` | Coldplate `crates/coldplate-device/src/<file>` |
| `desc`, `rdesc`, `in01`, `f03`, `f08`, `lsusb`, `probe`, `uevent` | `fixtures/octo-1021/` files `usb-descriptors.bin`, `hid-report-descriptor-hidraw5.bin`, `input-01.bin`, `feature-03.bin`, `feature-08.bin`, `lsusb-v.txt`, `probe.txt`, `uevent-hidraw5.txt` |
| `descriptors/` | `fixtures/octo-1021/descriptors/`: descriptors read from the real OCTO on 9 Dec 2026 |
| `R:b1` and the like | bench runs on the real OCTO, 12 Dec 2026, by test; reports in `local/bench/` (not published) |
| `W` | [windows-guest.md](../windows-guest.md), Windows 11 with the physical and virtual OCTO in separate guests |

- Report fields are big-endian (P:23). USB descriptor fields are
  little-endian, as USB defines.
- Report offsets count from the report ID byte, which is byte 0 (P:23).
- "Dump" means the files in `fixtures/octo-1021/`. Their serial number is
  replaced by the simulator's: 10000-00001, halves `0x2710 0x0001`.
- The checksum of the dump's settings (`0x119C`) is the one its status
  report names at `0x0F`. Both were read in one session (decoded).

## 1. USB device

### 1.1 Bus

| Fact | Value | Evidence |
|---|---|---|
| Speed | Full Speed, 12 Mbit/s | seen, lsusb line 2 |
| Vendor, product | `0x0C70`, `0xF011` | seen, desc 0x08..0x0B |
| Interfaces | 0 vendor specific (bulk), 1 HID | seen, desc; P:27-30 |
| Linux drivers | none on interface 0; `usbhid` and `aquacomputer_d5next` on interface 1 | seen, uevent; P:29-30 |
| Device status (GET_STATUS) | `00 00`: bus powered, no remote wakeup | seen, lsusb "Device Status: 0x0000" |

### 1.2 Device descriptor

`desc` bytes `0x00..0x11`, 18 bytes: `12 01 10 02 EF 02 01 40 70 0C 11 F0 00 01 01 02 03 01`. **seen**

| Byte | Field | Value | Meaning |
|---|---|---|---|
| 0 | bLength | `0x12` | 18 |
| 1 | bDescriptorType | `0x01` | device |
| 2..3 | bcdUSB | `10 02` | USB 2.10, so hosts ask for the BOS (1.5) |
| 4 | bDeviceClass | `0xEF` | miscellaneous |
| 5 | bDeviceSubClass | `0x02` | common class |
| 6 | bDeviceProtocol | `0x01` | interface association |
| 7 | bMaxPacketSize0 | `0x40` | 64 |
| 8..9 | idVendor | `70 0C` | `0x0C70` |
| 10..11 | idProduct | `11 F0` | `0xF011` |
| 12..13 | bcdDevice | `00 01` | 1.00. Whether it follows the hardware number 1000 is **open** |
| 14 | iManufacturer | `0x01` | string 1 |
| 15 | iProduct | `0x02` | string 2 |
| 16 | iSerialNumber | `0x03` | string 3 |
| 17 | bNumConfigurations | `0x01` | 1 |

No device qualifier is printed by lsusb, though it asks a USB 2.x device
for one. So the device does not return one (decoded, lsusb). A simulator
should stall that request (assumed). Linux asks for it at each plug-in,
three times on a stall ([hosts.md](hosts.md) 3.1, #7a).

### 1.3 Configuration descriptor set

`desc` bytes `0x12..0x52`, 65 bytes (`wTotalLength 0x0041`). **seen** for every byte.

Configuration, `desc` 0x12..0x1A: `09 02 41 00 02 01 04 01 01`

| Byte | Field | Value | Meaning |
|---|---|---|---|
| 0 | bLength | `0x09` | |
| 1 | bDescriptorType | `0x02` | configuration |
| 2..3 | wTotalLength | `41 00` | 65 |
| 4 | bNumInterfaces | `0x02` | |
| 5 | bConfigurationValue | `0x01` | |
| 6 | iConfiguration | `0x04` | string 4 |
| 7 | bmAttributes | `0x01` | bit 7 (must be set) is clear; lsusb flags it. Reproduce as is |
| 8 | bMaxPower | `0x01` | 2 mA |

Interface association, `desc` 0x1B..0x22: `08 0B 00 01 FF 00 00 02`

| Byte | Field | Value |
|---|---|---|
| 0 | bLength | 8 |
| 1 | bDescriptorType | `0x0B` |
| 2 | bFirstInterface | 0 |
| 3 | bInterfaceCount | 1 |
| 4 | bFunctionClass | `0xFF` vendor |
| 5 | bFunctionSubClass | 0 |
| 6 | bFunctionProtocol | 0 |
| 7 | iFunction | 2 ("OCTO") |

Interface 1 has no association descriptor of its own (seen).

Interface 0, `desc` 0x23..0x2B: `09 04 00 00 02 FF 00 00 02`

| Byte | Field | Value |
|---|---|---|
| 2 | bInterfaceNumber | 0 |
| 3 | bAlternateSetting | 0 |
| 4 | bNumEndpoints | 2 |
| 5..7 | class, subclass, protocol | `FF 00 00` |
| 8 | iInterface | 2 ("OCTO") |

Endpoint, `desc` 0x2C..0x32: `07 05 81 02 40 00 00`. Bulk IN `0x81`, 64 bytes, bInterval 0.

Endpoint, `desc` 0x33..0x39: `07 05 02 02 40 00 00`. Bulk OUT `0x02`, 64 bytes, bInterval 0.

Interface 1, `desc` 0x3A..0x42: `09 04 01 00 01 03 00 00 05`

| Byte | Field | Value |
|---|---|---|
| 2 | bInterfaceNumber | 1 |
| 3 | bAlternateSetting | 0 |
| 4 | bNumEndpoints | 1 |
| 5..7 | class, subclass, protocol | `03 00 00`: HID, no boot interface |
| 8 | iInterface | 5 ("Device") |

HID descriptor, `desc` 0x43..0x4B: `09 21 11 01 00 01 22 3C 00`

| Byte | Field | Value |
|---|---|---|
| 0 | bLength | 9 |
| 1 | bDescriptorType | `0x21` HID |
| 2..3 | bcdHID | `11 01`: 1.11 |
| 4 | bCountryCode | 0 |
| 5 | bNumDescriptors | 1 |
| 6 | bDescriptorType | `0x22` report |
| 7..8 | wDescriptorLength | `3C 00`: 60 |

Endpoint, `desc` 0x4C..0x52: `07 05 83 03 40 00 05`. Interrupt IN `0x83`, 64 bytes, bInterval 5 (5 ms at full speed).

There is no interrupt OUT endpoint. So output and feature reports go over
the control pipe (decoded).

### 1.4 String descriptors

Texts are **seen** in lsusb and uevent. The bytes are UTF-16LE, as USB
defines, and **seen** in `descriptors/string0.bin` … `string5.bin`
(`string3.bin` holds the made-up serial).

| Index | Used by | Text | bLength |
|---|---|---|---|
| 0 | language list | `0x0409` (English, US) only | 4 |
| 1 | iManufacturer | `Aqua Computer GmbH & Co. KG` | 56 |
| 2 | iProduct, iFunction, interface 0 | `OCTO` | 10 |
| 3 | iSerialNumber | `10000-00001` (dump, replaced) | 24 |
| 4 | iConfiguration | `Default` | 16 |
| 5 | interface 1 | `Device` | 14 |

- The real serial string has the form `AAAAA-BBBBB`, five digits each. The
  dump replaced it and the status serial with the same value. That the
  string always equals the status report's serial is **assumed**.
- Linux builds `HID_NAME` from strings 1 and 2 and `HID_UNIQ` from string 3
  (seen, uevent). Coldplate tells devices apart by `HID_UNIQ`
  (`hidraw.rs:52-57`, A:467).
- The device answers string `0xEE` (MS OS 1.0) with `MSFT100`, vendor
  code 7 (**seen**, `descriptors/`). Windows 11 did not ask for it (W).

### 1.5 BOS and MS OS 2.0

The BOS, 33 bytes, **seen** in `descriptors/bos.bin`; lsusb's fields
agree:

```text
05 0F 21 00 01
1C 10 05 00  DF 60 DD D8 89 45 C7 4C 9C D2 65 9D 9E 64 8A 9F  00 00 03 06  B2 00  07  00
```

| Part | Bytes | Meaning |
|---|---|---|
| BOS head | `05 0F 21 00 01` | length 5, type 15, total 33, one capability |
| capability head | `1C 10 05 00` | length 28, type 16, platform capability, reserved 0 |
| UUID | `DF 60 … 9F` | `{D8DD60DF-4589-4CC7-9CD2-659D9E648A9F}`: the MS OS 2.0 platform capability |
| dwWindowsVersion | `00 00 03 06` | `0x06030000`, Windows 8.1 and later |
| wMSOSDescriptorSetTotalLength | `B2 00` | 178 bytes |
| bMS_VendorCode | `07` | vendor request number for the set |
| bAltEnumCode | `00` | no alternate enumeration |

Windows fetches the set with a vendor control request: `C0 07 00 00 07 00
B2 00` (bmRequestType `0xC0`, bRequest 7, wValue 0, wIndex 7, wLength 178)
(**seen**, W).

The 178 bytes are **seen** in `descriptors/msos20.bin`. They decide which
Windows driver takes interface 0, and the Windows software needs interface
0 for its bulk packets. Their layout:

| Part | Bytes |
|---|---|
| set header | 10 |
| configuration subset header | 8 |
| function subset header, first interface 0 | 8 |
| compatible ID `WINUSB` | 20 |
| registry property `DeviceInterfaceGUIDs`, REG_MULTI_SZ, one GUID | 10 + 42 + 80 = 132 |

The GUID is `{99c4bbb0-e925-4397-afee-981cd0702166}`. Windows 11 bound
interface 0 to WinUSB through this set, with no INF (W).

## 2. HID report descriptor

`rdesc`, 60 bytes. **seen**; decoded item by item.

| Offset | Bytes | Item | Value |
|---|---|---|---|
| 0x00 | `06 00 FF` | Usage Page | `0xFF00`, vendor |
| 0x03 | `09 01` | Usage | 1 |
| 0x05 | `A1 01` | Collection | application |
| 0x07 | `85 01` | Report ID | 1 |
| 0x09 | `15 00` | Logical Minimum | 0 |
| 0x0B | `26 FF 00` | Logical Maximum | 255 |
| 0x0E | `75 08` | Report Size | 8 bits |
| 0x10 | `96 46 01` | Report Count | 326 |
| 0x13 | `09 01` | Usage | 1 |
| 0x15 | `81 02` | Input | data, variable, absolute |
| 0x17 | `85 02` | Report ID | 2 |
| 0x19 | `15 00` | Logical Minimum | 0 |
| 0x1B | `26 FF 00` | Logical Maximum | 255 |
| 0x1E | `75 08` | Report Size | 8 |
| 0x20 | `96 0A 00` | Report Count | 10 |
| 0x23 | `09 01` | Usage | 1 |
| 0x25 | `91 02` | Output | data, variable, absolute |
| 0x27 | `85 03` | Report ID | 3 |
| 0x29 | `96 5E 06` | Report Count | 1630 |
| 0x2C | `09 00` | Usage | 0 |
| 0x2E | `B2 02 01` | Feature | `0x0102`: data, variable, absolute, buffered bytes |
| 0x31 | `85 08` | Report ID | 8 |
| 0x33 | `96 F4 03` | Report Count | 1012 |
| 0x36 | `09 00` | Usage | 0 |
| 0x38 | `B2 02 01` | Feature | as above |
| 0x3B | `C0` | End Collection | |

| Report | Kind | Length with ID | Content |
|---|---|---|---|
| `0x01` | input | 327 | status (section 5) |
| `0x02` | output | 11 | save command (section 7) |
| `0x03` | feature | 1631 | settings (section 6) |
| `0x08` | feature | 1013 | names (section 8) |

Report 2 is declared as output only, and 1 as input only. Probe confirms
each length "as described" (seen, probe).

## 3. How hosts carry each report

Setup packets are shown as the 8 bytes on the wire. wIndex 1 is the HID
interface.

| What | Pipe | Setup | Data | Evidence |
|---|---|---|---|---|
| status `0x01` | interrupt IN `0x83` | none | 327 bytes from the ID: five packets of 64 and one of 7 | seen (P:45, probe "3 in 3 s"); packet split decoded |
| status by GET_REPORT | control | `A1 01 01 01 01 00 47 01` | | no host is known to ask. Whether the device answers is **open** |
| settings read | control GET_REPORT | `A1 01 03 03 01 00 5F 06` | 1631 bytes IN, starting `03` | seen (P:94, f03 starts `03`); 26 packets (25 × 64 + 31) |
| settings write | control SET_REPORT | `21 09 03 03 01 00 5F 06` | 1631 bytes OUT, starting `03` | seen (P:94-95) |
| names read | control GET_REPORT | `A1 01 08 03 01 00 F5 03` | 1013 bytes, starting `08` | seen (P:314, f08) |
| names write | control SET_REPORT | `21 09 08 03 01 00 F5 03` | 1013 bytes | seen (P:315) |
| save, as Coldplate and the Windows software send it | control SET_REPORT, output | `21 09 02 02 01 00 0B 00` | 11 bytes | seen as an output report (P:100, P:104). Control pipe decoded: no interrupt OUT exists |
| save, as the kernel driver sends it | control SET_REPORT, feature | `21 09 02 03 01 00 0B 00` | 11 bytes | reported (P:105). Report 2 is not a declared feature. The device acknowledged it and updated `0x0F` (measured, R:b2) |
| report descriptor | control GET_DESCRIPTOR | `81 06 00 22 01 00 xx xx` | 60 bytes | seen (rdesc). wLength as the host asks |
| software sensors, overrides, sound, query | bulk OUT `0x02` | none | 51, 63, 51, 2 bytes, one packet each | seen (P:339-456) |
| screen lighting | bulk OUT `0x02` | none | 364 bytes, one transfer: five packets of 64 and one of 44 | seen (W); packet split decoded |
| query answer | bulk IN `0x81` | none | 12 bytes, one short packet | seen (P:443-456) |

Host details:

- Linux hidraw asks a feature report with `HIDIOCGFEATURE(len)`. The buffer
  starts with the report ID. usbhid then sends wLength = len, ID included
  (`hidraw.rs:232-258`, `hidraw.rs:391-403`; kernel behaviour **reported**).
  Coldplate asks exactly 1631 and 1013 (`dev/octo.rs:165-187`).
- A hidraw `write()` of the save goes out as SET_REPORT, output, because
  the interface has no interrupt OUT (`hidraw.rs:297-311`; decoded).
- The device's GET_REPORT answer starts with the report ID (seen: f03 and
  f08 start `03` and `08`).
- The Windows software asks the names report (1013 bytes) with wLength
  1631 (seen, W). What the device does with a GET_REPORT whose wLength is
  not the report's length is **open**. Answering `min(wLength, length)`
  bytes is **assumed**; Windows took that answer (W).
- A settings write takes about 55 ms from submit to completion. A names
  write takes about 35 ms, a settings read about 55 ms (measured, R:b1,
  R:b6).
- What it does with a SET_REPORT of the wrong length, a wrong checksum, or a
  structure version other than 2 is **open**.
- A settings or names write reads back as sent: Coldplate compares every
  byte after each write (`dev/octo.rs:170-187`, `dev/octo.rs:244-254`). No
  failure is recorded in the protocol notes (assumed from that).
- Hosts space control reports 200 ms apart and wait 200 ms before a
  read-back (A:278-279). Kernel driver and Coldplate do so. Coldplate
  retries a read refused with `EPIPE`, `EIO` or `EAGAIN` once
  (`hidraw.rs:353-361`, A:280).
- Reads 100, 50 and 10 ms after a settings write were answered, 3 of 3
  each, with the new settings. Of three reads 0 ms after, one was refused
  with `EPIPE` in 4.3 ms (measured, R:b6). The Coldplate service also read
  the device then, so the cause is **open**.
- In one run (R:b6), two settings writes 56 ms apart (output 8 at 13 % and
  14 %) were both taken. A read 200 ms later showed the second. The device
  then answered a settings read and took a third write (15 %). The next
  write (16 %), sent straight after it, was not taken. A control request
  hung for 5 s (`ETIMEDOUT`); the timing fits that 16 % write. After that
  every feature GET and SET failed with `EPIPE`, settings and names alike.
  Status reports and control went on; the start count stayed. Only
  unplugging the USB lead, with the 12 V on, cleared it. RAM then held the
  15 % write, checksum `2B45` (`local/bench/after-replug-03.bin`). Seen
  once; trigger and cause **open**.
- Releasing interface 0 straight after a bulk packet made the next hidraw
  feature requests fail with `EPROTO` (**reported** by open-aqua, P:432-441).
  Not seen by Coldplate.
- Linux and Windows send SET_IDLE and similar class requests at start. The
  device's answers are **open**; stalling SET_IDLE is harmless to both
  hosts (assumed).

## 4. Checksum

**seen** (P:32-41, `checksum.rs:1-35`).

| Property | Value |
|---|---|
| Algorithm | CRC-16/USB: reflected polynomial `0xA001`, init `0xFFFF`, final XOR `0xFFFF` |
| Check value | `"123456789"` gives `0xB4C8` (decoded, computed) |
| Covers | bytes 1 to length − 3: everything after the first byte and before the last two |
| Stored | last two bytes, big-endian |
| Used by | reports `0x03`, `0x08`, `0x02`; bulk packets `0x04`, `0x0A`, `0x0C` |
| Not used by | status `0x01`; device query `C8 64` and its answer |

```text
crc = 0xFFFF
for b in data[1 : len-2]:
    crc ^= b
    repeat 8: crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
crc ^= 0xFFFF            # store as data[len-2] = crc >> 8, data[len-1] = crc & 0xFF
```

| Test vector | Checksum | Source |
|---|---|---|
| save `02 00 00 00 02 00 00 00 00` | `34 C6` | `mod.rs:47` (seen) |
| dump settings f03 | `11 9C` at `0x65D` | f03 (seen, recomputed) |
| dump names f08 | `F3 A4` at `0x3F3` | f08 (seen, recomputed) |
| overrides, all neutral | `18 0A` | `bulk.rs:200-206` (seen) |
| software sensor 1 = 35.38 %, others none | `62 3E` | `bulk.rs:147-160` (seen) |

The status report's last two bytes are `FF FF`. CRC over its bytes 1..0x144
is `0x1732`, so they are no checksum (decoded).

## 5. Status report `0x01`

Interrupt IN, 327 bytes, about once a second, no checksum (P:45, probe
"3 in 3 s"). The kernel driver and Coldplate read a longer report the same
way and refuse a shorter one (P:47-48, `status.rs:180-186`).

Signed fields are two's complement. "No value" is `0x7FFF` (P:62).

| Offset | Size | Meaning | Dump (in01) | Evidence |
|---|---|---|---|---|
| `0x00` | 1 | report ID | `01` | seen |
| `0x01` | 2 | unknown | `00 02` | open; same in all four reports read (in01, probe, two Coldplate test reports). Settings and names hold `0x0002` here too |
| `0x03` | 4 | serial number, two halves, printed `%05u-%05u` | `27 10 00 01` = 10000-00001 | seen (P:55, `status.rs:323-325`) |
| `0x07` | 2 | 1000; hardware revision | `03 E8` | value seen; meaning assumed (P:56) |
| `0x09` | 4 | unknown | `00 01 00 65` | open; constant in four reports |
| `0x0D` | 2 | firmware version | `03 FD` = 1021 | seen (P:57) |
| `0x0F` | 2 | checksum of the saved settings copy | `11 9C` | seen (P:58); rule below |
| `0x11` | 3 | unknown | `00 01 00` | open; constant in four reports |
| `0x14` | 4 | time since start, 0.1 s | `00 0B EF 41` = 78 214.5 s | seen (P:59) |
| `0x18` | 4 | device starts | `00 00 10 7E` = 4222 | seen (P:60) |
| `0x1C` | 4 | seconds run in all; rises by 1200 each time `0x14` passes a multiple of 1200 s, and by 1 (modulo 1200) at each start | `03 2B 4B 7D` = 53 169 021 | value assumed, steps seen (P:61); +1 per start decoded ([behaviour.md](behaviour.md), Operating seconds) |
| `0x20` | 29 | live; `0x21` + 2n (n = 0..7) fan n's current in 0.5 mA, the rest unknown | see 5.4 | decoded hint; rest open |
| `0x3D` + 2n | 2 | temperature sensor n (0..3), 0.01 °C, signed (assumed); `0x7FFF` not connected | `0D 3B` = 33.87 °C, then `7F FF` × 3 | seen (P:62) |
| `0x45` + 2n | 2 | software sensor n (0..15), the number last sent, any unit; `0x7FFF` none | `7F FF` × 16 | seen (P:63) |
| `0x65` | 16 | software sensor unit bytes | all `00` | measured on the last slot (R:b8), other slots assumed |
| `0x75` | 2 | supply voltage, 0.01 V | `04 C0` = 12.16 V | seen (P:64) |
| `0x77` | 2 | current of all fans, mA | `00 1E` = 30 | seen (P:65) |
| `0x79` | 2 | power of all fans, 0.01 W | `00 20` = 0.32 W | seen (P:66) |
| `0x7B` | 2 | flow, 0.1 l/h | `00 00` | position assumed, unit reported (P:67) |
| `0x7D` + 13n | 13 | fan n (0..7), see 5.1 | | seen |
| `0xE5` + 8n | 8 | controller n (0..9), see 5.2 | | seen for fans; strips assumed |
| `0x135` | 2 | unknown | `00 00` | open |
| `0x137` | 2 | alarms raised now, bits as settings `0x650` | `00 00` | seen (P:89) |
| `0x139` | 2 | unknown | `00 00` | open |
| `0x13B` | 2 | alarms raised since start; a bit stays until its switch goes off | `00 00` | seen (P:90) |
| `0x13D` | 4 | unknown | `00 00 00 00` | open |
| `0x141` | 2 | unknown | `27 10` (10000) | open; constant in four reports |
| `0x143` | 2 | unknown | `27 10` (10000) | open; constant in four reports |
| `0x145` | 2 | unknown, not a checksum | `FF FF` | open; constant in four reports |

### 5.1 Fan records

Fan n at `0x7D + 13n`: `0x7D 0x8A 0x97 0xA4 0xB1 0xBE 0xCB 0xD8` (P:68-71,
`status.rs:22-26`). **seen**

| Byte | Size | Meaning |
|---|---|---|
| +0 | 2 | output power, 0.01 % |
| +2 | 2 | voltage, 0.01 V |
| +4 | 2 | current, mA |
| +6 | 2 | electrical power, 0.01 W |
| +8 | 2 | speed, rpm |
| +10 | 2 | torque, 0.01 N·cm: power / (rpm × 2π / 60) |
| +12 | 1 | flags: `0x04` start boost at full power; `0x08` output but no speed signal (set 5 s after, cleared at the first report with output 0). Other bits **open**, 0 in every report |

Dump:

| Fan | Base | Power | Voltage | Current | El. power | rpm | Torque | Flags |
|---|---|---|---|---|---|---|---|---|
| 1 | `0x7D` | 3287 | 1216 | 13 | 15 | 558 | 25 | `00` |
| 2 | `0x8A` | 3287 | 1216 | 3 | 3 | 484 | 5 | `00` |
| 3 | `0x97` | 3287 | 1216 | 3 | 3 | 486 | 5 | `00` |
| 4 | `0xA4` | 3287 | 1216 | 4 | 4 | 476 | 8 | `00` |
| 5 | `0xB1` | 3287 | 1216 | 4 | 4 | 487 | 7 | `00` |
| 6 | `0xBE` | 3287 | 1216 | 3 | 3 | 480 | 5 | `00` |
| 7 | `0xCB` | 3323 | 1216 | 0 | 0 | 929 | 0 | `00` |
| 8 | `0xD8` | 0 | 0 | 0 | 0 | 0 | 0 | `00` |

Checks on the dump (decoded):

- Torque is rounded down: fan 1 gives 25.67, sent 25; fan 5 7.84, sent 7.
  The device works from finer readings than the words. In Coldplate's
  `status-01` ([golden.md](golden.md)), fan 1 reads 14 cW at 478 rpm and
  torque 28, where the words give 27.97.
- `0x77` = sum of fan currents (30); `0x79` = sum of fan powers (32).
- Output power = minimum + controller output × (maximum − minimum) / 10000,
  rounded down. Fan 1: 300 + 3080 × 0.97 = 3287.6, sent 3287. Fan 7:
  3323.49, sent 3323. The protocol notes give 30.19 % → 32.28 % (P:82).
- Fan 7 shows 929 rpm at 0 mA and 0 W; fan 8 shows 0 V.

### 5.2 Controller records

Controller n at `0xE5 + 8n`. n = 0..7 are fans 1..8, 8 and 9 strips 1
and 2 (P:73-83, `status.rs:27-32`). Written by bulk packet `0x0C`, read
back here (seen).

| Byte | Size | Meaning |
|---|---|---|
| +0 | 2 | input offset, 0.01 K, signed (assumed) |
| +2 | 2 | output offset, 0.01 %, signed (assumed) |
| +4 | 2 | output scale × 1000 |
| +6 | 2 | controller output, 0.01 %, override included, before the minimum/maximum fit. For strips: the brightness lit, 0.01 % (assumed) |

| n | Offset | Input | Output | Scale | Controller output |
|---|---|---|---|---|---|
| 0..5 | `0xE5` … `0x10D` | 0 | 0 | 1000 | 3080 |
| 6 | `0x115` | 0 | 0 | 1000 | 3117 |
| 7 | `0x11D` | 0 | 0 | 1000 | 0 |
| 8 | `0x125` | 0 | 0 | 1000 | 10000 |
| 9 | `0x12D` | 0 | 0 | 1000 | 10000 |

Strips show only 1000 and 10000 in every report read (P:83).

### 5.3 Alarm bits

Words `0x137` and `0x13B` (P:89-90):

| Bit | Alarm |
|---|---|
| 0..7 | fan 1..8 speed |
| 8..11 | temperature sensor 1..4 (8, 10, 11 measured, R:b17, R:b18) |
| 12 | flow (assumed: never read during a flow alarm) |
| 13..15 | **open**; 0 |

### 5.4 Bytes `0x20..0x3C`

Unknown, but live. Four reports (in01; probe, 1.0 s later; Coldplate's two
test reports, `testdata/status-firmware-1021.hex` and
`status-after-restart.hex`):

| Offset | in01 | probe | test 1 | test 2 |
|---|---|---|---|---|
| `0x20` | `01` | `01` | `02` | `01` |
| `0x21..0x2D` | `00 1B 00 06 00 06 00 08 00 08 00 07 00` | `00 1A 00 06 00 06 00 07 00 08 00 06 00` | `00 18 00 06 00 05 00 08 00 08 00 06 00` | `00 18 00 05 00 04 00 07 00 07 00 05 00` |
| `0x2E..0x30` | `00 00 00` | same | same | same |
| `0x31..0x32` | `90 AF` | `90 AE` | `92 C3` | `93 BB` |
| `0x33..0x38` | `FF DD FF DE FF DF` | same | `FF DC FF DE FF DF` | `FF DD FF DE FF DF` |
| `0x39..0x3A` | `A9 63` | `A9 62` | `A9 70` | `A9 6F` |
| `0x3B..0x3C` | `5C 5A` | `5C 5A` | `5C 55` | `5C 55` |

The changing bytes fit 16-bit words at odd offsets `0x21..0x3B`, aligned
like the known fields from `0x3D` (decoded, a hint only).

The words at `0x21` + 2n (n = 0..7) follow fan n's current in 0.5 mA
units (decoded from these four reports, a hint):

| Report | Words `0x21..0x2F` | Fan currents (fan base + 4), mA |
|---|---|---|
| in01 | 27, 6, 6, 8, 8, 7, 0, 0 | 13, 3, 3, 4, 4, 3, 0, 0 |
| probe | 26, 6, 6, 7, 8, 6, 0, 0 | 13, 3, 3, 3, 4, 3, 0, 0 |
| test 1 | 24, 6, 5, 8, 8, 6, 0, 0 | 12, 3, 2, 3, 4, 2, 0, 0 |
| test 2 | 24, 5, 4, 7, 7, 5, 0, 0 | 12, 2, 2, 3, 3, 2, 0, 0 |

floor(word / 2) equals the current in 30 of the 32 slots; both misses
(test 1, fans 4 and 6) are 1 off. Fan 7 turns at 929 rpm with 0 mA, and its
word is 0: the words follow current, not speed.

In 300 reports, the word at `0x31` tracked temperature 1 inversely.
At 32.13 °C it was about 38056. At 33.87 °C the dump gives 37039.
The reading varies at a fixed temperature. Its exact meaning is open (R:a14).

Still unknown and live are `0x20` (1 or 2) and `0x39..0x3A`.
`0x33..0x37` read −35, −34, −33 and change once in four reports.
Meaning **open**.

The simulator writes the words at `0x21` + 2n from each fan's current in
0.5 mA. It writes the current field (fan base + 4) as word / 2, floored. It
interpolates `0x31` over the measured range. The remaining unknown
bytes come from the dump.

### 5.5 The settings checksum at `0x0F`

All **seen** (P:58) and **measured** (R:b1, R:b2) unless marked.

| Event | `0x0F` afterwards |
|---|---|
| save after a write | the written settings' checksum, 0.02 to 1.04 s after the save (578 of 583 recorded writes); in the first status report after the save (R:b1, R:b2: 0.5 s there, set by the harness's timing; restores 0.96 to 1.01 s) |
| write without a save | the checksum of the settings in force before that write (firmware 1021, a row of unsaved writes) |
| names write | unchanged (measured, R:b1) |
| save after unsaved writes | the checksum in force |
| firmware 1019 | `0x0000` in one report (**reported**); whether it fills it after a save is **open** |

In the dump it equals the settings' checksum. The same value can follow
two identical unsaved writes. Persistence through a power cut after a
feature 2 save is **open**.

## 6. Settings report `0x03`

HID feature, 1631 bytes, checksum at `0x65D` (P:94-95). A write takes
effect at once. The dump is f03; its checksum `0x119C` is valid.

Field kinds: u8, u16, s16 (two's complement), big-endian. Percent fields
are 0.01 % (0..10000). Temperatures are 0.01 °C, signed.

### 6.1 Head

| Offset | Size | Meaning | Dump | Evidence |
|---|---|---|---|---|
| `0x00` | 1 | report ID | `03` | seen |
| `0x01` | 2 | structure version (assumed); Coldplate refuses anything but 2 | `00 02` | value seen (P:121, `settings.rs:11-12, 100-106`) |
| `0x03` | 1 | unknown. The QUADRO keeps its aquabus address here | `28` | open (P:122, Q:96) |
| `0x04` | 2 | unknown | `00 00` | open; not in Coldplate's notes |
| `0x06` | 2 | flow sensor pulses per litre, u16. Coldplate takes 10..1000 | `00 A9` = 169 | seen; limits reported (P:123) |
| `0x08` | 2 | flow correction, 0.01 %, s16 | `00 00` | seen (P:124) |
| `0x0A` + 2n | 2 | temperature sensor n offset, 0.01 °C, s16. Coldplate takes ±1500 | `00 00` × 4 | seen n = 0, 1; assumed n = 2, 3 (P:125) |

### 6.2 Per-fan setup

Fan n (0..7) at `0x12 + 9n`, through `0x59` (P:127-139, `setting.rs:90-94, 174-176`).

| Byte | Size | Meaning |
|---|---|---|
| +0 | 1 | flags: bit 0 hold minimum power, bit 1 start boost. Bits 2..7 **open** |
| +1 | 2 | minimum power, 0.01 % |
| +3 | 2 | maximum power, 0.01 % |
| +5 | 2 | fallback power, 0.01 % |
| +7 | 2 | maximum speed for bar and chart, rpm |

Seen for fans 1 and 8; fans 2..7 assumed from the step (P:129-131).

| Fan | Offset | Flags | Minimum | Maximum | Fallback | Chart rpm |
|---|---|---|---|---|---|---|
| 1 | `0x12` | `00` | 300 | 10000 | 10000 | 2000 |
| 2 | `0x1B` | `00` | 300 | 10000 | 3007 | 2000 |
| 3 | `0x24` | `00` | 300 | 10000 | 3000 | 1400 |
| 4 | `0x2D` | `00` | 300 | 10000 | 10000 | 2000 |
| 5 | `0x36` | `00` | 300 | 10000 | 10000 | 2000 |
| 6 | `0x3F` | `00` | 300 | 10000 | 10000 | 2000 |
| 7 | `0x48` | `00` | 300 | 10000 | 10000 | 2000 |
| 8 | `0x51` | `00` | 300 | 10000 | 10000 | 2000 |

### 6.3 Per-channel controller

Channel n (0..7) owns 85 bytes from `0x5A + 85n`: the mode byte, then 84
bytes from base = `0x5B + 85n`. Bases: `0x5B 0xB0 0x105 0x15A 0x1AF 0x204
0x259 0x2AE`. The last channel ends at `0x301` (P:141-167, `setting.rs:95-96,
178-180, 183-245`).

| Byte | Size | Meaning |
|---|---|---|
| base − 1 | 1 | mode: 0 power preset, 1 target temperature, 2 curve, 3..10 follow fan 1..8. Seen 0, 1, 2, 3, 5, 9; others assumed (P:155). Other values **open**; Coldplate keeps them as read (`setting.rs:136-148`) |
| +0x00 | 2 | power preset, 0.01 % |
| +0x02 | 2 | source: 0..3 temperature sensor 1..4, 4 flow, 5..20 software sensor 1..16, `0xFFFF` none (P:157) |
| +0x04 | 2 | target temperature, s16 |
| +0x06 | 2 | P, signed 16-bit (measured with positive and negative errors, R:b14) |
| +0x08 | 2 | I |
| +0x0A | 2 | D |
| +0x0C | 2 | reset time, 0.1 s |
| +0x0E | 2 | hysteresis, 0.01 K |
| +0x10 | 2 | unknown, `0x0001` on every channel (**open**, P:164) |
| +0x12 | 2 | curve startup temperature, s16 |
| +0x14 + 2i | 2 | curve point i (0..15) temperature, s16 |
| +0x34 + 2i | 2 | curve point i power, 0.01 % |

Dump:

| Ch | Mode at | Mode | Preset | Source | Target | P | I | D | Reset | Hyst. | +0x10 | Startup | Curve |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `0x5A` | 5 (fan 3) | 9020 | 8 (soft 4) | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 2800 | A |
| 2 | `0xAF` | 5 | 0 | 0 | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 3690 | B |
| 3 | `0x104` | 2 | 10000 | 0 | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 1350 | C |
| 4 | `0x159` | 5 | 0 | 0 | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 2800 | A |
| 5 | `0x1AE` | 5 | 2947 | `FFFF` | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 2800 | A |
| 6 | `0x203` | 5 | 762 | `FFFF` | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 2800 | A |
| 7 | `0x258` | 2 | 10000 | 0 | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 1350 | D |
| 8 | `0x2AD` | 0 | 0 | `FFFF` | 3500 | 1400 | 1200 | 0 | 40 | 20 | 1 | 2800 | A |

| Curve | Temperatures, points 1..16 | Powers, points 1..16 |
|---|---|---|
| A | 2700 2810 2890 2980 3060 3150 3229 3320 3400 3490 3570 3660 3740 3829 3910 4000 | 0 140 280 500 800 1200 1680 2260 2920 3660 4500 5420 6440 7540 8720 10000 |
| B | 3000 3460 3920 4380 4840 5300 5760 6220 6680 7140 7600 8059 8520 8980 9440 9900 | 300 441 718 1087 1533 2047 2622 3254 3938 4672 5453 6279 7148 8059 9010 10000 |
| C | 1000 1230 1470 1700 1930 2170 2400 2630 2870 3100 3329 3570 3800 4029 4270 4500 | 0 0 0 0 166 331 583 941 1424 2052 2845 3823 5007 6417 8074 10000 |
| D | as C | 500 501 516 557 641 782 996 1300 1710 2244 2918 3749 4755 5954 7363 9000 |

Values like 3229 and 8059 are one unit low. The Windows software's float
round trip does that (assumed, P:550-553; seen, W: a write lowered two
more points by 0.01 %). The device stores them as written.

The device stores these as written and reads them back unchanged (measured,
R:b13, R:b14):

- P above 32767;
- curve points out of order or sharing a temperature;
- a minimum above the maximum (6.2).

### 6.4 Gap after the channels

| Offset | Size | Meaning | Dump | Evidence |
|---|---|---|---|---|
| `0x302` | 2 | unknown; no Coldplate field covers it | `00 00` | open (decoded: between channel 8's last curve power at `0x300` and `0x304`) |

### 6.5 RGBpx

| Offset | Size | Meaning | Dump | Evidence |
|---|---|---|---|---|
| `0x304` | 1 | brightness, percent × 2.55 rounded half to even, 0..255 | `FF` | seen (P:202, `rgbpx.rs:12-14`) |
| `0x305` | 2 | flags; `0x0002` strips off. Other bits **open** | `00 02` | seen; width assumed (P:203) |
| `0x307` + 70n | 70 | LED controller n (0..11): 0..5 strip 1, 6..11 strip 2; through `0x64E` | below | seen (P:204) |

LED controller record (P:209-223, `rgbpx.rs:86-108, 335-393`):

| Byte | Size | Meaning |
|---|---|---|
| +0 | 1 | strip, 0 or 1 |
| +1 | 1 | first LED, from 0 (0..89) |
| +2 | 1 | LED count (1..90) |
| +3 | 1 | effect code; 0 = no controller |
| +4 | 2 | flags, per effect; `0x4000` speed by source, `0x8000` brightness by source |
| +6 | 2 | data source: `0xFFFF` none, 0..3 temperature sensors, 4 flow, 5..20 software sensors, 19 + 2n fan n (1..8) speed, 20 + 2n its power, `0x25` sound |
| +8 | 1 | rising attenuation, 1..100 |
| +9 | 1 | falling attenuation, 1..100 |
| +10 | 2 | speed curve from, s16 |
| +12 | 2 | speed curve to, s16 |
| +14 | 1 | speed at from, 0..100 |
| +15 | 1 | speed at to, 0..100 |
| +16 | 2 | brightness curve from, s16 |
| +18 | 2 | brightness curve to, s16 |
| +20 | 1 | brightness at from, 0..255 |
| +21 | 1 | brightness at to, 0..255 |
| +22 + 2i | 2 | parameter i (0..11), s16 |
| +46 + 4c | 4 | colour c (0..5): hue u16 (0..1535, degrees × 1535 / 360 rounded down), saturation u8, value u8 |

Effect codes:

| Code | Effect |
|---|---|
| `01` | single colour |
| `02` | breathing |
| `03` | rotating rainbow |
| `04` | blinking |
| `05` | colour change |
| `07` | sequence |
| `08` | scanner |
| `09` | laser |
| `0A` | wave |
| `0B` | colour sequence |
| `0C` | colour shift |
| `0D` | bar graph |
| `0E` | flame |
| `0F` | rain |
| `10` | snowfall |
| `11` | stardust |
| `12` | colour switch |
| `13` | swiping rainbow |
| `14..17` | sound effects |
| `18` | AMBIENTpx |
| `21` | colour gradient |

`06` and `19..20` are stored and read back, LEDs dark (**reported**,
P:262). Parameters and flags per effect: P:242-262.

Dump records 0..5 (strip 1) share these values:

- flags `0x0000`, except record 4 (`0x0006`);
- source `0xFFFF`;
- attenuation 15 and 25;
- speed curve 0 → 1000 at 1 → 100;
- brightness curve 0 → 1000 at 1 → 255.

| Rec | Offset | First | Count | Effect | Parameters (non-zero) | Colours hue/sat/val |
|---|---|---|---|---|---|---|
| 0 | `0x307` | 0 | 15 | `03` rotating rainbow | 50, 100 | 0/255/255 × 6 |
| 1 | `0x34D` | 15 | 15 | `08` scanner | 25, 40, 20 | 0/0/15, 999/255/255, 254/255/255, 0/255/255 × 3 |
| 2 | `0x393` | 30 | 15 | `0B` colour sequence | 30, 40, 1, 6, 80 | 767/2/255, 507/255/255, 1317/255/255, 197/255/255, 1013/255/255, 1523/255/255 |
| 3 | `0x3D9` | 45 | 15 | `13` swiping rainbow | 25, 10, 5, 5, 25 | 0/0/255, 512/255/120, 0/255/255 × 4 |
| 4 | `0x41F` | 60 | 15 | `04` blinking | 40, 5 | 0/0/15, 0/255/255, 509/255/255, 1023/255/255, 250/255/255, 462/16/255 |
| 5 | `0x465` | 75 | 15 | `0F` rain | 40, 4, 30, 30 | 0/0/0, 120/0/120, 0/255/255 × 4 |

Records 6..11 (`0x4AB 0x4F1 0x537 0x57D 0x5C3 0x609`) equal records 0..5
byte for byte, except byte +0 = `01` (seen, f03).

The dump's attenuation (15, 25) and curves (0..1000, low end 1) differ from
what the Windows software writes when an effect is chosen. It writes 10, 15
and 0..100 (P:217, `rgbpx.rs:411-436`). Where the dump's values come from is
**open**.

### 6.6 Alarms and profile

| Offset | Size | Meaning | Dump | Evidence |
|---|---|---|---|---|
| `0x64F` | 1 | signal output: 0 speed signal, off on alarm; 1 power switch, 1 s pulse on alarm; 2 on while alarm; 3 on, off while alarm | `01` | seen (P:302) |
| `0x650` | 2 | alarm switches, bits as 5.3. Bits 13..15 **open** | `00 00` | seen bits 0..9, 12 (P:303) |
| `0x652` + 2n | 2 | temperature sensor n upper limit, s16 | `13 88` × 4 = 50.00 °C | seen (P:304) |
| `0x65A` | 2 | flow lower limit, 0.1 l/h | `01 5E` = 35.0 l/h | seen (P:305) |
| `0x65C` | 1 | active profile, 1..4 | `01` | seen 1..3, 4 assumed (P:306) |
| `0x65D` | 2 | checksum | `11 9C` | seen (P:307) |

### 6.7 Unknown settings bytes

All other bytes have a known field. Found by masking every field above over
f03 (decoded).

| Offset | Size | Dump |
|---|---|---|
| `0x01` | 2 | `00 02` (structure version, assumed) |
| `0x03` | 1 | `28` |
| `0x04` | 2 | `00 00` |
| setup +0 bits 2..7, 8 fans | bits | 0 |
| channel +0x10: `0x6B 0xC0 0x115 0x16A 0x1BF 0x214 0x269 0x2BE` | 2 each | `00 01` each |
| `0x302` | 2 | `00 00` |
| `0x305` bits other than `0x0002` | bits | 0 |
| LED parameters 9..11 (+40..+45) | 6 per record | `00` × 6 |
| `0x650` bits 13..15 | bits | 0 |

## 7. Save report `0x02`

11 bytes, fixed: `02 00 00 00 02 00 00 00 00 34 C6` (seen, P:99-100,
`mod.rs:47`). Bytes 1..8 are constant; their meaning is **open**. Byte 4,
`02`, may name what to save (assumed from its being the only non-zero
byte). `34 C6` is the checksum of bytes 1..8.

| Sender | Carried as | When | Evidence |
|---|---|---|---|
| the Windows software | output report | when its window closes; 3.73 to 3.99 s after its last settings write | seen (P:104) |
| Coldplate | output report, hidraw `write()` | 3.8 s after a write (`dev/octo.rs:21, 190-192`) | seen |
| kernel driver | feature report | straight after each settings write | reported (P:105). Acknowledgement and checksum change measured separately (R:b2) |

What the device does with other bytes in a report `0x02` is **open**. It
writes no answer.

## 8. Names report `0x08`

HID feature, 1013 bytes. 42 slots of 24 bytes from `0x003`, zero padded;
checksum at `0x3F3` (P:314-324, `names.rs:10-39`). Written whole. **seen**

| Offset | Size | Meaning | Dump | Evidence |
|---|---|---|---|---|
| `0x000` | 1 | report ID | `08` | seen |
| `0x001` | 2 | unknown | `00 02` | open; not in Coldplate's notes |
| `0x003` + 24k | 24 | slot k text | below | seen |
| `0x3F3` | 2 | checksum | `F3 A4` | seen |

| Slots | Offsets | Owner | Dump texts |
|---|---|---|---|
| 0..7 | `0x003 … 0x0AB` | fans 1..8 | `Fan 1` … `Fan 6`, `Pump` (slot 6), `Fan 8` |
| 8..19 | `0x0C3 … 0x1CB` | LED controllers 1..12 | `LED Controller 1` … `LED Controller 12` |
| 20..23 | `0x1E3 … 0x22B` | temperature sensors 1..4 | `Water Temperature`, `Sensor 2`, `Sensor 3`, `Sensor 4` |
| 24 | `0x243` | flow | `Flow` |
| 25 | `0x25B` | unknown; a single space from the factory, emptied by the Windows software (P:323) | empty, 24 × `00` |
| 26..41 | `0x273 … 0x3DB` | software sensors 1..16 | `Soft. Sensor 1` … `Soft. Sensor 16` |

- Slot k at `0x003 + 24k`. Text ends at the first `00`; every byte after it
  in the slot is `00` in the dump (decoded).
- Coldplate writes printable ASCII only, at most 23 characters, so a `00`
  always follows (`names.rs:13, 209-220`). The device needs no `00`: 24
  letters, and `C3 A4`, read back as sent (measured, R:b20).
- The Windows software writes Latin-1, one byte a character: `ü` as `FC`
  (seen, W). How it shows a 24-byte name is **open**.
- After a power cut without a save, the device came back with `Fan 5 `,
  `Fan 6 `, `Fan 7 `, `Fan 8 ` (trailing space) and `Sensor 1`. Slot 25
  held a single space. These are the factory names (assumed, P:333).

## 9. Bulk interface 0

Host to device on bulk OUT `0x02`; the only device answer is on bulk IN
`0x81`. Each packet is one transfer. All but `0x0B` fit one 64-byte USB
packet (decoded). The first byte selects the packet. **seen** (P:339-456)
unless marked.

| Selector | Length | Answer | Sent by the Windows software |
|---|---|---|---|
| `0x04` software sensors | 51 | none | once a second while a software sensor has a source (1.00 to 1.02 s apart; 0.91 to 1.36 s at the extremes) |
| `0x0C` overrides | 63 | none | at its start and whenever a value changes |
| `0x0A` sound | 51 | none | about 31 a second during playback (9.3) |
| `0x0B` screen lighting | 364 | none | about 31 a second per AMBIENTpx controller (9.5, seen W) |
| `0xC8` device query | 2 | 12 bytes on `0x81` | before each profile switch |

What the device does with another selector, a wrong length or a wrong CRC
is **open**. That it sends nothing on `0x81` except the query answer is
**assumed**: Coldplate reads `0x81` only after a query (`dev/octo.rs:228-241`).

### 9.1 Software sensors `0x04`

| Offset | Size | Meaning |
|---|---|---|
| 0 | 1 | `0x04` |
| 1 + 2n | 2 | value of software sensor n (0..15), s16; `0x7FFF` no value: keeps the last value as it is |
| 33 + n | 1 | unit of sensor n |
| 49 | 2 | checksum of bytes 1..48 |

| Unit | Kind | Scale |
|---|---|---|
| 0 | number | whole |
| 1 | number | tenths |
| 2 | number | hundredths |
| 3 | temperature | 0.01 °C |
| 4 | speed | rpm |
| 5 | percent | 0.01 % |
| 6 | flow | 0.1 l/h |
| 7 | power | W |
| 8 | conductivity | 0.1 µS/cm |

- The Windows software clamps to `0x8002..0x7FFE` and never sends `0x7FFF`
  as a value (P:387, `bulk.rs:16, 38-41`).
- With no source, slot = `7F FF`, unit `00` (`bulk.rs:55`).
- Device side (seen, P:394-402; B:163): a value shows at `0x45 + 2n` from
  the next status report. After 15.0 to 15.1 s with no value, the slot
  shows `0x7FFF`. Sending `0x7FFF` does not renew the 15 s. The values
  `0x8000` and `0x7FFE` count as values (measured on sensor 16, R:b8).
- Status echoes units at `0x65 + n`. Sensor 16 showed 3, 5 and 8 at `0x74` and cleared it on expiry (R:b8).

Recorded packets (seen, `bulk.rs:147-175`):

```text
04 0D D2 7F FF ×15 05 00 ×15 62 3E                    sensor 1 = 3538, unit 5
04 00 7B 00 1A 00 0C 7F FF ×13 03 00 07 00 ×13 A8 09  1.23 °C, 26 (unit 0), 12 W
```

### 9.2 Overrides `0x0C`

Three blocks of ten s16 words, one word per channel (P:404-421,
`bulk.rs:64-111`).

| Offset | Size | Meaning |
|---|---|---|
| 0 | 1 | `0x0C` |
| 1 + 2n | 2 | channel n input offset, 0.01 K |
| 21 + 2n | 2 | channel n output offset, 0.01 % |
| 41 + 2n | 2 | channel n output scale × 1000; the Windows software takes 0..10000 |
| 61 | 2 | checksum of bytes 1..60 |

| Channel | Output | Evidence |
|---|---|---|
| 0..6 | fans 1..7 | assumed |
| 7 | fan 8 | seen |
| 8 | strip 1 brightness, scale only, offsets 0 | seen |
| 9 | strip 2 brightness, scale only | assumed |

- Neutral: offsets 0, scale 1000. Packet: `0C`, 40 × `00`, `03 E8` × 10,
  `18 0A` (seen, `bulk.rs:200-206`).
- The device shows what it holds at status `0xE5 + 8n` (+0, +2, +4) (seen).
  It keeps it until told otherwise. Not in the settings or names. Lost at
  power loss (assumed, B:184-188).

### 9.3 Sound `0x0A`

The 51 bytes are `0x0A`, 48 data bytes and the checksum of bytes 1..48.
The first recording was silent (P:291-296). With sound bars on controllers
1–5 and 7, bytes 1, 5, 9, 13, 17 and 25 changed (**seen**, W). Bytes 1 and
5 tracked left and right volume. Byte 25 tracked combined volume.
Controller n (0..11) starts at 1 + 4n. **Seen** on controllers 0..2 with
[three effects together](../windows-guest.md#independent-sound-inputs).
The same stride through the last controller is **assumed**.

| Effect | Bytes within each controller |
|---|---|
| Sound bars | Level at 0 |
| Sound flash and slider | Triggers 0..3 in input order |
| Sound shift | Trigger and level at 0..1, then at 2..3 |

The trigger formula and physical response are **open**.

### 9.4 Device query `C8 64`

Host sends `C8 64` on `0x02`, then reads `0x81` (Coldplate reads up to 64
bytes, 500 ms timeout, `dev/octo.rs:199-241`). The device answers 12 bytes.
Meaning of `C8` is **open**; the answer starts with the second byte, `64`
(`bulk.rs:113, 124-127`).

| Offset | Size | Meaning | From the dump (decoded) |
|---|---|---|---|
| 0 | 1 | `0x64` | `64` |
| 1 | 4 | serial, two halves | `27 10 00 01` |
| 5 | 2 | 1000, hardware (assumed) | `03 E8` |
| 7 | 2 | firmware | `03 FD` |
| 9 | 1 | active profile; that it is settings `0x65C` is **assumed** | `01` |
| 10 | 2 | zero; meaning **open** | `00 00` |

Answer for the dump: `64 27 10 00 01 03 E8 03 FD 01 00 00` (decoded; the
query was not part of the dump).

### 9.5 Screen lighting `0x0B`

The Windows software sends a packet for each LED controller record whose
effect is `18` AMBIENTpx. It computes the colours from the screen; the
packet holds only LED values. No checksum. **seen** (W) unless marked. See
[the run](../windows-guest.md#screen-lighting-on-the-virtual-octo).

| Offset | Size | Meaning |
|---|---|---|
| 0 | 1 | `0x0B` |
| 1 | 1 | LED controller record n (0..11) |
| 2 | 1 | the record's LED count |
| 3 | 1 | `00` |
| 4 + 4i | 4 | the record's LED i, counted from its first LED: `00`, green, red, blue |

- The run had records 0 and 1 with 15 LEDs and record 6 with 24. In all
  444,721 packets byte 3, byte 0 of each slot and the slots from the LED
  count to 89 were zero.
- Full-screen red, green and blue lit bytes 2, 1 and 3 of each slot.
- Each record got a packet about every 31 ms: the median gap was 31.2 to
  31.5 ms per record over 1 h 48 min. With three records the packets of a
  tick came in record order in 94,518 of 94,524 ticks.
- The first packet after choosing the effect held only zeros. It came 0.4
  to 0.7 s after the settings write.
- A settings write that changed record 6 to another effect stopped its
  packets 0.2 s later, without a closing packet. The other records'
  packets went on.
- Choosing AMBIENTpx wrote the record with effect `18`, flags 0, source
  `FFFF`, attenuation 10 and 15 and parameters 0. The speed curve ran
  0 → 100 with speeds 0 and 255. The brightness curve ran 0 → 100 with 0
  and 255. Colour 0 holds the panel's Background colour. The panel's other
  settings stay on the host (P:260).
- Strip brightness at `0x304`, 100 % to 50 % and back, left the packets
  unchanged.
- What the device does with these packets, with the Background colour and
  when the packets stop is **open**.

## 10. Identity numbers

| Number | Where | Dump |
|---|---|---|
| serial `AAAAA-BBBBB` | status `0x03..0x06`; query answer 1..4; USB string 3; Linux `HID_UNIQ` | 10000-00001 |
| hardware 1000 | status `0x07..0x08`; query answer 5..6 | 1000 |
| bcdDevice | device descriptor 12..13 | `0x0100` |
| firmware | status `0x0D..0x0E`; query answer 7..8 | 1021 |
| settings structure | settings `0x01..0x02` (assumed) | 2 |
| active profile | settings `0x65C`; query answer 9 | 1 |

Coldplate takes firmware 1 as the update mode and sends nothing below 1000
(`versions.rs:3-4`; evidence for 1 not given there, so assumed). The
simulator stays at 1021.

## 11. Bytes of unknown meaning

The simulator sends these as the dump has them.

| Report | Offset | Size | Dump | Note |
|---|---|---|---|---|
| status | `0x01` | 2 | `00 02` | constant in 4 reports |
| status | `0x09` | 4 | `00 01 00 65` | constant |
| status | `0x11` | 3 | `00 01 00` | constant |
| status | `0x20`, `0x33` | 1, 10 | 5.4 | live bytes. `0x31` follows sensor 1 |
| status | fan +12 bits 0, 1, 4..7 | bits | 0 | |
| status | `0x135` | 2 | `00 00` | |
| status | `0x139` | 2 | `00 00` | |
| status | `0x13D` | 4 | `00 00 00 00` | |
| status | `0x141` | 2 | `27 10` | |
| status | `0x143` | 2 | `27 10` | |
| status | `0x145` | 2 | `FF FF` | |
| settings | 6.7 | | | |
| names | `0x001` | 2 | `00 02` | |
| names | slot 25 | 24 | `00` × 24 | role unknown |
| save | bytes 1..8 | 8 | `00 00 00 02 00 00 00 00` | fixed |
| query answer | 10 | 2 | `00 00` | |
| sound `0x0A` | 14..16, 18..24, 26..48 | 33 | zero in the tone recordings | 9.3 |
| screen `0x0B` | 3, and byte 0 of each slot | 1, 1 × 90 | zero in every recorded packet | 9.5 |
| query | byte 0 | 1 | `C8` | |

## Checked

This page was checked against its sources on 2026-12-09.

- Section 3: P:105 has no test of the kernel driver's feature 2 save.
  R:b2 confirms the acknowledgement and checksum change.
- 6.3: the one-unit-low curve values rest on an assumption in P:550-553,
  and are marked so.
- `0x1C`: +1 per start comes from three reports.
- 1.2: Linux asks for the device qualifier ([hosts.md](hosts.md) #7a).
- 5.1: one torque in `status-01` does not follow from the words.
- Every dump value in sections 5, 6 and 8 decodes again from the fixture
  files and matches.
