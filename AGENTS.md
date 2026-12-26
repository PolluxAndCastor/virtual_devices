# Rules for coding agents

virtual_devices simulates Aqua Computer hardware. Each model lives in
its own folder under `devices/`. It belongs with Coldplate, independent Linux fan and pump
control for compatible Aqua Computer hardware.

## The simulator never meets the real device

- Serve virtual devices only to a VM: over QEMU's usbredir, or over
  USB/IP attached inside the guest. Never attach it to the host's own
  USB. A Coldplate service on the host may drive a real OCTO; it could take
  the virtual one instead, and the pump would lose its software sensors.
- Never pass real devices into a VM that also has virtual ones.
- Stop only a process you started, never one found by its name.

## Recording a device for its owner

Follow `docs/recording.md`, "With an AI assistant". It needs no other file.

The recorder gives one real device to a VM that holds no virtual one. It
only reads the device. Keep it that way: nothing a guest sends may reach
the device.

## The real OCTO

The rules of Coldplate's `AGENTS.md` under "Devices" hold here too:

- Write to the real device only when asked. Before any write, save a
  baseline; afterwards restore it byte for byte.
- A test may drive a pump output or set a minimum power only in Coldplate's
  device collector, and only after the person agreed on their own screen.
  Never start such a test yourself, and never do it with the bench, a
  script or a guest.
- Never run a firmware update or a factory reset, on the real device or
  the virtual one. Decline one the Windows software offers.
- Alarms only on an output nothing depends on.

Reading is always allowed: status reports, settings reads, passive capture.

## Facts

- Every behaviour carries its source, marked as in Coldplate's protocol
  notes: **seen**, **measured**, **reported**, **decoded**, **assumed**,
  **open**. `docs/fidelity.md` and `docs/models.md` list them.
- What was never measured on the real device is modelled, and says so.
- A test that holds bytes says where they were recorded.

## Words and data

- Never name the manufacturer's Windows software. Say "the Windows
  software".
- No real serial numbers or personal details in tracked files. The virtual
  OCTO's serial is `10000-00001`. `fixtures/octo-1021/` is a real dump
  with the serial replaced.
- Large or private files (VM images, captures) go in `local/`, which git
  ignores.

## Git

- Commit or push only when asked. The repository is public: nothing
  private goes in a commit, an issue or a pull request.
- A commit title names the area, then what holds now: `usbredir: answers
  the hello`.
- Python 3.11 or newer, standard library only.
