# Getting started

This page shows how to run the virtual OCTO and what each `serve` option does.

## Why it exists

Coldplate needs an OCTO to test against. The real one drives a pump, so tests must not change it.
The virtual OCTO takes any write. It runs the firmware's control rules on a modelled set of fans, a pump and a water temperature.
It reaches a VM over QEMU's usbredir, or over USB/IP attached inside the guest.
Hosts in the VM need no change: the Linux kernel driver `aquacomputer_d5next`, `coldplatectl` and the Windows software.

Read [Safety](safety.md) before the first run.

## Requirements

Python 3.11 or newer, standard library only.

## Serve

```sh
python3 -m virtual_octo serve --usbredir 4000 --usbip 3300 \
    --control local/octo.sock --state local/octo-flash.json
```

| Option | Does |
|---|---|
| `--usbredir PORT` | usbredir server for QEMU (0: any free port) |
| `--usbip PORT` | USB/IP server; bus ID `99-1`. Without either option: USB/IP on 3241 |
| `--control PATH` | Unix socket for `ctl` |
| `--state FILE` | flash file: settings, names, start count. Read at the start if it exists; stored at each save and at exit |
| `--settings FILE`, `--names FILE` | reports to start from instead of the dump |
| `--fault NAME[=VALUE]` | a fault from the start (see [faults](control.md#faults)) |
| `--serial AAAAA-BBBBB`, `--firmware N` | identity it reports |
| `--interval SECONDS` | seconds between reports, default 1.010 |
| `--unpaced` | skip normal USB and HID reply delays for synthetic tests |
| `--ready FILE` | gets the ports once every server listens |

Missing folders for `--control` and `--state` are made.
A bad option or fault value stops the start with a message.

## Network

Every server binds 127.0.0.1.
A QEMU guest with user networking reaches it as 10.0.2.2.

## One host at a time

Only one host has the device at a time, as with a real OCTO.
While a usbredir guest has it, USB/IP lists nothing and refuses an import.
While a USB/IP importer has it, a usbredir guest waits and plugs in when the importer detaches.

## Stop

Stop it with SIGINT or SIGTERM, or with `ctl quit`.
Either counts as a power cut: unsaved settings are lost, as on the device.

## Next

- [Control and faults](control.md): change the simulated world while it runs.
- [A Linux guest](linux-guest.md) or [a Windows guest](windows-guest.md): give it to a VM.
