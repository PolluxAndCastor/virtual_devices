# QUADRO, firmware 1034

**Seen** on a real device on 2026-12-24, read with Coldplate's device collector 0.6.1 on Windows.
The serial number is replaced. Names are replaced by `Name1`, `Name2` and so on.
Bytes nobody can explain yet are published as read, because the owner agreed to that.

| File | What it holds |
|---|---|
| `device.json` | Model, firmware, report sizes, and what was replaced or left out |
| `usb-descriptors.bin`, `hid-report-descriptor-*.bin`, `string*.bin`, `bos.bin`, `msos20.bin` | What the device told the USB host |
| `feature-*.bin` | Its settings, names and other reports, as read |
| `status.jsonl` | 119 reports in 119 seconds: the first whole, then the bytes that changed |
| `pages.jsonl` | Pages of the Windows software X.96. A line `{"page": …}` starts a page, `of` is the entry chosen in its list. Then one line per thing: kind, text, x, y, width, height, state. Texts a person typed are `Text1` and so on |

Replaced or blanked: name (816 bytes), serial (4 bytes).
Not in this folder: original msos20.bin (Windows hides it, so the file is rebuilt from what Windows shows, with the right length), original hid-report-descriptor-1.bin (Windows hides it, so the file is rebuilt from what Windows shows, with the right length), pages.jsonl: dialogs, menus and choices (opening them could change a setting), pages.jsonl: other entries of RGBpx (only the entry the software showed was read).

The collector only read. How the device reacts to writes is **open**.
