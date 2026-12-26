# LEAKSHIELD, firmware 1022, unit 2

**Seen** on a real device on 2026-12-24, recorded with `python3 -m recorder`.
The serial number is replaced by `10000-00003`. Names of fans, sensors and profiles are replaced by `Name1` and so on.

| File | What it holds |
|---|---|
| `device.json` | Model, firmware, unit, report sizes and places, and what was replaced or left out |
| `usb-descriptors.bin`, `hid-report-descriptor-*.bin`, `string*.bin`, `bos.bin`, `msos20.bin` | What the device told the USB host |
| `feature-*.bin` | Its settings, names and other feature reports, as read |
| `status.jsonl` | 240 status reports: the first whole, then the bytes that changed |

Probably the same device as [unit 1](../leakshield-1022/), read again a day later. This is **assumed**: the settings are
identical, and the starts and the operating time count on from there. This reading also has feature 0x05.
