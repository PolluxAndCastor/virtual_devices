# Control and faults

This page shows how `ctl` reads and changes a running virtual OCTO, and which faults it can inject.

`ctl` talks to the Unix socket given to `serve` with `--control` ([Getting started](getting-started.md)).

## Commands

```sh
python3 -m virtual_octo ctl --control local/octo.sock state
python3 -m virtual_octo ctl --control local/octo.sock events
python3 -m virtual_octo ctl --control local/octo.sock env water=38.5 flow=120 sensor2=41 fan8=fan:1500
python3 -m virtual_octo ctl --control local/octo.sock fault stall on targets=write-settings count=1
python3 -m virtual_octo ctl --control local/octo.sock restart off_ms=2000
```

| Command | Does |
|---|---|
| `state` | settings, names, drive per fan, sensors, alarms, last valid sound payload (`last-sound`), last valid screen packet per LED controller record (`last-screen`), counters, faults, transports |
| `events` | the last 400 events |
| `env` | see [Environment](#environment) |
| `fault NAME on\|off` | with `targets=a,b`, `count=N`, `value=X`; a bad value or count is refused |
| `clear` | every fault off |
| `restart` | power cut, then power on after `off_ms` |
| `disconnect` | unplug from every transport; usbredir plugs back in |
| `quit` | stop the simulator |

## Exit codes

| Code | Means |
|---|---|
| 0 | the reply is `ok` |
| 1 | the simulator refused the command |
| 2 | `ctl` cannot reach the simulator |

## Environment

`env` sets the modelled world. A refused `env` changes nothing.

| Key | Value |
|---|---|
| `water` | °C; `null` lets it drift |
| `drift` | `false` |
| `flow` | l/h |
| `sensorN` | °C, or `none` |
| `fanN` | `virtual_fan:1` to `virtual_fan:6`, `virtual_d5`, `fan:RPM`, `pump:RPM`, `spare` or `empty` |
| `supply` | V |
| `pulses` | N |

## Faults

Faults: `garbage`, `slow`, `checksum`, `stall`, `hang`, `disconnect`, `firmware`, `silent`, `reject`, `short`, `long`, `serial`, `stale`, `old-settings`, `factory-names`, `eproto`, `halt`, `latency`, `busy`, `wedge`.

Targets: `status`, `settings`, `names`, `query`, `write-settings`, `write-names`, `save`, `sensors`, `overrides`, `sound`, `screen`, `unknown`, `usb`, and the groups `reads` and `writes`.

`busy` stalls a settings or names read within `value` ms (5) of the reply to an accepted settings write.

`wedge` counts gaps of at most `value` ms (100) between settings writes.
The write after the first short gap succeeds.
The one after the second hangs without changing RAM.
Later feature requests and saves stall until a USB reset, detach, power cut or fault removal.
Status reports continue.

`busy` and `wedge` model a single incident (R:b6 in [open questions](spec/open-questions.md)). Its cause is open.

## Fans and pump

Outputs 1 to 6 start with `virtual_fan:1` to `virtual_fan:6`, output 7 with `virtual_d5`.
They are models of six real fans and an EK-Loop D5 G3 PWM pump, measured on an OCTO with firmware 1021.
Either fits any output: `env fan8=virtual_d5`, or `env fan8=virtual_fan:3`. `virtual_fan` alone is fan 1.
They take no other speed. For one, use `fan:RPM` or `pump:RPM`.

The D5 runs at full speed at 0 %, as the real one does: the OCTO then sends no PWM signal.
[Fidelity](fidelity.md#fans-pump-and-water-plantpy) lists what was measured and what is left out.

Output 8 starts empty.
To attach the fan model measured on firmware 1021, use `env fan8=spare`. It has its own speed and current curves.
Use `env fan8=empty` to remove it.
These commands affect the simulator only.

## Checking against recordings

To compare the simulator with recordings of the real OCTO, see [Testing](testing.md#offline-replay).
