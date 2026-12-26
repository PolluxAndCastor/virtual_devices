# OCTO behaviour, firmware 1021

This page states what the OCTO does with its settings, as rules a simulator
can test. It is for anyone who changes or checks the simulator's device
model.

The byte layout is in [wire.md](wire.md); this page uses it only to name
fields. This page also defines the evidence marks that every spec page
uses.

Contents:

- [Evidence and sources](#evidence-and-sources)
- [Units and number forms](#units-and-number-forms)
- [Timing](#timing)
- [Per-fan control: the whole pipeline](#per-fan-control-the-whole-pipeline)
- [Power preset](#power-preset)
- [Curve controller](#curve-controller)
- [Target temperature controller](#target-temperature-controller)
- [Follow another fan](#follow-another-fan)
- [Minimum, maximum, hold minimum, fallback](#minimum-maximum-hold-minimum-fallback)
- [Start boost](#start-boost)
- [Without a speed signal](#without-a-speed-signal)
- [Output to speed, voltage, current, power, torque](#output-to-speed-voltage-current-power-torque)
- [Rounding](#rounding)
- [Controller sources](#controller-sources)
- [Controller override](#controller-override)
- [Alarms](#alarms)
- [Profiles](#profiles)
- [Settings in force, the save, power loss](#settings-in-force-the-save-power-loss)
- [Value ranges, refusals, clamping](#value-ranges-refusals-clamping)
- [Firmware-dependent behaviour](#firmware-dependent-behaviour)
- [RGBpx](#rgbpx)
- [How the demo drives the model](#how-the-demo-drives-the-model)
- [Not measured](#not-measured)
- [Checked](#checked)

## Evidence and sources

| Mark | Meaning |
|---|---|
| seen | in a USB recording, or read from the device. A dump read from the device counts |
| measured | behaviour measured on the device (firmware 1021) |
| reported | another project says so; named after it |
| decoded | worked out from byte positions or from numbers in a dump; the field was not changed on purpose |
| assumed | not shown; the words after it say what it rests on. "assumed (model)" means Coldplate's firmware model does it and nothing measured contradicts it |
| open | not known |

| Code | Source |
|---|---|
| B | [Coldplate](https://github.com/sknowledge1/Coldplate) `docs/devices/octo-behaviour.md`, line numbers |
| P | `Coldplate/docs/devices/octo-protocol.md`, line numbers |
| A | `Coldplate/docs/architecture.md`, line numbers |
| F | `Coldplate/crates/coldplate-ui/src/firmware.rs`, line numbers |
| D | `Coldplate/crates/coldplate-ui/src/demo.rs`, line numbers |
| S | `Coldplate/crates/coldplate-proto/src/octo/setting.rs` and `bulk.rs`, line numbers |
| X | `fixtures/octo-1021/` in this repository: `input-01.bin` (status), `feature-03.bin` (settings), `probe.txt` |
| R | bench runs on the real OCTO, 12 Dec 2026, firmware 1021, output 8 only; cited by test, as R:b1. Reports in `local/bench/` (not published) |
| R:e | runs of 22 Dec 2026 on outputs 1 to 7 of the same OCTO, through the Coldplate service, settings restored byte for byte. Samples in `fixtures/golden/attached-1021.json` |
| W | [windows-guest.md](../windows-guest.md): the Windows software in a Windows guest, against the simulator |

The model in F matched all but about one in a hundred status reports of
five measured runs. The misses fell within a few ms of a D-memory step
(measured, B:117-120).

## Units and number forms

| Quantity | Device form |
|---|---|
| Temperatures (sensors, target, startup, curve points, alarm limits, sensor offsets) | signed 16-bit, 0.01 °C (seen for channel temperatures, P:181-185; sensors signed assumed, P:62) |
| Power (preset, minimum, maximum, fallback, curve point output, controller output, output) | 0.01 %, 0..10000 |
| Error of the target controller | source − target, 0.01 K, signed 32-bit (measured, B:46-47) |
| Hysteresis | unsigned 16-bit, 0.01 K (seen, P:163) |
| Reset time | unsigned 16-bit, 0.1 s (seen, P:162) |
| P | signed 16-bit (measured, R:b14) |
| I, D | 16-bit (decoded, S:322); unsigned assumed, signed above 32767 open |
| Override input offset, output offset | signed 16-bit, 0.01 K and 0.01 % (signed assumed, P:79-80) |
| Override output scale | ×1000, neutral 1000 (seen, P:81; S:77-81) |
| Flow | 0.1 l/h (assumed, P:67) |
| "No value" | `0x7FFF` in temperature and software sensor words (seen, P:62-63) |

## Timing

| What | Value | Evidence |
|---|---|---|
| Status report `0x01` | 1009.988 ms mean across 299 intervals | measured (R:a12) |
| Target controller loop | every 25 ms, 40 a second | measured (B:45); F:36 |
| D-memory step | every N-th loop, N = reset time in 0.1 s, 0 counts as 1 | measured (B:96-99) |
| Settings write takes effect | at once: in the first status report after it | seen (P:95); measured (R:b1, R:b13, R:b14) |
| Settings write, names write, settings read | about 55 ms, 35 ms and 55 ms from submit to completion | measured (R:b1, R:b6) |
| Read-back after a settings write | answered with the new settings 150 ms after, and 100, 50 and 10 ms after (3 of 3 each). 0 ms after: refused once in 3 with `EPIPE`. Coldplate waits 200 ms | measured (B:443; R:b6) |
| A software sensor value | shows from the next status report | seen (P:399) |
| A software sensor's value runs out | 15.0 to 15.1 s after its last real value | seen (P:400) |
| Controller takes over after its source returns | at the next report | measured (B:158-159) |
| Status `0x0F` follows a save | 0.02 to 1.04 s after the save; in the first status report after it (0.5 s in R:b1 and R:b2, set by the harness's timing; restores 0.96 to 1.01 s) | seen (P:58); measured (R:b1, R:b2) |
| Start boost | 2 to 3 s on one fan, four consecutive reports on the spare | measured (B:148, R:d10) |
| No-speed flag `0x08` | 5 s after output rises without speed; cleared in the first report with output 0 | seen (P:71); measured (B:228-232) |
| Speed alarm | with the no-speed flag, about 5 s without speed; switched on while the flag is set, in the next report | measured (B:220; R:b17) |
| Temperature alarm, above limit | about 2 s; 1.8 to 2.8 s after the switch went on | measured (B:217; R:b18) |
| Temperature alarm, sensor not connected | 1.7 to 2.7 s after its switch goes on | measured (R:b17; B:218 and P:303 said within 3.5 s) |
| An alarm switched off | gone from `0x137` and `0x13B` in the next report | measured (R:b17, R:b18) |
| Operating seconds `0x1C` | rise by exactly 1200 each time the uptime passes a multiple of 1200 s | seen (P:61) |
| Uptime `0x14` | 0.1 s steps | seen (P:59) |

For 16 timed changes on software sensor 16, all second reports showed
the new value, controller and power (**measured**, R:b16). At 19 ms
before receipt only the controller word had changed. At 21 ms the
sensor and controller had changed, with the previous power. Timing is
from host bulk completion. The fields can come from different instants.

The device's evaluation rate for curve, fallback, follow and boost is
**open**. Within 1 s, curve and follow outputs moved in the same report as
a 0.01 K change of sensor 1 (measured, R:b13). So did the target output
(measured, R:b14). The model evaluates them once per status report and runs 40 target loops with that
report's error (F:251-253, D:828-851).

## Per-fan control: the whole pipeline

Port of F:161-286, with one change: a follower's `running` follows its
controller output (measured, R:b13). F leaves it alone (F:195-207). The
model holds per fan: `running` (start: true),
the target controller state, and the last `controller` and `output`
(start: 0). Fans are evaluated in three passes.

```text
step(settings, source_value(src) -> Option<°C>, overrides[8], turning[8]):
  # pass 1: fans that control themselves
  for f in fans where mode(f) in {preset, target, curve}:
      drive[f] = own(f)
  # pass 2: followers
  for f in fans:
      lead = f; d = drive[lead]
      repeat 8 times while d is None:
          if mode(lead) is follow(n): lead = n; d = drive[lead]
          else: break
      result[f] = d if d else (memory[f].controller, memory[f].output)
  # pass 3: store, then start boost
  for f in fans:
      memory[f].controller, memory[f].output = result[f]     # before boost
      running[f] = result[f].controller > 0                  # followers too (R:b13)
      boosting = start_boost(f) and result[f].output > 0 and not turning[f]
      if boosting: result[f].output = 100 %
      result[f].boosting = boosting
```

```text
own(f):
  ov = override[f]
  lay(c) = clamp((c + ov.output_offset) * ov.output_scale / 1000, 0, 100 %)
  if mode == preset:
      c = lay(preset + ov.input_offset)        # input offset in 0.01 K added as 0.01 %
      running = c > 0
      return (controller c, output c)          # no limits, no hold minimum
  v = source_value(source(f))
  if v is None:
      running = fallback > 0
      return (controller fallback, output fallback)   # no limits, no override
  v = v + ov.input_offset
  if mode == target:
      e = round(v in 0.01 °C) - target
      run 40 loops of the target controller with e
      c = target_output(e)
  else:  # curve
      asked = on_curve(points, v)
      c = asked if asked > 0 and (running or v >= startup) else 0
  c = lay(c)
  running = c > 0
  if c > 0:        out = min + c * (max - min) / 100 %   # truncated toward zero
  elif hold_min:   out = min
  else:            out = 0
  return (controller c, output out)
```

`turning[f]` is the speed signal the fan showed before this evaluation
(D:831). The model keeps percentages as floats; the device works in whole
numbers (see "Rounding").

## Power preset

| Rule | Evidence |
|---|---|
| Output = preset exactly. Minimum, maximum and "hold minimum power" play no part | measured (B:12-14): limits 20 % and 60 %, preset 1 % gives 1 %, 100 % gives 100 % |
| Preset 0 % gives 0 %, also with hold minimum on | assumed (model, F:226-234) |
| A preset has no source and never falls back | measured (B:157-158) |
| The controller counts as running when the preset is above 0 % | measured (B:37-38): preset 30 % then curve runs; preset 0 % then curve stays stopped |
| With an override: (preset + input offset + output offset) × scale, the input offset taken as percent | measured (B:175-182) |
| The target controller's state stands still | measured (B:62-65) |
| open-aqua says the preset is kept between minimum and maximum | reported (P:570); contradicted by the measurement above |

## Curve controller

| Rule | Evidence |
|---|---|
| 16 points, temperature (signed 0.01 °C) and controller output (0.01 %) each | seen (P:166-167) |
| Controller output read off straight lines between points | measured (B:17-18) |
| Below the first point: the first point's output. Above the last: the last point's | measured (B:18-19; B:268-270: points -5 °C 40 %, 5 °C 80 % give 40 % at -30 and -40 °C) |
| Output = minimum + controller × (maximum − minimum) when the controller gives more than 0 | measured (B:19-20) |
| Hysteresis has no effect | measured (B:20) |
| Stops when the curve gives 0 %. Starts again when the source reaches the startup temperature (`>=`) | measured (B:22-23; B:274: startup 2 °C starts at 2.00, not 1.99) |
| While running it follows the curve also below the startup temperature | measured (B:23-24) |
| A curve that never gives 0 % never stops | measured (B:24-25) |
| Stopped: 0 %, or the minimum with "hold minimum power" on | measured (B:25) |
| It runs if the controller output was above 0 % the second before, in any mode. The minimum from "hold minimum power" does not count | measured (B:27-29) |
| Writing settings, the same or others, does not change whether it runs | measured (B:29-30) |
| Running state after power-on | open (B:440). Model: running (F:84-92). Coldplate's restart notice and import check count it as stopped (B:440; A:415) |
| Switched from the target controller: runs if the target output was above 0. Target 10.93 %, then a curve 4 K below its startup temperature: 54 % at once, running for 16 s | measured (R:b13); B:40-41, 439 had it open |
| A follower switched to the curve runs if the followed output was above 0. Following 28.57 %, then the curve 4 K below startup: 53.91 %, running | measured (R:b13). Coldplate's model leaves a follower's `running` alone (F:195-207) and would keep it stopped |
| Two points with the same temperature, or points out of order: stored as written | seen (R:b13) |
| A shared or reversed point follows the previous one by 0.01 °C in the calculation. With both points at 32.00 °C, 32.00 gave 42.07% and 32.01 gave 48.08%. For 33.00 then 32.00 the step came at 33.01 | decoded from running curves (R:b13) |

Measured cases, startup temperature 25 °C (B:31-38):

| Before | Then, at 22 °C on the curve | Result |
|---|---|---|
| stopped at 15 °C, then fallback 45 % while the source had no value | value back | runs at once: controller 6.67 %, output 22.66 % with limits 20 % and 60 % |
| the same with fallback 0 % | value back | stays stopped |
| power preset 30 % | switched to the curve | runs |
| power preset 0 % | switched to the curve | stays stopped |

Measured below zero, software sensor as source (B:266-281):

| Setting | Source | Controller output |
|---|---|---|
| points -5 °C 40 %, 5 °C 80 % | -8, -2, 0, 3 °C | 40, 52, 60, 72 % |
| | -4.99 °C; 4.99 °C | 40.04 %; 79.96 % |
| points -5 °C 0 %, 5 °C 80 %, startup -2 °C | -8 °C | stopped |
| | -4, -3, -2.01 °C | still stopped |
| | -2.00 °C | running, 24 % |
| the same, startup -20 °C | -4.99 °C | started, 0.08 % |

## Target temperature controller

Port of F:6-74 and B:43-120. Each fan holds this state, all starting at 0
(assumed (model), F:6-12):

- `memory`: D memory, 0.01 K;
- `integral`: I sum, units of 1/131072 of 0.01 %;
- `loops`: loop count;
- `held`: last output worked out outside the hysteresis band.

```text
const INTEGRAL_FULL = 10000 * 131072            # 1 310 720 000
one loop (every 25 ms), error e in 0.01 K, all i32 with wrapping:
  integral = clamp(integral +w (I *w e), 0, INTEGRAL_FULL)
  N = max(reset_time, 1)
  if loops % N == 0: memory = e - memory
  loops = loops +w 1
  if |e| >= hysteresis: held = worked_out(e)

worked_out(e):
  pd = (16 *w P *w e) +w (D *w memory)
  return clamp((pd >> 12) + integral / 131072, 0, 10000)    # >> is arithmetic: floor

output(e) = held if |e| < hysteresis else worked_out(e)
```

| Rule | Evidence |
|---|---|
| Output in 0.01 %, error in 0.01 K, whole numbers | measured (B:45-47) |
| P part = P × e / 256: P 1000 gives 3.9 % per kelvin | measured (B:56) |
| P `0x8000` and `0xFFFF` at +2 K gave 0. At −0.10 K the first gave 12.80%, and at −5 K the second gave 0.01%. Both match signed gains | measured (R:b14) |
| I part: each loop adds I × e / 131072 (0.01 %), kept 0..100 %. Per second I × e / 3276.8 hundredths of a percent: I 1000 gives 0.3 % a second per kelvin; I 4000 at 2 K gave 2.44 % a second, the same downward, stopping at 0 | measured (B:57, 280-281) |
| The reset time plays no part in I | measured (B:57) |
| D part = D × memory / 4096 | measured (B:58; P:161) |
| P and D added, then floored once; floored separately or rounded does not match | measured (B:59) |
| Fitted between minimum and maximum as for the curve | measured (B:44-45) |
| Hysteresis is a dead band: while abs(e) < hysteresis the output stays what the last loop outside the band worked out; abs(e) = hysteresis is outside | measured (B:60) |
| The D memory goes on stepping with the real error inside the band | measured (B:60) |
| The I sum also goes on inside the band | assumed (model, F:45-48) |
| The loop runs only in target mode with a source that has a value. Otherwise memory, I sum and loop count stand still and carry on later: in a power preset, with no source, or while a software sensor has no value | measured (B:62-65) |
| Writing settings, the same or others, does not reset the D memory | measured (B:113-114) |
| A new target acts on the memory like a change of temperature | measured (B:111-112) |
| With D = 0 the memory keeps stepping; only the output leaves it out | measured (B:113) |
| Changing the reset time: the step phase is the running loop count modulo the new N | assumed (model, F:49-50) |

**D memory** (measured, B:96-116). A step every quarter of the reset time
(every second at 4 s; every 25 ms at 0 and 0.1 s). Two memories in a row add
up to the error. So over two steps the D part averages D × e / 8192, an
extra P of D / 32. On a ramp of r per step the memory is e/2 + r/4. Over
the average sits a swing that changes sign every step and never fades.
Each change of the error between two steps changes the swing's size by
half that change.

Measured with P 0, D 1000, reset 4 s and the source 1 K above target. The
output is 0.64 % and 0 in turn, second by second. The memory is about
2.65 K and -1.65 K in turn.

**Overflow** (measured, B:67-91). Sums are signed 32-bit without guard.
16 × P × e wraps when P × e passes 134217727 (above 1342177 / P kelvin).
The I sum wraps once integral + I × e would pass 2^31 − 1; the clamp then
gives 0.

| P | Overflows above |
|---|---|
| 30000 | 44.7 K |
| 15000 | 89.5 K |
| 4000 | 335 K |

| Setting (target 0 °C) | Error | Output |
|---|---|---|
| P 30000 | 44.70 K | 100 % |
| P 30000 | 44.75 K | 0 % |
| P 30000 | 90 K | 61.11 % = (16 × 30000 × 9000 − 2^32) / 4096 |
| P 30000 | 120, 200, 300 K | 100 % |
| P 30000 | -44.75 K | 100 % |
| P 30000 | -90 K | 0 |
| I 30000 | 270 K | held 100 % |
| I 30000 | 279, 280, 290 K | cycles loop by loop: 0, I × e / 131072 (63.85, 64.08, 66.37 %), 100 %, 0 |

D with errors large enough to overflow: open (B:442). The model wraps it
the same way (F:60-63).

Measured below zero (B:276-279), with target -5 °C and P 2560:

| Source | Output |
|---|---|
| -8, -5.5, -5 °C | 0 |
| -4.99 °C | 0.10 % |
| -4, -2, 0, 3 °C | 10, 30, 50, 80 % |

Target 5 °C at -2 °C gives 0.

**Controller speed presets.** The Windows software's list only fills in
these values; the choice is not stored (seen, P:187-196).

| Preset | P | I | D | Reset time (s) | Hysteresis (K) |
|---|---|---|---|---|---|
| Fastest (+2) | 4000 | 3500 | 1000 | 0.5 | 0.10 |
| Faster (+1) | 2500 | 2000 | 500 | 1.0 | 0.10 |
| Normal speed | 1400 | 1200 | 0 | 4.0 | 0.20 |
| Slower (−1) | 1000 | 800 | 0 | 8.0 | 0.30 |
| Slowest (−2) | 500 | 300 | 0 | 10.0 | 0.30 |

## Follow another fan

| Rule | Evidence |
|---|---|
| Mode 3..10 = use the settings of fan 1..8 | seen for 3, 5, 9; others assumed (P:155) |
| The follower gets the followed fan's controller output and output | measured (B:122-123); seen in X: fans 1, 2, 4, 5, 6 follow fan 3 and report its controller output 30.80 % and output 32.87 % |
| Its own minimum, maximum, hold minimum, override and fallback play no part | measured (B:123-124, 133) |
| Only its own start boost acts; the followed fan's boost does not pass on | measured (B:124); model passes the pre-boost output (F:195-207) |
| Chains work | measured (B:125) |
| A fan following itself keeps the output it had | measured (B:125) |
| A loop of followers, or a follow of a fan in an unknown mode: keeps the last controller and output | assumed (model, F:176-193) |
| Copying the followed fan's flags, minimum, maximum and chart speed is done by the host in its settings write, not by the device | seen for the Windows software (P:554-561); the device needing no copy is decoded from B:123-124 and B:132 (`coldplatectl set` writes only the mode) |

## Minimum, maximum, hold minimum, fallback

| Rule | Evidence |
|---|---|
| Output = minimum + controller × (maximum − minimum), for curve and target, when the controller gives more than 0 | measured (B:19, 44-45) |
| With minimum ≤ maximum never below the minimum: holds only while the controller gives more than 0, or with hold minimum on. Controller 0 without hold minimum gives 0 % | measured (B:25) |
| Hold minimum does not count as "running" for the curve: such a fan stays at its minimum until the startup temperature | measured (B:28-29) |
| Not applied to a preset, a fallback or a follower's own limits | measured (B:12-13, 154-158, 123-124) |
| Fallback: when a controller's source has no value, output = fallback exactly, not fitted; 45 % with limits 20 % and 60 % gives 45 %, curve and target alike | measured (B:154-157) |
| Fallback 0 % switches the fan off; hold minimum does not apply | measured (B:157-158) |
| A fallback above 0 counts as running for the curve | measured (B:35-36) |
| With no value on sensor 16, scale 2000 leaves the fallback at 40% | measured (R:b10) |
| Minimum above maximum: taken and used in the formula as it is, so the output falls as the controller rises. Minimum 60 %, maximum 40 %, controller 10.50 % gave 57.90 % | measured (R:b14). Coldplate refuses it (B:248) |

| Source | Falls back |
|---|---|
| software sensor not supplied | after 15 s from its own last real value; `0x7FFF` does not shorten or renew them (measured, B:163; seen, P:400-401) |
| sensor not connected (`0x7FFF`), or source `0xFFFF` | at once (measured, B:164) |
| flow sensor (source 4) with no flow meter | yes (reported by open-aqua, B:165; P:172-174) |

## Start boost

Flag bit 1 (`0x02`) of the fan setup byte; bit 0 (`0x01`) is hold minimum
(seen, P:135). The out-of-tree kernel driver says bits 1 and 2 (reported,
P:571; contradicted here).

| Rule | Evidence |
|---|---|
| While on, a fan given more than 0 % with no speed signal gets 100 %, whatever it had before: standstill, stall, or switching it on with the fan standing | measured (B:137-140) |
| A boost can continue past the first nonzero RPM. At both 25% and 40% requested, the spare on output 8 showed flag `0x04` on four reports. RPM appeared in the third. The fifth showed the requested output. | measured (R:d10) |
| The controller output shows what was asked all along; the output word shows 100 % | measured (B:141-142); model F:204-206, D:890 |
| A new power asked meanwhile does not end it | measured (B:142) |
| Status fan flags bit `0x04` while it acts | seen (P:71); measured (B:142-143) |
| A power too low to keep the fan turning brings it back | measured (B:143-144) |
| Header without speed signal: output stays at 100 % | measured (B:149); quadroctl reports the same on a QUADRO |
| Fan 1 asked 3 %: full power, then stopped at 3 %; its speed reading held about 3 s; boost again. Cycle about 6 s while 3 % is asked | measured (B:150) |
| Fans 1 to 6: full power goes on for 2 s after the first speed reading. Flag `0x08` clears at that reading | measured (R:e5) |
| Fan 1 from standstill started only at 10 % and stopped at 5 %; without boost 8 % left it standing | measured (B:151) |
| Fan 1's current: stalled 7 mA, during a boost 72 to 90 mA | measured (B:152) |
| Flags `0x0C` with boost on and the fan standing still | seen (P:71) |

## Without a speed signal

| Rule | Evidence |
|---|---|
| Speed word 0 rpm | seen on empty headers (B:433; X: fan 8) |
| Flag `0x08` set 5 s after output rises without speed; gone at once with output back at 0 %. Measured at 10 %, 20.8 % and 20 % on an empty header, and from 1 % up (R:b1) | seen (P:71); measured (B:228-232; R:b1) |
| A preset change or a mode switch with the output above 0 keeps the flag and its 5 s | measured (R:b1, R:b13) |
| Flag set whether or not the speed alarm is on | measured (B:228-230) |
| Start boost, if on, holds 100 % | measured (B:149) |
| Speed alarm, if on: raised with the flag, after about 5 s; none at 0 %. Switched on while the flag is set: raised in the next report | measured (B:220; R:b17) |
| Empty output 8 at 11 to 100 %: 12.15 to 12.16 V, 0 rpm in five single reports. 12.17 V in every report from 1 % to 58 %, 0 V at 0 % | measured (B:434; R:b1, R:b13, R:b14) |
| Whether an empty header shows a small speed | open; streamdeck-aquacomputer reports about 148 rpm on an unconnected QUADRO output (B:433) |
| Voltage swing on an empty header | none in reports a second apart (measured, R:b1, R:b13, R:b14). Faster swings open; the kernel driver's README says it may swing 0 to 12 V (reported, B:434) |

## Output to speed, voltage, current, power, torque

The device measures these; the fan decides the speed. A simulator needs a
fan model. Known points:

| Fact | Evidence |
|---|---|
| Fan voltage = supply voltage while the output is above 0 %; 0 V at 0 % | decoded from X: outputs at 32.87 % and 33.23 % read 12.16 V, supply 12.16 V; fan 8 at 0 % reads 0 V. Seen also P:64 (12.17 V both) |
| Supply voltage 12.16 to 12.17 V | seen (P:64; X) |
| Fan power word = voltage × current, floored to 0.01 W | decoded from X (12.16 V × 13 mA = 15.8 → 15) |
| Total current `0x77` = sum of fan currents; total power `0x79` = sum of fan powers | seen (P:65-66: 87 % and 86 % exact, 1 to 4 off in the rest); X exact: 30 mA, 32 |
| Torque = power / (rpm × 2π / 60), 0.01 Ncm, floored; 0 at 0 rpm | seen (P:70); X: 15 cW at 558 rpm gives 25. Not from the reported words alone: `status-01` fan 1 reads 14 cW at 478 rpm and torque 28, where the words give 27.97. The device works from finer readings; P:70 matched 154,285 of 155,904 readings (decoded) |
| Limits: 100 W all fans, 25 W per output | reported by the maker's product page (P:66) |
| X reference: fans 1 to 6 at 32.87 %: 558, 484, 486, 476, 487, 480 rpm; 13, 3, 3, 4, 4, 3 mA. Fan 7 (pump) at 33.23 %: 929 rpm, 0 mA | seen (X) |
| The pump output reads 0 mA: the D5 has its own supply | measured (R:e1, R:e2) |
| Fan 1 starts at 10 %, stops at 5 % | measured (B:151) |
| Fans 1 to 6 start at 10 %, not at 9 %; they turn at 6 % and stop at 5 % | measured (R:e1 to R:e3) |
| The D5 on output 7 reads about 800 rpm from 1 to 30 % and 4813 rpm at 100 %. At 0 % it runs at full speed | measured (R:e1, R:e2) |
| The speed word changes about once a second. A change above 100 rpm shows at once, a smaller one closes by 1/32 a second, in steps of about 2 rpm | measured, rule fitted (R:e1 to R:e4) |

Demo fan model (assumed, D:256-303, 856-910). The simulator's generic
headers follow parts of it. Its default headers are the measured hardware
([fidelity.md](../fidelity.md#fans-pump-and-water-plantpy)):

| Part | Rule |
|---|---|
| Full speed at 100 % | fans 1..8: 1680, 1450, 1380, 1335, 1465, 1360, 2780, 1500 rpm |
| Target speed | full speed × output, 0 if not turning or the header is empty (fan 8) |
| Smoothing | speed += (target − speed) × 0.3 per second; reading = speed + noise × 6, at least 0 |
| Start, stop | starts at output ≥ 10 %, stops at output ≤ 5 % |
| Speed signal | turning and 2 s since it started; or stopped but its reading still above 0 |
| Reading after a stop | held for 3 s, then 0 |
| No-speed mark | 5 s in a row with output above 0 and reading 0 |
| Current | 20 + 380 × output² mA above 0 %, else 0 (output as 0..1); 0 on the empty header |
| Voltage | 12.17 V above 0 %, else 0 |
| Power | current × 12.17 / 10, truncated, 0.01 W |
| Torque | current × 12.17 / 1000 / (rpm × 2π / 60) × 10000, truncated, only above 1 rpm |

The demo's current is far above X (61 mA against 3 to 13 mA at about 33 %).

## Rounding

| Rule | Evidence |
|---|---|
| Fitting truncates toward zero: out = min + trunc(c × (max − min) / 10000), a floor while min ≤ max | measured with minimum 60 % above maximum 40 %: controller 10.39 % gave 57.93 %, a floor would give 57.92 % (R:b14). Measured: controller 6.67 % with limits 20 % and 60 % gave 22.66 %, not 22.67 % (B:35). Decoded from X: 30.80 % gives 32.87 % (32.876), 31.17 % gives 33.23 % (33.234), limits 3 % and 100 %. Seen: 30.19 % gave 32.28 % (P:82). Decoded from Coldplate's two recorded reports ([golden.md](golden.md), `status-01`, `status-02`), limits 3 % and 100 % assumed: all 13 fitted outputs are floored; 27.34 % gives 29.51 % (29.5198), 27.37 % gives 29.54 % (29.5489) |
| Curve interpolation truncates the signed change from the left point toward zero. A fall of 601 over 100 steps takes 6 off after one step | measured (R:b13), decoded from X for a rise |
| Preset 3333 × 1.234 gave 4112. With offsets +7000 and −5000 at scale 1000 the output hit 10000 and 0 | measured (R:b9) |
| The model works in f32 and rounds the reported words to nearest (F:218-285, D:890, 901) | differs from the device by 0.01 % at times |

## Controller sources

| Source word | Meaning | Evidence |
|---|---|---|
| 0..3 | temperature sensors 1..4 | seen for 0, 1, 3 (P:157) |
| 4 | flow sensor | reported by open-aqua (P:172-174) |
| 5..20 | software sensors 1..16 | seen for 5, 6; rest assumed (P:157) |
| `0xFFFF` | none: falls back at once | seen (P:157); measured (B:164) |
| other values | open | |

**Temperature sensors.** `0x7FFF` = not connected (seen, P:62; X: sensors
2..4). Offsets at settings `0x0A + 2n`, signed 0.01 °C (seen, P:125).
Whether the reported value and the controller's input include the offset:
**open**. Whether the firmware reads a negative offset signed: **assumed**
(P:125). Coldplate takes ±15.00 °C, the kernel driver's limits (reported).

**Software sensors.**

| Rule | Evidence |
|---|---|
| Host sends bulk packet `0x04` with 16 signed values and 16 unit bytes, about once a second | seen (P:341-352) |
| The status report shows the value last supplied, whatever its unit | seen (P:63) |
| A controller reads the number as 0.01 °C | measured for units 3, 5 and 8 (R:b8), assumed for others |
| `0x7FFF` neither clears nor renews: the sensor keeps its last value until its own 15 s are over | seen (P:401) |
| No real value for 15.0 to 15.1 s: the sensor reports `0x7FFF`; a controller fed by it falls back | seen (P:400); measured (B:163) |
| `0x8000` and `0x7FFE` are taken as values | measured (R:b8) |
| Unit codes 3, 5 and 8 appear in status. For 3101 all three gave 5403 on the same curve | measured (R:b8) |
| At power-on: no value | seen (X: all 16 read `0x7FFF`); measured (B:196-198) |

Model (F:96-125, D:832): each value is kept with an age. A real value sets
age 0. The age grows by the time passed. At age ≥ 15000 ms the value is
dropped.

**Flow sensor.** Pulses per litre sit at settings `0x06` (seen). Coldplate
and the kernel driver take 10..1000 (reported). The correction factor sits
at `0x08`, 0.01 %, signed (seen, P:124). The Windows software's sensor choices only
set the pulses (seen, P:534-546). How pulses and correction give the flow:
**open**. With no flow meter the flow reads 0 (seen, P:67; X). The unit in
which a controller reads the flow: **open**; Coldplate assumes 0.1 l/h read
as 0.01 °C (P:175-178).

## Controller override

Bulk packet `0x0C`: input offset, output offset and output scale for
channels 0..9 (seen, P:404-421). Channels 0..7 are fans 1..8 (fan 8 seen,
others assumed). Channels 8 and 9 are the strips' brightness, scale only
(channel 8 seen, 9 assumed).

```text
curve, target: lay((controller(source + input_offset) + output_offset) * scale / 1000)
preset:        lay((preset + input_offset + output_offset) * scale / 1000)
lay(x) = clamp(trunc(x), 0, 100 %)    # R:b9
then fitted between minimum and maximum as usual (not for a preset)
```

| Preset | Override | Output | Evidence |
|---|---|---|---|
| 30 % | output offset 10 %, scale 2 | 80 % | measured (B:180) |
| 0 % | both offsets 20.8, scale 2 | 83.2 % | measured (B:181) |
| 0 % | input offset 20.8 alone, scale 2 | 41.6 % | measured (B:182) |

| Rule | Evidence |
|---|---|
| The status report echoes the override per fan at `0xE5 + 8n`, and the controller output with it, before fitting | seen (P:73-82) |
| The device keeps an override until told otherwise | measured (B:184-185); seen (P:424) |
| Not stored in the settings or names report | reported by aqdctl (P:424-427) |
| Gone after a power loss: neutral (0, 0, 1000) at power-on | assumed (B:185-187: every restart looked at was neutral; P:430: the device never lost power during an override) |
| A follower's own override is ignored | measured (B:123-124) |
| The strip blocks at `0x125`, `0x12D` hold the scale and the brightness lit, 0.01 % | assumed (P:83); X: 1000 and 10000 |
| Brightness reported with a scale laid over it | open (P:576) |
| Firmware below 1017 | Coldplate sends no override packet (A:35; S `versions.rs`: `OCTO_OVERRIDE_FROM = 1017`). What such firmware does with one: open |

## Alarms

| Alarm | Switch bit at `0x650` | Raised for | After | Evidence |
|---|---|---|---|---|
| Speed, fan n | n−1 (0..7) | the no-speed flag `0x08`; none at 0 % | with the flag, about 5 s; in the next report if the flag is already set | measured (B:220; R:b17); seen bits (P:303) |
| Temperature, sensor n | 8 + n−1 | value above the upper limit (signed 0.01 °C at `0x652 + 2n`) | about 2 s | measured (B:217; R:b18) |
| Temperature, sensor n | same | sensor not connected | about 2 s | measured (R:b17) |
| Flow | 12 | flow below the lower limit (0.1 l/h at `0x65A`) | open | measured without a flow meter only (B:219, 435) |

| Rule | Evidence |
|---|---|
| Status `0x137`: alarms raised now, same bits as the switches | seen (P:89); bits 7, 8, 10, 11 measured (R:b17, R:b18); flow bit assumed |
| Status `0x13B`: raised at least once since the device started; stays set until its switch is turned off | seen (P:90); measured (B:222-224; R:b17, R:b18) |
| No alarm changed any fan's or the pump's output | measured (B:225-226; R:b17) |
| An alarm drives the signal output | measured statement (B:226); the output itself not measured (B:432) |
| Above the limit is strict (`>`) | assumed (model, F:312). R:b18 could not tell: the reading drifted below the limit |
| Below the flow limit is strict (`<`) | assumed (model, F:319) |
| Negative limits read signed: −1.00 °C (`FF 9C`) raised sensor 1's alarm at 32.8 °C | measured (R:b18); written signed (seen, P:304) |
| Bits 13..15 | open; Coldplate treats a change there as unknown (P:303) |

Model (F:288-325): `now` bit set at once when the condition holds;
`seen = (seen | now) & switched`. It has no 2 s or 5 s delay, unlike the
device. A simulator should add the measured delays.

**Forgetting** (A:293-299). Coldplate writes the switch off without a save,
which clears the `0x13B` bit. After 5 s, once the status report leaves the
bit clear, it writes the switch back on. The device fact behind it: the
earlier bit clears when its switch goes off (measured, B:222-224).

**Signal output** at settings `0x64F` (seen, P:302). None measured: nothing
was connected (B:432).

| Value | Meaning |
|---|---|
| 0 | speed signal; off on alarm |
| 1 | power switch; 1 s pulse on alarm |
| 2 | on while an alarm is raised |
| 3 | on; off while an alarm is raised |

Whether it acts on alarms raised now or on the earlier word, and whether a
pulse comes per new alarm: **open**. Coldplate assumes it acts on alarms
raised now (A:400, 416). These count as acting:

- a new alarm;
- a fan at rest with its speed alarm on;
- a mode change while an alarm is raised;
- any change to mode 3;
- clearing the last raised alarm in mode 3.

## Profiles

| Rule | Evidence |
|---|---|
| The device holds only the active profile number, 1..4, at settings `0x65C` | seen for 1, 2, 3; 4 assumed (P:306) |
| The profiles' contents live on the host | seen (P:460-463, 530) |
| A switch is a whole settings write with the new number at `0x65C`, then the save. Before it the host sends the device query and reads the names | seen (P:465-467) |
| Choosing the active profile: query and names read, nothing written | seen (P:469-471) |
| The query `C8 64` answers 12 bytes with the active profile at byte 9 | seen (P:443-456) |
| The query reads the number from the settings in force | assumed (model, D:329-331); whether it gives the saved one before a save: open |
| The device does nothing else on a change of `0x65C` | assumed: nothing else is recorded |
| A global profile's load sends the query alone, as for a hotkey | seen (A:399) |
| The Windows software's service once wrote its default profile at its start, with a save, without reading first; three later starts wrote nothing | seen (P:473-477) |
| Profile 0 or above 4 | open |

Import by the Windows software: names report, 0.9 s later the settings
with the file's profile number, 3.85 s later the save (seen, P:518).

## Settings in force, the save, power loss

| Rule | Evidence |
|---|---|
| A settings write (feature `0x03`, whole report) takes effect at once | seen (P:94-95) |
| A names write (feature `0x08`, whole report) takes effect at once | seen (P:314-315) |
| Save: output report `02 00 00 00 02 00 00 00 00 34 C6` | seen (P:99-100) |
| The kernel driver sends the same save as a feature report after each settings write | reported, from its source (P:105) |
| The device acknowledges the save as feature report 2. The next status report shows the settings checksum | measured (R:b2). Persistence through power loss with this report type is open |
| The Windows software saves 3.73 to 3.99 s after its last settings write, and when its window closes | seen (P:104) |
| Coldplate saves 3.8 s after its last settings or names write | `session.rs` 4045, 4628; `coldplatectl` `main.rs` 1067. A:267-269 says names are saved at once; the code does not |
| The save keeps settings and names through a power loss, but not always | seen (P:107-115) |
| Power loss: unsaved settings writes gone, saved settings back | seen (P:112) |
| Power loss after a names write with no save: settings intact, names fall back to the factory names. Names earlier saves covered are lost too | seen; factory names assumed (P:333-334) |
| A save straight after a names write keeps the names | seen (P:336) |
| Whether a names save was taken: no status field shows it | open (P:335) |
| At power-on: saved settings and names; overrides neutral; no software sensor values | seen and assumed as above (B:192-198) |
| Start count `0x18` rises by 1 per start; uptime `0x14` restarts at 0 | seen (P:59-60) |
| A restart is a USB re-enumeration: Coldplate reopens the device | A:331-334 |
| On the measured host, its switch-off, restart and suspend to memory cut the device's 12 V | measured (B:192-197) |
| Controller state at power-on (running, I sum, D memory) | open; model: running, all 0 |

**Status `0x0F`, settings checksum** (seen, P:58, measured,
R:b1). After a save it shows the checksum of the settings in force, by the
next report (see "Timing"). After a write without a save it shows the
checksum of the settings in force before that write. That holds for each
of a row of unsaved writes: `119C`, `5C1F`, `8A9A` for three (R:b1). A
names write leaves it (R:b1). Whether a write stores the settings before it: open. X:
settings checksum `0x119C`, status `0x0F` `0x119C`. Coldplate warns when a
save does not show within 5 s (A:371).

```text
on settings write: status_0x0F = crc(settings in force before the write)   # measured
                   settings = new
on names write:    status_0x0F unchanged                                    # measured
on save:           flash = settings; names_flash = names
                   status_0x0F = crc(settings)    # in the next report
```

**Anomaly** (seen, B:200-207, P:113-114). Twice the device came up with
settings held weeks before, not the last saved: a pump curve from 5 %,
minimum 3 %. On 2026-11-26 after a restart (earlier that day about half an
hour without power) and on 2026-11-28 after a day off. Why: **open**.

**Operating seconds `0x1C`.** Rises by exactly 1200 each time the uptime
passes a multiple of 1200 s (seen, P:61). The total need not be a multiple
of 1200 (X: 53169021). Across a half-hour power cut it rose 7204 s over
9267 s (P:61). What happens to the partial 1200 s at a power cut: **open**.
Each device start adds 1, modulo 1200. This is decoded from three reports
with starts 4188, 4192 and 4222. In X, `status-01` and `status-02`, `0x1C`
− `0x18` modulo 1200 is 1199. Whether a start adds 1 or 1201 cannot be told
from these. The 7204 of P:61 (6 × 1200 + 4) fits four starts in that span.

## Value ranges, refusals, clamping

| Rule | Evidence |
|---|---|
| The device holds wider ranges than Coldplate's fields | B:236 |
| It takes P 30000, target 0 °C, sources at 327.67 °C | measured (B:67-94) |
| It takes reset time 0 and treats it as 1 | measured (B:98-99) |
| Signed temperatures in channel fields, read signed | seen and measured (P:181-185) |
| Unknown LED effects (`0x06`, `0x19`..`0x20`) are stored and read back unchanged, LEDs dark | reported by aqdctl (P:262) |
| A settings or names report with a wrong checksum | open |
| Mode above 10, source 21..`0xFFFE`, signal output above 3, profile outside 1..4, I or D above 32767 | open |
| P above 32767 is stored as written and interpreted as signed | measured (R:b14) |
| Minimum above maximum: stored and used as it is | measured (R:b14) |
| Overflow instead of clamping in the target controller | measured (see above) |
| Controller output kept 0..100 % | measured (B:51) |

Coldplate's own field ranges (B:246-260) are host limits, not device
refusals.

## Firmware-dependent behaviour

| Firmware | Behaviour | Evidence |
|---|---|---|
| 1 | update mode; Coldplate sends nothing | S `versions.rs` (`UPDATE_MODE = 1`); A:30 |
| below 1000 | not running; Coldplate sends nothing | A:30 |
| below 1017 | Coldplate sends no overrides; device behaviour open | A:35 |
| below 1019 | the maker's changelog lists USB connection fixes in 1018 and 1019 | reported (A:39) |
| 1019 | status `0x0F` read `0x0000` in the kernel driver repository's report | reported (P:58) |
| 1020 | aqdctl's dumps hold a sound bars LED source of 43 (`0x2B`) | reported (P:216) |
| 1021 | everything measured here | |

## RGBpx

Only what is written was measured; how effects look was not (no LEDs,
B:377-378, 436).

| Rule | Evidence |
|---|---|
| Brightness at `0x304`: percent × 2.55, rounded to nearest, half to even, as a binary float (1 % gives 3, 30 % gives 76, 50 % gives 127, 90 % gives 229) | seen (P:202) |
| `0x305` flags: `0x0002` = strips off. X: `0x0002` with the status still reporting 1000 and 10000 per strip | seen (P:203; X) |
| Twelve 70-byte LED controller records, 0..5 strip 1, 6..11 strip 2; 90 LEDs per strip | seen (P:204, 213) |
| Strip brightness override: channels 8, 9 of packet `0x0C`, scale only | seen for 8 (P:420-421) |
| Sound packets `0x0A`, 51 bytes, about 31 a second during playback, four bytes per controller | seen (P:291-296, W, wire.md 9.3) |
| Screen lighting packets `0x0B`, 364 bytes, about 31 a second per AMBIENTpx controller; the host computes the colours | seen (W, wire.md 9.5) |
| AMBIENTpx keeps its settings on the host; only its Background colour reaches the record, as colour 0 | seen (P:260, W) |

## How the demo drives the model

Port of D:116-182, 805-943. Useful as a reproducible test environment.

| Part | Rule |
|---|---|
| Tick | one status report a second; before the window opens 900 ticks of history |
| Order per tick | CPU noise, host noise, water noise, software sensor ages + 1000 ms, firmware step, alarms, then per fan: speed noise |
| Noise | xorshift32 (`x ^= x << 13; x ^= x >> 17; x ^= x << 5`), value (x >> 8) / 2^24 − 0.5; seed `0x2F6E2B1D` |
| Water (sensor 1) | water += noise × 0.06 + (33.5 − water) × 0.01, kept 20..45 °C; start 33.5 |
| Sensors 2..4 | not connected |
| Source mapping | 0 water; 5..20 software sensors as held / 100; all else none (so flow falls back) |
| Flow | 0 |
| Status fields | hardware 1000, firmware 1021, supply 12.17 V, start count 1, uptime +1 s per tick, operating seconds = floor(uptime / 1200 s) × 1200, settings checksum = that of the settings in force |
| Strips | scale from the override (start 1000), brightness 10000 |
| Save | does nothing; settings and names writes replace the whole report at once |
| Query | answers the active profile from the settings in force |
| Starting settings | fans 3 and 7 curve, fan 8 preset, others follow fan 3; minimum 3 %, maximum 100 %, fallback 100 %, chart 2000 rpm (fan 7 3000); target 35 °C, P 1400, I 1200, reset 4 s, hysteresis 0.2 K, startup 13.5 °C; curve point i at 10 + 2.33 i °C, power 3 + 87 × (i/15)^2.2 %; alarm limits 50 °C; 169 pulses per litre; flow limit 35 l/h; signal output 1; profile 1; brightness 255 |

## Not measured

| What | Source |
|---|---|
| The signal output in any mode | B:432 |
| A small speed on an empty header | B:433 |
| Voltage swing on an empty header | B:434 |
| The flow alarm with a flow sensor; its delay | B:435, 219 |
| How RGBpx effects look | B:436 |
| Which switch of single colour and flame makes brightness follow the data source | B:437 |
| How the device takes a limit away; name length of an LED controller; bar ends when dragged | B:438 |
| Curve controller running after power-on | B:440 |
| Factor D large enough to overflow | B:442 |
| Why a read 0 ms after a write was refused once, and why every feature request stalled after a write sent straight after another ([wire.md](wire.md) 3) | R:b6 |
| `>` or `>=` for the temperature alarm | R:b18 |
| Override lost at power loss | B:185-187; P:429-430 |
| Whether a write stores the settings before it | P:58 |
| Whether a names save was taken | P:335 |
| Factory names (only `Fan 5 `..`Fan 8 `, `Sensor 1`, slot 25 a space seen) | P:333 |
| Why the device twice came up with old settings | B:200-202 |
| The flow unit and the flow as a controller source with a meter | P:67, 175-178 |
| Temperature offsets read signed, and whether they apply to reports and controllers | P:125 |
| Profile 4 | P:306 |
| The flow bit in the status | P:89, 303 |
| Fans 2..7 setup records and channels 2, 4, 5, 6 beyond the mode | P:129-151 |
| Override channels 0..6 and 9 | P:418-421 |
| Strip brightness with a scale laid over | P:576 |
| Sound gain, trigger calculation and physical response | P:575, W |
| What the device does with screen packets `0x0B`, the AMBIENTpx Background colour, and packets that stop | W |
| Unknown byte `0x03` (`0x28`) and channel word +0x10 (`0x0001`) | P:122, 164 |
| Releasing interface 0 straight after a bulk packet makes feature requests fail with `EPROTO` | reported by open-aqua (P:432-441); not seen here |

## Checked

This page was checked against its sources on 2026-12-09.

- A:267-270 says Coldplate saves names at once. The code saves a names
  write 3.8 s later (`session.rs` 4045, 4628; `main.rs` 1067). "Settings
  in force" follows the code.
- Rounding: the two status reports in `fixtures/golden/vectors.json` add 13
  floored fitted outputs.
- Torque: one reading in `status-01` does not follow from the reported
  words.
- Operating seconds: the three known reports show +1 per start, modulo
  1200. The demo's rule (D:923) has no such step.
- The F, D, B and P lines cited for the model, the follower rule, the I
  unit wording and the alarm model match.
