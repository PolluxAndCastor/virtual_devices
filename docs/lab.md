# Running a lab

Read [Safety](safety.md). Use an isolated guest with no real USB devices.
Start in the repository root. Keep the simulator running in the first terminal.

```sh
python3 -m virtual_devices serve quadro:1028 quadro:1034 --usbredir 4000 --directory local/pair
```

The number is the firmware. It selects a [recorded device](models.md#recorded-devices) if there is one,
else a synthetic report variant. It never installs firmware. With several recorded units it plays the one
with the lowest number. A third number picks another: `d5next:1027:2` is the second D5 NEXT with firmware 1027.
Use `python3 -m virtual_devices list` to see the device keys, recordings and setups. See
[models and limits](models.md) for which versions have distinct layouts.
Each instance has its own clock, reports, simulated power and faults.

## Reported setups

To try one of the [reported combinations](models.md#reported-setups), choose
a setup in place of the model list. Start one lab at a time.

```sh
python3 -m virtual_devices serve --setup aquabus --usbredir 4000
python3 -m virtual_devices serve --setup dual-pump --usbredir 4000
python3 -m virtual_devices serve --setup vision-loop --usbredir 4000
```

Use one port per device in the order below. Run the Coldplate collector
in the guest. Each setup keeps its own settings and sockets.

| Setup | Devices starting at port 4000 |
|---|---|
| `aquabus` | aquaero 6, QUADRO |
| `dual-pump` | D5 NEXT, D5 NEXT, LEAKSHIELD, high flow NEXT |
| `vision-loop` | high flow NEXT, OCTO 1020, VISION |

A file in `setups/` adds a setup with the recorded devices of one person.
`--setup` takes its name without `.json`. [Recorded devices](../fixtures/README.md#setups) lists its keys.

## Check a recording

```sh
python3 -m virtual_devices check fixtures/octo-1020 fixtures/vision-1018
```

It checks the form of every file and the serial placeholder in every status report. Then it plays the
folder on a simulated clock, asks for every descriptor and report, listens to the status for two rounds,
sends the recorded writes, and compares each answer with the files. If the folder has reactions, every write goes out
again at its recorded time, and the reports that follow are compared too. It prints how much it checked and
ends with 1 if anything differs. It also takes a file from `setups/`.
The unit tests run it for every recording and setup, so a pull request with a new folder is checked too.

## Writes nobody recorded

A recorded device keeps a write it has no recording of, and its readings stay as they are. If its folder has a
`fit.json`, `--fitted` lets the outputs follow:

```sh
python3 -m virtual_devices serve octo:1020 --fitted --usbredir 4000
```

Their power, speed and current are then **modelled**, not recorded. `"fitted": true` in the printed JSON names the devices.
[Fitted numbers](models.md#fitted-numbers) says where they come from and how far they are off. No folder has a `fit.json` yet.

## Connecting

Add these arguments to an isolated QEMU guest with a free USB controller slot.

```sh
-device qemu-xhci,id=lab \
-chardev socket,id=first,host=127.0.0.1,port=4000 \
-device usb-redir,chardev=first,bus=lab.0 \
-chardev socket,id=second,host=127.0.0.1,port=4001 \
-device usb-redir,chardev=second,bus=lab.0
```

Use `--usbip 3241` to give each device its own loopback USB/IP server.
Each server exports bus ID `99-1`. Follow the [Linux guest guide](linux-guest.md)
inside the guest. A device can have only one active USB client across both transports.

Port zero assigns free ports. With no transport option the lab uses
`--usbredir 0`. Read the printed JSON or `local/pair/ready.json` for actual ports,
serials and control sockets. `recording` names the folder a device plays. The file appears after all listeners start.
Keep a separate directory for each topology. A second lab cannot take over a live directory.

## Faults and power

```sh
python3 -m virtual_devices ctl local/pair/01-quadro.sock state
python3 -m virtual_devices ctl local/pair/01-quadro.sock fault checksum targets=settings count=1
python3 -m virtual_devices ctl local/pair/01-quadro.sock fault silent on
python3 -m virtual_devices ctl local/pair/01-quadro.sock clear
python3 -m virtual_devices ctl local/pair/01-quadro.sock restart off_ms=2000
python3 -m virtual_devices ctl local/pair/01-quadro.sock events
```

`disconnect` drops the USB connection and leaves the device powered.
`restart` cuts virtual power. A setting survives a restart only after the model
has accepted its save command. Synthetic models keep their saved reports in
the lab directory. Keep the same device order and versions to reuse them.
Choose a new directory for a clean start. Ctrl+C or `quit` on any socket
stops the entire lab. See [control and faults](control.md) for command syntax.
The environment controls, plant and detailed flash behaviour belong to OCTO.
Faults require the corresponding report or operation.

## Check a disposable Linux guest

Prepare the [Fedora guest](linux-guest.md) once, including its seed ISO.
Run `python3 -m vm.check_devices` to check the catalogue in groups of seven,
including a duplicate QUADRO. To check a smaller group use
`python3 -m vm.check_devices aquaero5 aquaero6`, or `octo:1020 vision:1018` for recorded ones. The check boots temporary disk
overlays with restricted networking. It compares each USB serial and product ID,
then checks the report ID, the size and the time between six reports through the guest's hidraw device files.
An identification-only profile prints zero bytes. The overlays are discarded.
`aquaero6:2104` fails the check on a guest kernel [whose driver turns it away](models.md#an-aquaero-without-its-keyboard-and-mouse).

## Compare with Coldplate

`python3 -m virtual_devices verify ../Coldplate` reads Coldplate's JSON definitions.
It checks the catalogue and report layouts against independently built frames.
For every OCTO and QUADRO output it writes the declared power limits in memory,
reads the bytes back and cuts simulated power. It also checks a saved restart.
The independent [guest comparison](../vm/comparison/README.md) measures actual
USB requests from both programs.
