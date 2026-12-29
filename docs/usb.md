# Hosts and transports

What Linux, Coldplate and the Windows software ask of an OCTO, and how usbredir and USB/IP
carry it. For anyone who changes a transport or traces why a host fails.
[OCTO fidelity](fidelity.md#evidence-and-sources) explains the evidence marks and source codes.

## What reaches the simulator

**Decoded** from Linux and QEMU source, read on 9 Dec 2026.

| Request | USB/IP, Linux `vhci-hcd` | usbredir, QEMU |
|---|---|---|
| Port reset | Never sent | A `reset` packet, no reply |
| SET_ADDRESS | Never sent | Never sent |
| Configuration and alternate setting | Ordinary control requests | Packet types of their own |
| Status report | One request of 327 bytes | Pushed in pieces of 64. QEMU joins them until one is shorter, so the order must hold |
| Bulk read | One request each | One request each. QEMU may join several into a longer one |
| Request given up | `CMD_UNLINK` | `cancel_data_packet` |
| Stall | `EPIPE` | Status 4 |

Only one host has the device at a time, as on a real bus (**assumed**). The bus ID `99-1`, bus 99
and device 1 are made up. USB/IP is protocol 1.1.1. No zero-length packet follows a multiple of 64
bytes, as no OCTO transfer is one. What the OCTO would do is **open**.

## usbredir

The simulator is the usb-host side, a plain TCP server that needs no root. It is written from the
[protocol document](https://gitlab.freedesktop.org/spice/usbredir/-/blob/main/docs/usb-redirection-protocol.md),
version 0.7, and copies no code. usbredir's libraries are LGPL-2.1-or-later, its `usbredirect` tool
GPL-2.0-or-later, QEMU's `hw/usb/redirect.c` is MIT. The document itself carries no licence notice.

Where the document is unclear, `usbredirhost.c` (commit f4406c50) and QEMU's `redirect.c` (master
7223ad1c, the same logic as 11.1.3) decide. These points are **decoded** from them:

- `usbredirhost` sends `interface_info` before `ep_info`, the document says the reverse. QEMU takes both.
- On an xHCI port QEMU refuses a device without capabilities 4, 5 and 6. The simulator announces
  `0xFE`, all but bulk streams. Without them `ep_info` stays 160 bytes.
- `ep_info` gives endpoint 0 a packet size of 0. 64 also worked (**seen**).
- After a reset the configuration and alternate settings stay, as Linux puts them back. Setting
  configuration 1 again then answers without new info packets. A reset with no transfer since the last does nothing.
- QEMU starts and stops the status stream with ID 0. It answers later pieces by endpoint, not by ID.
- A cancelled request that is still pending is answered with status 1, any other not at all.
- A control request left hanging ends after 5 s with status 5.
- After `device_disconnect` the device may come back only once QEMU has acknowledged it. The guest
  saw it 0.4 s later (**measured**).
- QEMU sends `filter_reject` when its `filter=` rules, the capabilities, the speed or `ep_info` do not suit it. The simulator then stays idle.
- QEMU stalls a control transfer above 4096 bytes itself. A VM started paused says hello only when it runs.
- QEMU drops status pieces above 2000 waiting ones. `usbredirhost` drops them above 800 in its own
  queue, and so does the simulator, so a slow guest never blocks the device.

The fault `halt` differs on purpose. `usbredirhost` would clear a stall on the status endpoint
itself. The simulator shows it to the guest until CLEAR_FEATURE, as QEMU's passthrough would.

### QEMU and libvirt

```sh
-device qemu-xhci,id=lab \
-chardev socket,id=first,host=127.0.0.1,port=4000,reconnect-ms=1000 \
-device usb-redir,chardev=first,bus=lab.0
```

With `reconnect-ms` (QEMU 9.2 or newer) the simulator may start after the VM and may restart: the
guest sees the device leave and return. Without it QEMU connects once and does not start while
nothing listens (**measured**). QEMU 10.2 removed the older `reconnect`. `debug=4` on `usb-redir` logs each packet, `pcap=FILE` records them.

```xml
<controller type='usb' model='qemu-xhci'/>
<redirdev bus='usb' type='tcp'>
  <source mode='connect' host='127.0.0.1' service='4000'>
    <reconnect enabled='yes' timeout='1'/>
  </source>
</redirdev>
```

libvirt 12.6.0 turns this into the QEMU options above (**measured**), though its documentation names
`<reconnect>` only for other devices. Not tested: a whole session VM, a system libvirt under SELinux,
a Unix socket, QEMU as the listener, and OVMF's own enumeration.

## Linux

Order at plug-in, **seen** over usbredir with Linux 7.3.6 and QEMU 11.1.3 on 9 Dec 2026, after the
firmware SeaBIOS had read the device and configuration descriptors:

1. device descriptor, 64 then 18 bytes, with resets around it;
2. BOS, 5 then 33 bytes;
3. device qualifier three times, each stalled;
4. configuration, 9 then 65 bytes;
5. strings 0, 2, 1, 3;
6. SET_CONFIGURATION 1, strings 4, 2, 5, 3;
7. SET_IDLE, the 60-byte report descriptor, then status reports.

String 3 becomes `HID_UNIQ`, by which Coldplate tells devices apart. No driver takes interface 0.
Without `aquacomputer_d5next`, `hid-generic` binds and reports flow only while a program has the
hidraw node open. From kernel source (**reported**):

| Case | What Linux does |
|---|---|
| No status for 2 s | `aquacomputer_d5next` answers readings with `ENODATA` |
| Status shorter than 226 bytes | The driver ignores it |
| Status endpoint stalls | CLEAR_FEATURE, then again. If that fails, a port reset |
| Status endpoint fails otherwise | Retries after 13, 26, 52 ms and so on, a port reset after 1 s |
| Control request unanswered for 5 s | `ETIMEDOUT`, and `CMD_UNLINK` over USB/IP |
| Control request stalls | `EPIPE` |
| A write to `pwmN` | Reads the settings, writes them, then sends the save as feature report 2 at once. If that stalls, the write fails although the settings are in |

## Coldplate

From Coldplate's code of December 2026 (**decoded**). Its limits a simulated OCTO has to meet:

| What | Limit |
|---|---|
| Status report | Every 2.5 s before it opens the device, every 5 s after. ID 1, 327 bytes, firmware 1000 or higher, same serial. Three bad ones in a row stop it |
| Bulk packet, query answer | 500 ms. The answer has 12 bytes and starts with `64` |
| Control request | 5 s. One refused is sent once more after 200 ms, a save or a timeout never |
| Settings, names | Exact length, ID, checksum, structure 2. A read 200 ms after a write must match every byte |
| `0x0F` after a save | The saved checksum within 5 s, else a warning |
| Overrides | Echoed in the status, else sent again with each report. None below firmware 1017 |

It sends software sensors with each status report, reads settings and names every 5 s, and saves
3.8 s after the last write, a write still unsaved at once when the computer sleeps or the service stops. Before a profile switch it sends the query, as the Windows software does.

## Windows

Windows 11, **seen** over usbredir (W), the same after a reboot of the guest except as noted:

1. device descriptor, 64 then 18 bytes;
2. configuration 255, BOS 255 (at a boot 5, then 33);
3. the MS OS 2.0 set: `C0 07`, index 7, 178 bytes;
4. strings 3, 0, 2, then the device qualifier, which stalls as on a real OCTO;
5. SET_CONFIGURATION 1, strings 2 and 5, each 4 bytes first, then whole;
6. GET_STATUS, SET_IDLE 0, the report descriptor with length 124.

It asked for no string `0xEE`, as the BOS has an MS OS 2.0 set. That set binds WinUSB to interface 0
without a driver file of the Windows software. Without it, the software could not reach the bulk
endpoints (**assumed**). Interface 1 gets the HID driver, which reads features with the length of
the longest one, 1631. The serial is the device's instance ID. After three failures in the first
steps Windows shows "Unknown Device". If the BOS head can be read but not the whole, enumeration fails. An
invalid serial is dropped for an ID made from the port (all **reported** by Microsoft). A stalled SET_IDLE is ignored, a stalled
`0x83` reset and read again, and a late bulk answer waited for (**assumed**). QEMU logs every failed transfer,
stalls too, as -121 and leaves old data in its buffer.

## The Windows software

**Seen** with version X.96 on Windows 11 Enterprise build 26300, 12 Dec 2026, on the virtual OCTO.

- The installer needs a connected device, the .NET 10 desktop and the Visual C++ 2015-2022 runtime.
- Installing, starting its service and rebooting wrote nothing. The service alone only read status
  reports: no bulk packet and no query in 18 minutes, with no software sensor or override set up. An
  earlier run saw an override packet at its start (P). Which holds when is **open**.
- Opening the window reads settings and names once each.
- One change of fan 8 also rewrote the chart speed of all five followers of fan 3, 2000 to 1400
  rpm, and lowered two curve points of fan 3 by 0.01 %: `0x14F` 38.23 to 38.22 and `0x155` 80.74
  to 80.73. A float round trip may explain it (**assumed**). Whether further edits lower them
  more is **open**. The save came 3.85 s later.
- Flow edits also changed the pulses per litre from 169 to 167.
- A name is written in Latin-1, `ü` as `FC`, and no save follows it. How a 24-byte name shows is **open**.
- With every write stalling it sent the settings 97 times about 11 ms apart, then the save 43 times. It
  showed no error, kept the new value on screen and did not resend once writes were taken again.
- With no status for 25 s it kept the last values, without a warning, and went on afterwards.

### Physical and virtual OCTO

On 12 Dec 2026 the same Windows image ran with each device in a separate guest. A bridge passed the
physical OCTO's reads and handled resets and configuration itself. It blocked all writes but one
exact names report. No other write was attempted.

| Action | Matching control transfers |
|---|---:|
| Attach and open the window | 30 |
| Disconnect and reconnect in the guest, which reads the names twice | 31 |
| Rename fan 8 | 31 |

Requests, status, lengths and payloads agreed (**measured**), after masking the serial. Some string
requests came in another order. The physical name was then restored, and settings and names matched
the original bytes. QEMU kept only the first 256 bytes of each status report. The comparison covers
identity, saved checksum, unused sensors, software values and units, flow and output 8. The rest of
the report, clocks, temperatures and electrical readings were not compared. Physical resets, power
loss, suspend, automatic profile writes, lighting and faults stay **open**.

### Sound and screen packets

These runs measure what Windows sends. What LEDs do with it is **open**. The packet layouts are in
Coldplate's [protocol notes](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/octo-protocol.md#sound-selector-0x0a).

- **Sound bars, 12 Dec 2026.** Tones of three seconds, left, right or both, at 125, 500, 1000, 2000 and 8000 Hz. With
  one source 96 of 192 packets carried a signal, with six controllers 840 of 974. All 1166 checksums were right.
  Bytes 1 and 5 followed left and right, 25 the combined volume. In bytes 1, 5, 9, 13, 17 and 25 a left
  tone of 125 Hz gave `E1 00 D6 00 00 BF`, 1000 Hz on both `E1 E1 00 EC EC E1`. The other 42 data bytes stayed zero.
- **Flash, slider and shift, 13 Dec 2026.** Three controllers at once. For a steady left tone the first
  twelve data bytes were `ff000000 000000ff 0000ffe1`. With the inputs reversed on the slider, all 889
  packets had its four bytes reversed. With a steady low tone the trigger cleared while the level
  stayed at 214.
- **Screen, 12 Dec 2026.** 1 h 48 min with records 0 and 1 at 15 LEDs and record 6 at 24 gave 444,721
  packets. The median gap per record was 31.2 to 31.5 ms, and 94,518 of 94,524 rounds came in record
  order. The first packet, all zeros, came 0.4 to 0.7 s after the settings write. Another effect
  stopped them 0.2 s after its write. AMBIENTpx is written as effect `18` with no flags or
  source, attenuation 10 and 15, zero parameters and curves from 0 to 100. The simulator took all of them.
