# Coldplate window on the virtual OCTO

This page shows how to drive the Coldplate window against the virtual OCTO and what that run checks.
It is for Coldplate developers who test window edits without a real device.

## Isolation

The window runs on a private X display in a Bubblewrap sandbox. It has
no host USB nodes, session bus, network or user files. A Unix socket
carries its requests through SSH to the normal Coldplate service in a
disposable Fedora guest. QEMU gives only that guest the virtual OCTO.
The service has the same access to it as a desktop user with a device
rule. Never attach the simulator to the host.

## Run

Use Linux with KVM. Install the [Linux guest requirements](linux-guest.md#requirements)
and prepare its image once. The host also needs Bubblewrap, Xvfb,
xdotool and ImageMagick with the X11 import command. Use the standard
desktop fonts and a Coldplate build with its window and service together.

From the Coldplate checkout, build both programs with
`tools/dev cargo build --locked -p coldplate-ui -p coldplate-engine`.
Then run this from the simulator checkout.

```sh
python3 -m vm.window ../Coldplate/target/debug
```

The window uses the light theme. Use `--design dark` to check the other one.
The four direct comparisons need Coldplate's private parity recordings of the Windows software.
They are optional. Where they exist, add
`--windows DIR`, the folder that holds them. A missing or changed recording
with that option stops the run before the guest starts. The command
does not run Windows or download anything.

The command prints its own folder in `local/vm/`, which git ignores.
Keep the screenshots, log and USB capture there. Each run creates its own disk overlay,
display and sockets. On exit it drops the overlay.

## Coverage

The expected changes are **seen** in the virtual OCTO 1021 recordings. The starting reports come
from `fixtures/octo-1021/`. The four direct comparisons use Windows X.96.
The remaining expected changes use the OCTO settings offsets in Coldplate’s
[OCTO protocol notes](https://github.com/sknowledge1/Coldplate/blob/main/docs/devices/octo-protocol.md). Restart and error behaviour here is
**modelled**. See [fidelity](fidelity.md).

The runner opens Fans on output 8. It types an ASCII name, attaches the
measured spare fan model and switches to target temperature, then curve
control and back to a preset. In Windows X.96 those switches changed only
byte 685 and the checksum. The runner checks the same changes against its
own starting report, then sets a 37% preset. It changes the temperature
offset on sensor 1, flow correction, brightness, the limit on the disabled
sensor 2 alarm and the active profile. It reverses each edit in the window.
Each step requires the complete intended report, its read-back before
save, the exact save packet and matching simulated flash.
An unexpected report change fails the check.

After saving 37%, the runner switches off the virtual device and restores
power. The guest gets access to the new USB nodes. The service must read
the saved reports again without writing anything. Switches to profile 2
and back must take output 8 to 0% and then 37%. There is no manual save
into profile 1. This checks that a change follows the active profile even
after a restart. The same window must then be able to switch the fan off.

The Windows software X.96 used the same initial reports for the name,
preset, temperature offset and flow correction. For the name, only the
first edit is compared. It must match exactly. For the settings edits,
the runner checks the Windows save and the reports read after reconnecting.
The three settings reports must match after accounting for the five chart
scales and two curve points in [the Windows notes](windows-guest.md#its-writes).
Both Windows flow edits also changed calibration from 169 to 167 pulses
per litre. Coldplate must keep 169 and preserve those seven values.
Simulation alone says nothing about real flash after power loss.

The last two actions stall a settings write and corrupt a read-back.
Inspect the two warnings in the screenshots. The first attempt must leave
RAM untouched. The second must change RAM while leaving flash untouched.
Discarding the guest and simulator drops this unsaved value.

Interaction uses positions in the English 1400 × 960 window. If the layout
changes, inspect the last screenshot before adapting the coordinates.
The checks compare device effects. They do not judge visual layout or the
wording of a message.
