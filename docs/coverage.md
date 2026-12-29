# Recording coverage

Check what your setup would add before you [record a device](recording.md).
Keep recordings that add coverage. [Compare a submission](../fixtures/README.md#comparing-submissions)
to see what differs from the recordings already here.

## What would help

Use the read-only recorder on your existing setup. Leave firmware, wiring and settings alone.
Priorities are **assumed** for review. Missing data may be unavailable on a particular unit.

| Priority | Model | Useful contribution |
|---|---|---|
| High | AMPINEL, aquaduct mark II / III, aquaduct mark IV / V, aquaero 4, aquaero 5, aquastream ULTIMATE, aquastream XT, farbwerk 360, farbwerk USB, high flow USB, mps flow 100, poweradjust 3, tubemeter | First recording of each model |
| High | aquaero 6 2104 | Control mappings from the Windows software |
| High | high flow NEXT 1017 | Control mappings from the Windows software |
| High | high flow NEXT 1017 | An existing setup with an external temperature probe |
| High | LEAKSHIELD 1022 | Windows software pages and controls if already accessible |
| High | OCTO 1020 | Control mappings from the Windows software |
| High | QUADRO 1034 | Control mappings from the Windows software |
| High | VISION 1018 | Missing features 0x05, 0x07, 0x09, 0x0a, if returned by the recorder |
| High | VISION 1018 | Control mappings from the Windows software |
| Medium | high flow NEXT 1017 | An existing setup in the gap from 50 to 150 l/h |
| Medium | LEAKSHIELD 1022 | An existing setup with a flow feed |
| Medium | Any model | Other firmware already installed or an unrepresented configuration |
| Low | Covered conditions | Independent confirmation with a public reference, without a repeat upload |

## Recorded units

Each link points to one **seen** recording. Unit numbers are local playback choices.
Pages count layouts, including alternative states. Controls include dialogs. Changes count
controls that altered the recorder's copy. Only separate reaction files describe responses
to writes. A dash means there is no such evidence in this recording.

| Model | Firmware | Unit | Status reports | Settings | Pages | Controls | Changes | Distinct reaction steps |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [aquaero 6](../fixtures/aquaero6-2104/) | 2104 | 1 | 120 | 2707 B | 20 | — | — | — |
| [D5 NEXT](../fixtures/d5next-1027/) | 1027 | 1 | 121 | 809 B | 45 | 378 | 278 | — |
| [D5 NEXT](../fixtures/d5next-1027-2/) | 1027 | 2 | 120 | 809 B | 45 | 379 | 278 | — |
| [D5 NEXT](../fixtures/d5next-1027-3/) | 1027 | 3 | 120 | 809 B | — | — | — | — |
| [high flow NEXT](../fixtures/highflow-1017/) | 1017 | 1 | 120 | 682 B | 20 | — | — | 15 |
| [high flow NEXT](../fixtures/highflow-1017-2/) | 1017 | 2 | 121 | 682 B | — | — | — | — |
| [LEAKSHIELD](../fixtures/leakshield-1022/) | 1022 | 1 | 241 | 750 B | — | — | — | — |
| [LEAKSHIELD](../fixtures/leakshield-1022-2/) | 1022 | 2 | 240 | 750 B | — | — | — | — |
| [OCTO](../fixtures/octo-1020/) | 1020 | 1 | 121 | 1631 B | 33 | — | — | 51 |
| [QUADRO](../fixtures/quadro-1034/) | 1034 | 1 | 119 | 961 B | 28 | — | — | — |
| [VISION](../fixtures/vision-1018/) | 1018 | 1 | 241 | 989 B | 23 | — | — | 1 |

## Earlier OCTO evidence

The [manual OCTO 1021 dump](../fixtures/octo-1021/) holds **seen** descriptors, settings
and one status report. The [bench](../bench/README.md) documents **measured** responses
including fan and pump speed changes. [Golden vectors](fidelity.md#evidence-and-sources) include test cases
with their own evidence marks. These sources are separate from the recorder inventory.

## Reading the data

Intervals are **measured** between status reports. Ranges are **decoded** from the
[model layouts](models.md), including **reported** fields. Endpoints describe each
recording separately. Intermediate values may never have occurred. Zero rpm does not
establish that a header is empty. Name reports and display report `0x0c` are not in feature lists.
Missing features are advertised on the primary interface but absent from the capture.
A report left out because it is private does not count as missing.
See [simulated behaviour and its limits](fidelity.md) for the OCTO and [models](models.md)
for other profiles. Unmeasured responses remain **open**.

### aquaero 6 2104 · unit 1 · hardware 6000

Median interval 1000 ms. Observed intervals 988–1016 ms.
Status ID 0x01. Feature reports 0x0b.

**Operating ranges**

Readings remain **open**.

### D5 NEXT 1027 · unit 1

Median interval 1009 ms. Observed intervals 96–1013 ms.
Status ID 0x01. Feature reports 0x03.

**Configuration**

- Fan — preset, limits 5–100%
- Pump — preset, limits 0–100%

**Operating ranges**

- Water — 30.14–30.37 °C
- Flow — 0 l/h
- Fan — 0 rpm
- Pump — 2702–2708 rpm

### D5 NEXT 1027 · unit 2

Median interval 1009 ms. Observed intervals 1007–1013 ms.
Status ID 0x01. Feature reports 0x03.

**Configuration**

- Fan — preset, limits 5–100%
- Pump — preset, limits 0–100%

**Operating ranges**

- Water — 29.77–29.87 °C
- Flow — 0 l/h
- Fan — 0 rpm
- Pump — 2700–2706 rpm

### D5 NEXT 1027 · unit 3

Median interval 1009 ms. Observed intervals 1008–1013 ms.
Status ID 0x01. Feature reports 0x03.

**Configuration**

- Fan — curve, limits 5.19–100%
- Pump — preset, limits 0–100%

**Operating ranges**

- Water — 29.84–29.97 °C
- Flow — 0 l/h
- Fan — 675–682 rpm
- Pump — 2696–2702 rpm

### high flow NEXT 1017 · unit 1

Median interval 1011 ms. Observed intervals 944–1013 ms.
Status ID 0x01. Feature reports 0x03.

**Configuration**

- Water offset — -1.40 °C
- Probe offset — 0.00 °C

**Operating ranges**

- Flow — 178.7–179 l/h
- Water — 23.57–23.68 °C
- External probe — absent
- Quality — 100 %

Recorded reaction tests include flow, limits, name, offset, restore, store.

### high flow NEXT 1017 · unit 2

Median interval 1009 ms. Observed intervals 524–1013 ms.
Status ID 0x01. Feature reports 0x03.

**Configuration**

- Water offset — 0.00 °C
- Probe offset — 0.00 °C

**Operating ranges**

- Flow — 32.7–32.8 l/h
- Water — 30.53–30.68 °C
- External probe — absent
- Quality — 100 %

### LEAKSHIELD 1022 · unit 1

Median interval 500 ms. Observed intervals 364–505 ms.
Status ID 0x01. Feature reports 0x03.
Missing feature reports 0x05.

**Operating ranges**

- Pump feed — absent
- Flow feed — absent
- Gauge pressure — 83.5–83.8 mbar
- Target — 80 mbar
- Filled — 174 ml
- Capacity — 470 ml

### LEAKSHIELD 1022 · unit 2

Median interval 500 ms. Observed intervals 499–505 ms.
Status ID 0x01. Feature reports 0x03, 0x05.

**Operating ranges**

- Pump feed — absent
- Flow feed — absent
- Gauge pressure — 74.6–80.6 mbar
- Target — 80 mbar
- Filled — 174 ml
- Capacity — 470 ml

### OCTO 1020 · unit 1 · hardware 1000

Median interval 1009.5 ms. Observed intervals 480–1013 ms.
Status ID 0x01. Feature reports 0x03.

**Configuration**

- Output 1 — curve, limits 5–100%
- Output 2 — follow 1, limits 5–100%
- Output 3 — follow 1, limits 5–100%
- Output 4 — follow 1, limits 5–100%
- Output 5 — preset, limits 5–100%
- Output 6 — curve, limits 5–100%
- Output 7 — follow 1, limits 5–100%
- Output 8 — preset, limits 5–100%

**Operating ranges**

- Temperature 1 — 24.44–24.53 °C
- Temperature 2 — 24.83–24.93 °C
- Temperature 3 — 22.45–23.42 °C
- Temperature 4 — 24.93–25.09 °C
- Output 1 — 503–511 rpm
- Output 2 — 529–533 rpm
- Output 3 — 515–525 rpm
- Output 4 — 506–516 rpm
- Output 5 — 0 rpm
- Output 6 — 723–725 rpm
- Output 7 — 573–575 rpm
- Output 8 — 4817–4819 rpm

Recorded reaction tests include drives, expiry, range, restore, steps, store.

### QUADRO 1034 · unit 1

Median interval 1008.5 ms. Observed intervals 1008–1013 ms.
Status ID 0x01. Feature reports 0x03.

**Configuration**

- Output 1 — preset, limits 5–100%
- Output 2 — preset, limits 5–100%
- Output 3 — preset, limits 5–100%
- Output 4 — preset, limits 5–100%

**Operating ranges**

- Temperature 1 — absent
- Temperature 2 — absent
- Temperature 3 — 22.65–23.33 °C
- Temperature 4 — 30.63–31.22 °C
- Output 1 — 1279–1287 rpm
- Output 2 — 718 rpm
- Output 3 — 726–746 rpm
- Output 4 — 301 rpm

### VISION 1018 · unit 1

Median interval 500 ms. Observed intervals 428–504 ms.
Status ID 0x01. Feature reports 0x03.
Missing feature reports 0x05, 0x07, 0x09, 0x0a.

**Operating ranges**

Readings remain **open**.

Recorded reaction tests include same.

Generated with `python3 -m virtual_devices coverage --write`.
