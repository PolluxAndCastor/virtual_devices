# Guests

Throwaway virtual machines that meet the virtual OCTO, run as your user without root or
libvirt. No USB device of the host is passed to them. Keep it so ([Safety](safety.md)), and start
[the simulator](running.md) first. Each script prints its commands with `--help`.

## Linux

`vm/linux_guest.py` runs Fedora 45 from `local/vm/` and needs KVM, `qemu-system-x86_64`, `qemu-img`, `xorriso`,
`ssh` and `ssh-keygen`. Put the Fedora Cloud Base Generic image there, `prepare` names the file. For
`coldplatectl`, extract a Coldplate AppImage to `local/vm/coldplate/`.

```sh
python3 vm/linux_guest.py prepare             # once
python3 vm/linux_guest.py start --redir 4000
python3 vm/linux_guest.py ssh -- /opt/coldplate/coldplatectl status
python3 vm/linux_guest.py stop
```

### Over USB/IP

Serve with `--usbip 3241`, start the guest with `--usbip`, and attach **inside the guest, never on the host**:

```sh
python3 vm/linux_guest.py ssh -- usbip --tcp-port 3241 attach -r 10.0.2.2 -b 99-1
python3 vm/linux_guest.py ssh -- usbip detach -p 0
```

## Windows

`vm/windows_guest.py` installs Windows 11 unattended into `local/win/`, with a software TPM and
Secure Boot where `swtpm` and that firmware are installed. Put Microsoft's evaluation ISO there, and in `payload/`
`OpenSSH-Win64.msi`, `dotnet10-desktop.exe`, `vc_redist.x64.exe` and the Windows software's installer.
Older versions of that software need `dotnet7-desktop.exe` or `dotnet8-desktop.exe`. The setup files hold the guest's password:
keep the folder private.

```sh
python3 vm/windows_guest.py prepare --wait        # once, about 15 minutes
python3 vm/windows_guest.py start
python3 vm/windows_guest.py attach --port 4000 --pcap local/win/run.pcap
python3 vm/windows_guest.py shot local/win/screen.png
python3 vm/windows_guest.py stop
```

`job` runs a script on the desktop, `ssh` in a background session. `snapshot` and `revert` keep
the disk, TPM and UEFI state of the stopped guest together. `vm/usbpcap.py` reads a capture. QEMU keeps only 256 bytes
of a bulk or interrupt packet, so whole status reports and screen packets are not in it.

[Hosts and transports](usb.md#the-windows-software) has what the Windows software did.

## Coldplate's window

`python3 -m vm.window ../Coldplate/target/debug` drives the real window against the virtual OCTO and
checks what reaches the device. It needs the Linux guest, Bubblewrap, Xvfb, xdotool, ImageMagick with
`import`, desktop fonts, and a build made in the Coldplate checkout with
`tools/dev cargo build --locked -p coldplate-ui -p coldplate-engine`.

The window runs in a sandbox without host USB, network, session bus or user files. A socket
carries its requests to the Coldplate service in the guest, and only the guest has the virtual OCTO.

The run edits the name, controller, preset, temperature offset, flow correction, brightness, an alarm limit and the profile, and
reverses each. Every step needs the exact report, its read-back before the save, the exact save and the matching flash.
After a power cut the service must read the saved reports without writing. At the end a refused write and a corrupted
read-back must each show a warning: look for both in the screenshots. Restart and error behaviour is **modelled** and
says nothing about real flash.

With `--windows DIR` it also compares four edits with Coldplate's private recordings of the Windows software X.96. That
one changes [seven more values](usb.md#the-windows-software) and the pulses per litre, which Coldplate must leave alone.

Clicks use positions in the English 1400 × 960 window, `--design dark` checks the other theme. If the layout changed, look at the
last screenshot before you adapt them. Results stay in a folder of their own in `local/vm/`.

## Comparing guest edits

`python3 -m vm.comparison` compares one edit made in the Windows software with the same edit in Coldplate, offline
from QEMU captures.

| Argument | Edit, from the 1021 dump |
|---|---|
| `preset` | Fan 8 from 0 to 37 % |
| `offset` | Sensor 1 offset from 0 to −0.50 K |
| `correction` | Flow correction from 0 to −0.50 % |

1. Start each recording with a fresh virtual OCTO. Record from attachment through the save, with one edit and
   nothing after it. Make two per side.
2. Compare them:

```sh
python3 -m vm.comparison preset --windows local/win-a.pcap local/win-b.pcap \
  --coldplate local/linux-a.pcap local/linux-b.pcap > local/candidate.json
```

The output lists each byte that differs, with offsets from the report ID at 0. Exit 0 means passed, 1 a
difference to review, 2 no comparison. `--expect FILE` checks against a result you reviewed. It cannot excuse a
wrong target, an extra Coldplate edit, a missing read-back or a save at the wrong time: 3700 to 4100 ms after the edit on
Windows, 3700 to 4800 ms on Linux. These limits hold for a single idle edit. Power loss in this tool is **modelled**,
the real one is **open**. Captures stay in `local/`.
