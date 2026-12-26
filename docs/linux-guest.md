# A Linux guest

This page shows how to give the virtual OCTO to a throwaway Fedora guest, over usbredir or USB/IP.

`vm/linux_guest.py` runs the guest as the user, without root or libvirt.
Its files live in `local/vm/`.
The guest never gets the real OCTO: no USB device of the host is passed to it.

To run the Coldplate window against the service in this guest, see [Coldplate window on the virtual OCTO](linux-window.md).
It checks real GUI edits and compares Windows recordings.

## Requirements

| Need | For |
|---|---|
| Linux with KVM | the guest |
| `qemu-system-x86_64` and `qemu-img` | running the guest and its disk overlays |
| `xorriso` | the cloud-init and file ISOs |
| `ssh-keygen` and `ssh` | the guest's key and `ssh` command |
| Fedora 45 Cloud Base Generic image in `local/vm/` | the base disk; `prepare` names the file it expects |
| An extracted Coldplate AppImage in `local/vm/coldplate/` | `coldplatectl` at `/opt/coldplate/coldplatectl` in the guest |

`prepare` upgrades the kernel and installs `usbutils`, `usbip`, `lm_sensors`, `kernel-modules`, `kernel-modules-extra`, `python3` and `hidapi`.

## Over usbredir

Start the simulator with `--usbredir 4000` ([Getting started](getting-started.md)), then:

```sh
python3 vm/linux_guest.py prepare             # once
python3 vm/linux_guest.py start --redir 4000  # the guest gets the OCTO over usbredir
python3 vm/linux_guest.py ssh -- lsusb -v -d 0c70:f011
python3 vm/linux_guest.py ssh -- /opt/coldplate/coldplatectl status
python3 vm/linux_guest.py stop
```

## Over USB/IP

Start the simulator with `--usbip 3300`.
Start the guest with `--usbip` and attach inside it:

```sh
python3 vm/linux_guest.py ssh -- usbip --tcp-port 3300 attach -r 10.0.2.2 -b 99-1
python3 vm/linux_guest.py ssh -- usbip detach -p 0
```

Attach only inside the guest, never on the host ([Safety](safety.md)).
