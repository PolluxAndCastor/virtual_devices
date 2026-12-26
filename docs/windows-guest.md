# The virtual OCTO under Windows

This page shows how to give the virtual OCTO to a Windows guest, and what the Windows software did with it.
It is for anyone who tests a host program against the simulator or compares the simulator with a physical OCTO.

## Contents

- [A Windows guest](#a-windows-guest)
- [A Windows VM under libvirt](#a-windows-vm-under-libvirt)
- [The recorded run](#the-recorded-run)
- [Enumeration](#enumeration)
- [The Windows software](#the-windows-software)
- [Its writes](#its-writes)
- [Faults](#faults)
- [Physical and virtual OCTO](#physical-and-virtual-octo)
- [Sound bars on the virtual OCTO](#sound-bars-on-the-virtual-octo)
- [Independent sound inputs](#independent-sound-inputs)
- [Screen lighting on the virtual OCTO](#screen-lighting-on-the-virtual-octo)

## A Windows guest

`vm/windows_guest.py` installs Windows 11 unattended and runs it as the user.
It needs no root and no libvirt. It gives the guest a software TPM and Secure Boot where
`swtpm` and that UEFI firmware are installed, and works without them.
Its files live in `local/win/`.
They are Microsoft's evaluation ISO and, in `payload/`, these installers:

- `OpenSSH-Win64.msi`
- `dotnet10-desktop.exe`
- `vc_redist.x64.exe`
- the Windows software's installer

Setup also installs `dotnet7-desktop.exe` and `dotnet8-desktop.exe` when supplied.
Older versions of the Windows software need one of them. The recorder adds both before each setup.
The unattended setup files contain the guest password, so keep the directory private.
Start the simulator with a usbredir port first ([Getting started](getting-started.md)).

```sh
python3 vm/windows_guest.py prepare --wait        # once, about 15 minutes
python3 vm/windows_guest.py start
python3 vm/windows_guest.py attach --port 4000 --pcap local/win/run.pcap
python3 vm/windows_guest.py shot local/win/screen.png
python3 vm/windows_guest.py click 103 391
python3 vm/windows_guest.py ssh -- 'Get-PnpDevice -PresentOnly'
python3 vm/windows_guest.py stop                  # unplugs the OCTO first
```

- `job` runs a script on the desktop.
- `ssh` runs in a background session.
- `detach` releases the connection.
- The next `attach` uses the last port unless given a new one.
- `snapshot` and `revert` keep the stopped guest's disk, TPM and UEFI state together.

`vm/usbpcap.py` reads a capture.
`summary` summarises it and `list` lists its transfers.
`writes` extracts submitted reports and bulk writes with their completion status.

## A Windows VM under libvirt

Give the VM a USB 3 controller and a redirected device that connects to the usbredir port:

```xml
<controller type='usb' model='qemu-xhci'/>
<redirdev bus='usb' type='tcp'>
  <source mode='connect' host='127.0.0.1' service='4000'>
    <reconnect enabled='yes' timeout='1'/>
  </source>
</redirdev>
```

Windows binds WinUSB to interface 0 from the device's MS OS 2.0 descriptors, and its HID driver to interface 1.
With `<reconnect>`, QEMU tries the port every second.
The simulator may then start before or after the VM, and may restart; the guest sees a new device each time.
Without it, QEMU connects once.
The VM then does not start while nothing listens.
A restarted simulator stays unseen until the VM restarts.
[libvirt XML](spec/usbredir.md#libvirt-xml) in the usbredir notes has the details.

## The recorded run

The run took place on 12 December 2026 in `vm/windows_guest.py`.
The guest ran Windows 11 Enterprise evaluation, build 26300, with the Windows software version X.96.
The virtual OCTO came over usbredir, recorded with QEMU's `pcap=`.
The next four sections cover the simulator.
The [paired runs](#physical-and-virtual-octo) compare it with a physical OCTO.

## Enumeration

Windows read, in this order:

1. the device descriptor (64, then 18 bytes);
2. the configuration (255) and the BOS (255);
3. the MS OS 2.0 set (vendor request 7, index 7, 178 bytes);
4. strings 3, 0 and 2, then the device qualifier;
5. SET_CONFIGURATION 1;
6. strings 2 and 5, each 4 bytes first, then whole;
7. GET_STATUS, then SET_IDLE 0 on interface 1;
8. the HID report descriptor with wLength 124.

- It asked for no string `0xEE`: with an MS OS 2.0 set in the BOS,
  Windows skips the MS OS 1.0 request.
- The device qualifier stalled, as on the real OCTO. Windows carried on.
- Interface 0 got `winusb.inf` through the compatible ID
  `USB\MS_COMP_WINUSB`, with `DeviceInterfaceGUIDs`
  `{99c4bbb0-e925-4397-afee-981cd0702166}`. Interface 1 got the HID class
  driver, as "HID-compliant vendor-defined device". The composite device's
  instance ID is the serial, `10000-00001`.
- After a reboot of the guest the same sequence came again.
  During the boot the first read of the BOS was short: 5, then 33 bytes.

QEMU logs every failed transfer, a stall too, as -121 and leaves the old
buffer in its data.

## The Windows software

- Its installer needs a connected device. It found the virtual OCTO and
  showed it with its serial. It needs the .NET 10 desktop runtime and the
  Visual C++ 2015-2022 runtime; without the second the window opens a
  browser to download it.
- Installing, starting its service and rebooting wrote nothing to the
  device: settings and names stayed equal to the dump, byte for byte.
- Its service only read the status reports, once a second. It sent no
  bulk packet in 18 minutes: no software sensors (none were set up), no
  overrides, no query `C8 64`.
- Opening the window read settings and names once each. It asked for the
  names report (`0x08`, 1013 bytes) with wLength 1631.
- The window showed the dump's values: water 33.4 °C, fans 1, 3 and 5,
  and the pump at about 880 rpm.
  It showed sensors 2 to 4 and the flow as not connected. Fan 1 showed "Use settings of Fan 3", as in the dump.

## Its writes

Fan 8 set from 0 to 37 % in the window gave one settings write.
The save report `02 00 00 00 02 00 00 00 00 34 C6` followed 3.85 s later.
The write changed more than fan 8:

| Offset | Before | After | What |
|---|---|---|---|
| `0x2AE` | `00 00` | `0E 74` | fan 8 preset, 37.00 % |
| `0x19`, `0x22`, `0x34`, `0x3D`, `0x46` | `07 D0` | `05 78` | chart speed of fans 1, 2, 4, 5 and 6: 2000 to 1400 rpm |
| `0x14F` | `0E EF` | `0E EE` | fan 3 curve point 12 power: 38.23 to 38.22 % |
| `0x155` | `1F 8A` | `1F 89` | fan 3 curve point 15 power: 80.74 to 80.73 % |
| `0x65D` | | | checksum |

- Fans 1, 2, 4, 5 and 6 follow fan 3, whose chart speed is 1400 rpm. The
  window shows a follower with its leader's chart speed and writes it back
  with any change.
- The two fan 3 points fell by 0.01 percentage points in this write.
  A floating-point round trip could explain the change (`wire.md` 6.3).
  Whether successive edits lower them further is open.
- Renaming fan 8 to "Lüfter 8" wrote the names report with `ü` as the
  single byte `FC` (Latin-1). No save report followed the names write.

## Faults

The capture contains 143 completed writes. Three succeeded: the settings
report, save and names report above. The other 140 failed during the
stall test. All 143 submitted reports have valid checksums. A valid
checksum does not show whether the device accepted the write.

| Fault | What the Windows software did |
|---|---|
| Every write stalls | Sent the settings write 97 times about 11 ms apart, then the save 43 times. Showed no error. The field kept the new value while the device kept the old. When the device took writes again, it did not resend. |
| No status reports for 25 s | Kept the last values on screen, showed no warning, and went on when reports came back. |

## Physical and virtual OCTO

On 12 December 2026 the same Windows image ran in separate disposable
guests, one device at a time. A USB bridge passed descriptor reads,
SET_IDLE, HID reads and interrupt traffic to firmware 1021. It handled
bus resets and configuration locally. During the edit it allowed only
one exact names report. It blocked all other writes. No unapproved
write was attempted.

| Action | Matching completed control transfers | HID traffic |
|---|---:|---|
| Attach and open the window | 30 | Read settings and names |
| Disconnect and reconnect in the guest | 31 | Read settings and names, then names again |
| Open Fans and rename Fan 8 to Air 8 | 31 | Read both reports and write the same 1013 name bytes |

The **measured** physical and virtual results agree on setup packets,
completion status, lengths and payloads.
The comparison first checks the serial against each device's status and masks the serial string. Some string requests
came in a different order. The HID sequence agreed. Both stalled the
device qualifier. Settings took about 55 ms and names about 35 ms to read.
Both returned 1013 name bytes for a request of 1631.

The physical name was read back, restored and saved. Both settings and
names matched the original bytes after the host regained control.
The guest sent no save for the name. A Windows settings edit can also
change other outputs, so the settings edit above ran on the simulator only.

QEMU kept the first 256 bytes of each 327-byte interrupt report. The
comparison covers identity, saved checksum, unused sensors, software
values and units, flow and output 8. It does not compare the missing tail
or require identical clocks, temperatures or electrical readings.
The separate physical controller recordings use complete reports.
See [offline replay](../bench/README.md#offline-replay).

Physical bus resets, power loss, suspend, automatic profile rewrites,
lighting and fault behaviour remain open.

## Sound bars on the virtual OCTO

The Windows guest played 48 kHz stereo PCM into a virtual sound device.
Each tone lasted three seconds, first on the left, then on the right
at 125, 500, 2000 and 8000 Hz. Both channels then played 1000 Hz,
followed by silence. The host speakers were disconnected from the guest.

With only left volume selected, 96 of 192 packets contained a signal.
Only byte 1 changed. With sources on controllers 1–5 and 7, 840 of 974
packets contained a signal. All 1166 packets passed the CRC check.
During playback the median interval in the second run was 32.1 ms.
The first byte after the selector is byte 1.

| Tone | Byte 1 | 5 | 9 | 13 | 17 | 25 |
|---|---|---|---|---|---|---|
| 125 Hz left | E1 | 00 | D6 | 00 | 00 | BF |
| 125 Hz right | 00 | E1 | D6 | 00 | 00 | BF |
| 1000 Hz stereo | E1 | E1 | 00 | EC | EC | E1 |
| Silence | 00 | 00 | 00 | 00 | 00 | 00 |

These are the most frequent values in each interval. The other 42
payload bytes stayed zero. Byte 25 tracked combined volume on the first
controller of strip 2. This measures the Windows sender only. The
simulator exposes the last valid payload as `last-sound` in `ctl state`.
The physical response is **open**.

## Independent sound inputs

On 13 December 2026 a Windows guest played 125 Hz, 600 Hz and 2.5 kHz
tones with three controllers active. Sound flash followed left volume,
right volume, Low and High. Sound slider followed the reverse order.
Sound shift followed right and left. For a steady left tone the first
twelve data bytes were `ff000000 000000ff 0000ffe1` (**seen**, W).

A second run used mixed volume, Low, Mid and High on Flash, the reverse
on Slider and Low and Mid on Shift. Every one of 889 packets had the
second group of four bytes in reverse order. Shift's trigger bytes
matched Flash's Low and Mid throughout. A band triggered briefly at tone
edges. With a steady low tone the trigger cleared while the level stayed
at 214. Volume triggers changed with gain.

After a change from Flash to Shift the panel showed sources 1 and 3.
The hidden sources kept sending until a new choice replaced them.
Source choices sent no settings writes. The simulator keeps all 48 bytes.

## Screen lighting on the virtual OCTO

On 12 December 2026 the Windows guest showed full-screen test colours at
1920 × 1080. AMBIENTpx ran on LED controller records 0 and 1, with 15
LEDs each, and on record 6, with 24. A log of the simulator's bulk OUT
calls kept every packet whole. In 1 h 48 min it held 444,721 screen
packets of 364 bytes and one override packet. `wire.md` 9.5 gives the
layout and timing.

QEMU's capture kept the first 256 bytes of each packet.
It logged no completion for 26 of them. `vm/usbpcap.py` pairs the other 444,695 with
their payloads. It cannot export a whole screen packet from such a
capture.

Fed to the simulator in order, all 444,722 packets were acknowledged.
It counted 444,721 as `screen` and refused none. The simulator exposes
the last valid packet of each record as `last-screen` in `ctl state`.
What a physical strip shows is **open**.
