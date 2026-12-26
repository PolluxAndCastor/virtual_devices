# D5 NEXT, firmware 1027, unit 2

**Seen** on a real device on 2026-12-24, recorded with `python3 -m recorder`.
The serial number is replaced by `10000-00001`. Names of fans, sensors and profiles are replaced by `Name1` and so on.

| File | What it holds |
|---|---|
| `device.json` | Model, firmware, unit, report sizes and places, and what was replaced or left out |
| `usb-descriptors.bin`, `hid-report-descriptor-*.bin`, `string*.bin`, `bos.bin`, `msos20.bin` | What the device told the USB host |
| `feature-*.bin` | Its settings, names and other feature reports, as read |
| `status.jsonl` | 120 status reports: the first whole, then the bytes that changed |
| `pages.jsonl` | The Windows software's pages and dialogs. A line `{"page": …}` starts a layout: `of` is the entry chosen in its list, `after` the button pressed before. Then one line per thing: kind, text, x, y, width, height, state |
| `settings.jsonl` | What each control does: the bytes it changed, its limits, what it shows or hides |
| `session.json` | What the software asked when it opened the device, commands it sent, controls left alone |

Pages: Pump, Fan, RGBpx, Sensors, Alarms, Display, Profiles, System. Controls used: 342, of which 253 changed the settings or names. Failed: 3.
Pages left unfinished: none.
Windows software: X.96.

The writes in `settings.jsonl` went to a copy in the recorder. How the device reacts to them is **open**.

Not in this folder:

- feature 0x0c: picture

Probably the same device as [unit 1](../d5next-1027/), read again a day later. This is **assumed**: the settings are
identical, and the starts and the operating time count on from there.
