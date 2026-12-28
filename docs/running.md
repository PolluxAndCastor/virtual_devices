# Running the simulator

Read [Safety](safety.md) first: virtual devices go only to an isolated VM without real USB devices.
You need Python 3.11 or newer. Run everything from the repository root.
`python3 -m virtual_devices --help` lists the commands, and each has its own `--help`.

## Devices

```sh
python3 -m virtual_devices list
python3 -m virtual_devices serve quadro:1028 octo:1020 --usbredir 4000 --directory local/pair
```

- `octo:1020` plays the [recorded device](models.md#recorded-devices) with that firmware, else a synthetic
  variant that only reports the number. `d5next:1027:2` is the second recorded unit, no number the lowest.
- Each device takes the next port. With `--usbip 3241` each also gets its own USB/IP server. Port 0
  picks free ones, and with no transport the lab uses `--usbredir 0`.
- The printed JSON, also in `ready.json` in the directory, gives ports, serials and control sockets. It appears once
  every server listens.
- Synthetic models and the OCTO keep saved settings in the directory. The same devices in the same order
  reuse them. Take a new directory for a clean start. A second lab cannot take over a live one.
- `--fitted` lets the outputs of a recording follow writes nobody recorded. These readings are
  [**modelled**](models.md#fitted-numbers).

Every server binds 127.0.0.1. A QEMU guest with user networking reaches it as 10.0.2.2. A device has one
host at a time: while a usbredir guest has it, USB/IP lists nothing and refuses an import. While
USB/IP has it, a usbredir guest waits and plugs in when it is free.

Ctrl+C, SIGTERM or `quit` on any socket stops the whole lab. That counts as a power cut: unsaved settings are lost.

`python3 -m virtual_octo serve` runs the OCTO alone, with options for the flash file, start settings, serial,
firmware, report interval and faults from the start. Without a transport it serves USB/IP on 3241.

## Setups

`serve --setup NAME` starts the devices of one person together: a file from `setups/`, named without
`.json`, or a [reported combination](models.md#reported-setups):

| Setup | Devices, from the first port on |
|---|---|
| `aquabus` | aquaero 6, QUADRO |
| `dual-pump` | D5 NEXT, D5 NEXT, LEAKSHIELD, high flow NEXT |
| `vision-loop` | high flow NEXT, OCTO 1020, VISION |

## Connecting

For a QEMU guest with a free USB controller slot. [QEMU and libvirt](usb.md#qemu-and-libvirt) explains
`reconnect-ms` and gives the libvirt XML. [Guests](guests.md) has ready ones.

```sh
-device qemu-xhci,id=lab \
-chardev socket,id=first,host=127.0.0.1,port=4000,reconnect-ms=1000 \
-device usb-redir,chardev=first,bus=lab.0 \
-chardev socket,id=second,host=127.0.0.1,port=4001,reconnect-ms=1000 \
-device usb-redir,chardev=second,bus=lab.0
```

## Control

```sh
python3 -m virtual_devices ctl local/pair/01-quadro.sock state
python3 -m virtual_devices ctl local/pair/01-quadro.sock fault checksum on targets=settings count=1
python3 -m virtual_devices ctl local/pair/01-quadro.sock restart off_ms=2000
```

| Command | Does |
|---|---|
| `state` | Settings, readings, alarms, counters, faults, and the last valid sound and screen packets |
| `events` | The last 400 events |
| `env KEY=VALUE…` | Changes the [simulated world](#simulated-world), OCTO only. A refused one changes nothing |
| `fault NAME on\|off` | With `targets=a,b`, `count=N`, `value=X` |
| `clear` | Every fault off |
| `restart` | Power cut, then power on after `off_ms`. Only saved settings survive |
| `disconnect` | Drops USB and keeps the power. usbredir plugs back in |
| `quit` | Stops the simulator |

Exit code 0 means done, 1 refused, 2 no simulator at that socket. For the OCTO alone use
`python3 -m virtual_octo ctl --control SOCKET`.

### Faults

Targets: `status`, `settings`, `names`, `query`, `write-settings`, `write-names`, `save`, `sensors`,
`overrides`, `sound`, `screen`, `unknown`, `usb`, and the groups `reads` and `writes`. A fault needs a device
with that report.

| Fault | On, unless told otherwise | Effect, `value` with its default |
|---|---|---|
| `garbage` | `status`, `reads` | Random bytes |
| `checksum` | `settings`, `names` | Wrong checksum |
| `slow` | `settings`, `names`, `query`, `writes` | Answer 1500 ms late |
| `latency` | every request | Every answer 50 ms late |
| `stall`, `hang` | `writes` | Refused, or never answered. Nothing is applied |
| `reject` | `writes` | Acknowledged and not kept |
| `disconnect` | `writes` | Unplugs at a write, once |
| `silent`, `stale` | `status` | No reports, or the last one again |
| `short`, `long`, `serial` | `status` | A status of 300 or 400 bytes, or with serial `10000-00002` |
| `firmware` | status and query | Reports firmware 9999 |
| `eproto` | `settings`, `names` | USB error within 500 ms of a bulk packet |
| `halt` | `status`, `query` | The endpoint stalls until CLEAR_FEATURE |
| `old-settings`, `factory-names` | next power-on | Starts with the settings before the last save, or with factory names |
| `busy` | `settings`, `names` | Refuses a read within 5 ms of a settings write |
| `wedge` | settings, names, save | The second gap of at most 100 ms between settings writes hangs without a change. Then these requests stall until a USB reset, unplugging, a power cut or the fault's end. Status reports go on |

`busy` and `wedge` model [a single incident](fidelity.md#reports-and-timing) whose cause is **open**. **Assumed**: the 5 ms window, `busy` on names, that saves
stall too, and that a USB reset clears the wedge. Only a replug was seen to clear it.

### Simulated world

| Key | Value |
|---|---|
| `water`, `sensorN` | °C. `water=null` lets it drift again, `sensorN=none` unplugs it |
| `drift` | `false` stops the drift |
| `flow`, `pulses` | l/h, pulses per litre |
| `supply` | V |
| `fanN` | What is on output N, below |

Outputs 1 to 6 start with `virtual_fan:1` to `virtual_fan:6` and output 7 with `virtual_d5`: six real fans and an
EK-Loop D5 G3 PWM pump, **measured** on firmware 1021. Any output takes any of them. Output 8 starts `empty`. `spare` is the fan measured
there. `fan:RPM` and `pump:RPM` are generic ones with that top speed. The D5 runs at full speed at 0 %, as
the real one does, because the OCTO then sends no PWM signal. [Fidelity](fidelity.md#fans-pump-and-water)
has the numbers.

## Checking

| Command | Checks |
|---|---|
| `python3 -m unittest` | The whole offline suite, with every recording and setup |
| `python3 -m virtual_devices check fixtures/octo-1020` | One recording or setup file: form, serial placeholder, every descriptor and report, two rounds of status, every recorded write at its time. Exit 1 on a difference |
| `python3 -m bench.replay` | The OCTO model against [recorded observations](../bench/README.md#offline-replay) |
| `python3 -m virtual_devices verify ../Coldplate` | Catalogue, report layouts and power limits against Coldplate's definitions, with a saved restart |
| `python3 -m vm.check_devices octo:1020` | Serial, product, report ID, size and pace in a [throwaway Linux guest](guests.md#linux). Without a name it takes the whole catalogue. `aquaero6:2104` fails on a guest kernel [whose driver turns it away](models.md#an-aquaero-without-its-keyboard-and-mouse) |

`tests/golden.py` turns the OCTO 1021 recordings into a folder with reactions. What was not
recorded then, such as outputs 1 to 7 while output 8 was tested, comes from the virtual OCTO and proves nothing.
