# LEAKSHIELD, firmware 1022

**Seen** on a real device on 2026-12-23, recorded with `python3 -m recorder`.
The serial number is replaced by `10000-00001`. Names of fans, sensors and profiles are replaced by `Name1` and so on.

| File | What it holds |
|---|---|
| `device.json` | Model, firmware, unit, report sizes and places, and what was replaced or left out |
| `usb-descriptors.bin`, `hid-report-descriptor-*.bin`, `string*.bin`, `bos.bin`, `msos20.bin` | What the device told the USB host |
| `feature-*.bin` | Its settings, names and other feature reports, as read |
| `status.jsonl` | 241 status reports: the first whole, then the bytes that changed |

Repacked from the serial-masked recording its owner sent.
Feature 0x05 was absent from the original recording. The picture in feature 0x08 is blanked.
