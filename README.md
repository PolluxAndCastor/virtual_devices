![Virtual Devices](docs/devices.png)

# Simulate Aqua Computer USB devices

[![Python: 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue)](#quick-start)
[![simulator: standard library only](https://img.shields.io/badge/simulator-standard%20library%20only-008578)](#quick-start)
[![simulator tests](https://img.shields.io/github/actions/workflow/status/sknowledge1/virtual_devices/tests.yml?branch=main&label=simulator%20tests)](https://github.com/sknowledge1/virtual_devices/actions/workflows/tests.yml)

[![quick start: no hardware needed](https://img.shields.io/badge/quick%20start-no%20hardware%20needed-008578)](#quick-start)
[![quick start: no VM required](https://img.shields.io/badge/quick%20start-no%20VM%20required-success)](#quick-start)
[![replay: offline](https://img.shields.io/badge/replay-offline-008578)](#quick-start)

[![device profiles: 20](https://img.shields.io/badge/device%20profiles-20-blue)](#device-profiles)
[![recorded units: 11](https://img.shields.io/badge/recorded%20units-11-7952b3)](docs/coverage.md)
[![Coldplate: ecosystem](https://img.shields.io/badge/Coldplate-ecosystem-7952b3)](https://github.com/sknowledge1/Coldplate)
[![licence: GPL-3.0](https://img.shields.io/badge/licence-GPL--3.0-blue)](LICENSE)

Test [Coldplate](https://github.com/sknowledge1/Coldplate), Linux software for
fan and pump control, without touching the hardware that cools your PC.
Give a virtual machine (VM) one USB device or a whole cooling loop.
Simulate unplugging a pump, interrupting a save or cutting power to a controller.

Virtual Devices is an [independent community project](#independent).
Aqua Computer GmbH & Co. KG does not make or support it.

[Quick start](#quick-start) · [Device profiles](#device-profiles) · [Recording coverage](docs/coverage.md) · [Record your device](docs/recording.md) · [All docs](docs/README.md)

## Quick start

You need Linux, Git and **Python 3.11 or newer**. The simulator uses only
the standard library. After cloning, you can run this check offline without
a VM or USB devices.

```sh
git clone https://github.com/sknowledge1/virtual_devices.git
cd virtual_devices
python3 -m virtual_devices list
python3 -m virtual_devices check fixtures/octo-1020
```

`list` shows device keys, recordings and complete setups. The last command
replays a recording of an OCTO running firmware 1020. Look for
`fixtures/octo-1020: no difference` followed by a summary of the checks.

## Start a lab

> [!WARNING]
> **Connect virtual devices only to an isolated VM.** Never attach them to
> the host’s USB or pass real USB devices into the same guest. Coldplate on
> the host could switch to a virtual controller and leave a real pump
> without sensor input. Read the [safety guide](docs/safety.md) first.

From the repository root, start a virtual OCTO and QUADRO on the Linux host.

```sh
python3 -m virtual_devices serve octo quadro --usbredir 4000
```

Leave that terminal running. [Connect the QEMU guest](docs/lab.md#connecting)
to port **4000** for the OCTO and **4001** for the QUADRO. The simulator
prints the ports and control sockets and saves them in `local/lab/ready.json`.

In a second terminal at the repository root, inspect the QUADRO, then
disconnect it. The OCTO stays connected.

```sh
python3 -m virtual_devices ctl local/lab/02-quadro.sock state
python3 -m virtual_devices ctl local/lab/02-quadro.sock disconnect
```

Press **Ctrl+C** in the first terminal to stop the lab.
Try a [multi-device setup](docs/lab.md#reported-setups),
[simulate a fault](docs/lab.md#faults-and-power) or
[use USB/IP inside a Linux guest](docs/linux-guest.md#over-usbip).

## Device profiles

| Default behaviour | Devices |
| --- | --- |
| Fan and pump control in a simulated cooling loop | OCTO |
| Synthetic readings and settings | QUADRO, D5 NEXT, aquastream XT, aquaero 5, aquaero 6, high flow NEXT, farbwerk 360 |
| Synthetic readings only | aquastream ULTIMATE, high flow USB, mps flow 100, farbwerk USB, AMPINEL, LEAKSHIELD, poweradjust 3 |
| USB identification only | VISION, tubemeter, aquaero 4, aquaduct II/III, aquaduct IV/V |

The [OCTO model](docs/fidelity.md) combines USB data from firmware 1021
with [measurements of six fans and a D5 pump](docs/control.md#fans-and-pump).
You can also replay [recorded units](docs/models.md#recorded-devices).
For example, `vision` provides identification only, while `vision:1018`
replays recorded status reports. See [models and limits](docs/models.md)
for the evidence behind each profile.

## Contribute

**Have a device?** Check [which recordings would help](docs/coverage.md#what-would-help).
Keep your current wiring, settings and firmware.

- On Linux, the [read-only recorder](docs/recording.md) takes about two minutes
  per device with `python3 -m recorder --no-vm`. The full run (`python3 -m recorder`)
  also captures pages from the Windows software in a separate VM.
  Allow [45 GB of disk space](docs/recording.md#what-it-needs) and one to three hours.
- On Linux or Windows, the [Coldplate Device Collector](https://github.com/sknowledge1/Coldplate/blob/main/collect_devices/README.md)
  (0.6.0 or newer) needs no Python or VM. On Linux, optional tests change and
  restore settings only with your approval for that device.

**Working on code?** Each model lives in [devices/](devices/).
Run `python3 -m unittest` for the offline suite. See the
[contribution guide](CONTRIBUTING.md) and
[how to check against Coldplate](docs/lab.md#compare-with-coldplate).

## Get help

Ask questions and report simulator bugs in
[GitHub Issues](https://github.com/sknowledge1/virtual_devices/issues).
If you hold rights to material that shouldn’t be here, open an issue there
and we’ll address it promptly.

## Independent

Virtual Devices and Coldplate are independent community projects. Neither is
made, endorsed, sponsored or supported by Aqua Computer GmbH & Co. KG.

[GNU General Public License v3.0](LICENSE)
