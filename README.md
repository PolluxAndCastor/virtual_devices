# virtual_devices

Test [Coldplate](https://github.com/sknowledge1/Coldplate) with one virtual Aqua Computer
device or a whole cooling loop. Mix models, add a second controller, interrupt a save
or reconnect one device while the others keep running.

> [!IMPORTANT]
> **[Independent](#independent) and community-made:** not made or
> supported by Aqua Computer GmbH & Co. KG.

**[Recording coverage and what would help](docs/coverage.md)** · [Record your device](docs/recording.md)

![Virtual Devices with its stacked flow window logo](docs/devices.png)

| Category | Virtual device profiles |
|---|---|
| Controllers | OCTO, QUADRO, farbwerk USB, farbwerk 360, poweradjust 3 |
| Pumps and monitoring | D5 NEXT, aquastream ULTIMATE, aquastream XT, LEAKSHIELD, AMPINEL |
| Sensors and displays | high flow NEXT, high flow USB, mps flow 100, VISION, tubemeter |
| Controllers and radiators | aquaero 4, aquaero 5, aquaero 6, aquaduct II/III, aquaduct IV/V |

The [OCTO model](docs/fidelity.md) uses recorded USB
data from firmware 1021 and a simulated cooling loop with
[six measured fans and a D5 pump](docs/control.md#fans-and-pump). Fourteen other profiles
produce synthetic readings. VISION, tubemeter, aquaero 4 and the two aquaduct
profiles support identification only. See [models and limits](docs/models.md)
for the settings and commands each model accepts.

**Serve devices only to a virtual machine.** Keep real USB hardware out of the guest.
Never attach a simulator to the host. Read [Safety](docs/safety.md) first.

## Start a lab

Use Python 3.11 or newer on Linux. The simulator uses the standard library.

```sh
python3 -m virtual_devices list
python3 -m virtual_devices serve octo quadro quadro:1028 d5next --usbredir 4000
```

Connect the guest to ports 4000 through 4003. Each device has its own serial,
saved settings and control socket. In another terminal, unplug just the first
QUADRO or fail its next settings write.

```sh
python3 -m virtual_devices ctl local/lab/02-quadro.sock state
python3 -m virtual_devices ctl local/lab/02-quadro.sock disconnect
python3 -m virtual_devices ctl local/lab/02-quadro.sock fault stall targets=write-settings count=1
```

Try the [three reported setups](docs/lab.md#reported-setups) with the Coldplate collector.
See [running a lab](docs/lab.md) for QEMU, USB/IP, faults and persistence.
The [original OCTO commands](docs/getting-started.md) still work.
Each model lives under [devices/](devices/).

## Add your own device

Start with the [contribution wishlist](docs/coverage.md#what-would-help). Another unit can add
a missing configuration, an operating range or a firmware revision. One run makes a copy of your
device and prepares a pull request.

Take the recorder if you have Linux, 45 GB of disk space and a few hours. It only reads the device.
Everyone else takes the
[Coldplate Device Collector](https://github.com/sknowledge1/Coldplate/blob/main/collect_devices/README.md),
version 0.6.0 or newer: one download for Linux or Windows, without Python or a virtual machine.
[Record your device](docs/recording.md) compares them.

```sh
python3 -m recorder           # with the pages of the Windows software, in a virtual machine
python3 -m recorder --no-vm   # the device only, two minutes
```

The recorder only reads. The collector can also test how a device reacts, on Linux and after a yes for that device.

## Verify a change

- Run `python3 -m unittest` for the offline suite.
- Run `python3 -m virtual_devices verify ../Coldplate` against a checkout with device definitions.
- [Check the devices in Fedora](docs/lab.md#check-a-disposable-linux-guest) or
  [compare Windows and Coldplate edits](vm/comparison/README.md) from isolated guests.
- [All documentation](docs/README.md) · [Contributing](CONTRIBUTING.md) · [GPL-3.0](LICENSE)

## Independent

virtual_devices is not made, endorsed, sponsored or supported by Aqua Computer
GmbH & Co. KG. Ask [here](https://github.com/sknowledge1/virtual_devices/issues),
not their support. If you hold rights in something that shouldn't be here,
open an issue too; it will be dealt with promptly.

Coldplate is independent Linux fan and pump control for compatible Aqua Computer
hardware. It is not made or supported by Aqua Computer GmbH & Co. KG either.
