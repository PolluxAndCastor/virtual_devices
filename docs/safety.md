# Safety

A real OCTO often drives a pump, and a Coldplate service on your computer may feed it software sensors. If a
virtual OCTO appears on the same computer's USB, the service could take it instead, and the pump would lose
its input.

## The simulator never meets the real device

These rules cover every virtual device.

- Serve virtual devices only to a VM: over QEMU's usbredir, or over USB/IP attached inside the guest.
- Never `usbip attach` one on the computer that runs the simulator.
- Never pass a real device into a VM that also has a virtual one.
- Every server binds 127.0.0.1. Keep it so.
- Stop only a process you started, by its PID, never one found by its name.

## Real devices

Reading is always allowed: status reports, settings reads, passive capture.

- Write to a real device only when its owner agrees. Before any write save a baseline, afterwards restore it byte for byte.
- A test may drive a pump output or set a minimum power only in Coldplate's device collector, and only after the person agreed on their own
  screen to what it writes. No script, bench test or guest may.
- Ask an owner for such a test only once a released collector offers it. A collector without tests only reads.
- Never run a firmware update or a factory reset, on a real device or a virtual one. Decline one the Windows software offers.
- Alarms only on an output nothing depends on.
- Coding agents also follow [AGENTS.md](../AGENTS.md). Where it is stricter, it holds.

## The recorder

`python3 -m recorder` gives one real device to a VM that holds no virtual one, or with `--no-vm` to none. It only reads the device:
settings and commands from the VM stop in the recorder's memory. Every change must keep it that way, whatever the collector may
do. `tests/test_recorder.py` checks it.

## The bench

`bench/octo_bench.py` writes to a real OCTO. It assumes the pump on output 7 and nothing on output 8. **If your pump or anything
you depend on is on output 8, do not run it.** It never tests a pump output, whatever another program may do. Its
[guards](../bench/README.md#guards) keep every other channel at the baseline and read the settings again before each write.
Read them and [the steps for a real OCTO](../bench/README.md#on-a-real-octo), and run it
[in a guest](../bench/README.md#against-the-virtual-octo) first.

Its results hold the real serial number. They go to `local/bench/`, which git ignores.
