# Recorded devices

Each folder with a `device.json` is a copy of one real unit, made as [Record your device](../docs/recording.md) shows. `octo-1021/` and
`golden/` are older and made by hand. [Running the simulator](../docs/running.md) shows how to play and check them,
[Recording coverage](../docs/coverage.md) what they cover.

A folder is called `<model>-<firmware>`, and `<model>-<firmware>-<unit>` from the second unit on. Newer collectors make the unit from the
day and four random digits, such as `2612254821` for 25 December 2026. The player reads model, firmware and unit from `device.json`, not from
the name.

## Comparing submissions

```sh
python3 -m virtual_devices compare fixtures/highflow-1017-2              # one folder with its peers here
python3 -m virtual_devices compare --base local/base/fixtures --summary  # all changes against another checkout, as CI does
```

| Result | Meaning |
|---|---|
| **KEEP** | New model, firmware or unit that adds coverage |
| **KEEP + INVESTIGATE** | New USB descriptors, report layouts, or other answers to the same test, step and write. Conditions may differ |
| **SUPPLEMENT** | Adds missing evidence to an unchanged recording, from the same recording or a later collector run on the device. Verify that: no identity is inferred |
| **SKIP** | The others together cover it. If a reviewer confirms independent evidence, keep just a reference to the public submission: `--independent` with that one folder then says **CORROBORATE** |
| **REVIEW** | Readings or changed feature reports need interpretation |
| **BLOCK** | Fails: an exact duplicate, or an overwrite of an existing file, `device.json` and folders made by hand included. A README may change and missing files may be added |

Only BLOCK is binding. A duplicate has the same model, firmware, layout and captured files, whatever its README, unit or date.

The comparison uses **seen** descriptors, settings, report IDs, page layouts and control counts, and the fields the
[models](../docs/models.md) **decode**. USB serial strings, names, the display report `0x0c`, private settings bytes, checksums that follow from a
change, labels, times and counters add no coverage. A sample adds coverage if it is further from every other than 5 l/h, 0.5 °C, 100 rpm, 1 percentage
point, 5 mbar or 10 ml. A period must differ by more than 10 % and 5 ms. These thresholds are **assumed**, and so is the 50 to 150 l/h
gap in the wishlist. A stopped output may have a fan connected. Wiring, undecoded fields, and whether two devices respond differently over time are **open**.

## Files

| File | What it holds |
|---|---|
| `device.json` | What the player needs to know, and what was replaced or left out |
| `usb-descriptors.bin` | The device descriptor, then the configuration |
| `string<n>.bin`, `bos.bin`, `msos20.bin`, `hid-report-descriptor-<n>.bin` | The other descriptors, if the device has them |
| `feature-<id>.bin` | A feature report, the ID in hex |
| `status.jsonl` | The reports the device sent, or its answers when asked for the status |
| `reactions.jsonl` | What it did after test writes |
| `fit.json` | Numbers for a model of its outputs, made by `fit --write` |
| `pages.jsonl` | The pages of the Windows software |
| `settings.jsonl` | What each control does: the bytes it changed, its limits, what it shows or hides. The writes went to the recorder's copy, not to the device |
| `session.json` | What the software asked when it opened the device, commands it sent, controls left alone |

Every offset counts from the report ID.

### device.json

Format 1 has only the keys marked 1 and no list of what was replaced. The player works the others out. New folders are format 2.

| Key | Format | Meaning |
|---|---|---|
| `name`, `product` | 1 | USB product name and product ID |
| `firmware`, `firmware_offset` | 1 | The number, and where the status carries it. Null if unknown |
| `interface`, `reports` | 1 | The interface with the device's own reports. For each interface `[kind, id, length]`, kind 1 input, 2 output, 3 feature |
| `serial_offset` | 1 | Where the status carries the serial number |
| `save_kind`, `software`, `recorded`, `statuses` | 1 | `output` or `feature`, version of the Windows software, date, number of status reports |
| `format`, `model`, `unit` | 2 | `2`, a key from `python3 -m virtual_devices list`, the number of the unit |
| `serial_size`, `byteorder` | 2 | Two or four bytes, `big` or `little` |
| `status` | 2 | `kind` is `input` if it comes by itself, `feature` if it must be asked for. `id`. `period_ms` is the median time between two |
| `settings`, `names` | 2 | Their feature report IDs, or null |
| `save` | 2 | `kind` and `data` of the save command, or null |
| `checksum` | 2 | `crc16_usb` if the recorded settings have a valid one, else `none` |
| `counters` | 2, optional | Fields that count on by themselves: `offset`, `size`, `step_ms`. The player uses its own table and the reports |
| `packets` | 2, optional | Packets the model is known to accept: `kind` `bulk` or `output`, `id`, `length` |
| `changed` | 2 | Each replaced or blanked place in the device's reports. `why` is `serial`, `key`, `name`, `picture` or `unexplained` |
| `missing` | 2 | What was not read or left out, and why |
| `made_with` | 2 | The program that made the folder |

### pages.jsonl

A line `{"page": …}` starts a page or layout. `of` is the entry chosen in its list, `after` the button pressed before. Then one line per thing:
kind, text, x, y, width, height and, for some, its state. Some names and texts are replaced by `Name1`, `Text1` and so on.

### status.jsonl

One line per report: `[ms, what]`, or `[ms, what, id]` for one other than the status. `what` is the whole report as hex, or the runs
`[[offset, hex], …]` that changed since the last line with the same ID.

### reactions.jsonl

The first line is `{"reactions": 1, "collector": "<version>", "recorded": "<date>"}`. Then one line per write, in the order sent.
[The player answers from it](../docs/models.md#writes).

| Key | Meaning |
|---|---|
| `test`, `step`, `at` | Name of the test, step counted from 1 in each test, ms since the first write |
| `write` | A feature report as `{"kind": "feature", "id", "runs": [[offset, old, new], …]}` against `feature-<id>.bin`, without the checksum. `[]` is the folder's own report. Anything else whole, as `{"kind": "bulk" or "output", "id", "data"}`, also a feature report the folder has no file of, such as a save |
| `answer`, `took` | `ok`, `refused` or `none`, and the ms until it came |
| `read` | `same`, `none` if it was not read back, or `[[offset, written, read], …]` where the device kept something else |
| `status` | `[ms since the write, what]` as in `status.jsonl`. Only the first of the file is whole, and `[]` is the same report again |

`tests/vectors/reactions/octo-1099/` is a small made-up folder with every kind of line. `steps.json` beside it holds the same steps with whole reports in
hex, to compare another program that writes the file.

### fit.json

A [model, not a recording](../docs/models.md#fitted-numbers). Powers are in 0.01 %, speeds in rpm, currents in 0.5 mA.

| Key | Meaning |
|---|---|
| `fit`, `model` | `1`, and the model from `device.json` |
| `reading_share` | The shown speed goes 1/n of the way to a new one each second, if it is less than 100 rpm off |
| `sensor_kept_ms` | How long the device keeps a software sensor nobody sends |
| `outputs` | For each output null, or its `kind`. A `fan` has `powers`, `rpm` and `half_ma` as three lists, `starts` and `stops`, `stalled` for the current when it stands, and its `motion`. A `pump` has the lists, `unpowered` for its speed at 0 %, `settles_s` and `rpm_per_s` |
| `fitted_error` | Mean error per output over steps, holds and boost |
| `jumps_error` | `mean` and `largest` error per output over the jumps test, and the same for a speed that stays as before the write |
| `rules` | For each control rule of the OCTO `holds`, `does not hold`, `open` or `not tested` |
| `assumed` | What the tests did not show, and what is taken instead |

## Setups

A file `setups/<folder>+<folder>.json` names the devices of one person. The player reads only the folders. The rest is what the person said.

| Key | Meaning |
|---|---|
| `format`, `recorded`, `collector`, `system` | `1`, date, version, `linux` or `windows` |
| `devices` | For each device `folder`, and if answered `outputs` (for each `fan`, `pump`, `shared` for a pump and fans on one output, `empty` or `unsure`) and `said` (`alarms`, `display`, `light`, `sensors`, `flow`, `strips`, `signal`) |
| `aquabus` | `{"from", "to", "said"}`, counting `devices` from 0 |

## Private data

No folder holds a real serial number or device key. Serials are `10000-00001` and so on, or `10000`, `10001` for a device with one word. In format 2 stored
names are replaced. The recorder and the collector leave out pictures on a display. A name shown on a page of the Windows software can remain.
The three folders of format 1 still have the names and pictures of their owner's devices. [The test vectors](../tests/vectors/mask.json) state the rules.
