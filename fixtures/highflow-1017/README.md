# high flow NEXT, firmware 1017

**Seen** on a real device on 2026-12-22, recorded with `python3 -m recorder`.
The serial number is replaced by `10000-00001`.

| File | What it holds |
|---|---|
| `device.json` | Product ID, firmware, report sizes |
| `usb-descriptors.bin`, `hid-report-descriptor-*.bin`, `string*.bin`, `bos.bin`, `msos20.bin` | What the device told the USB host |
| `feature-*.bin` | Its settings, names and display reports, as read |
| `status.jsonl` | 120 status reports: the first whole, then the bytes that changed |
| `pages.jsonl` | The Windows software's pages and dialogs. A line `{"page": …}` starts a layout: `of` is the entry chosen in its list, `after` the button pressed before. Then one line per thing: kind, text, x, y, width, height, state |
| `settings.jsonl` | What each control does: the bytes it changed, its limits, what it shows or hides |
| `session.json` | What the software asked when it opened the device, commands it sent, controls left alone |

Pages: none. Controls used: 0, of which 0 changed the settings or names. Failed: 0.
Pages left unfinished: none.
Windows software: not run.

The writes in `settings.jsonl` went to a copy in the recorder. How the device reacts to them is **open**.
