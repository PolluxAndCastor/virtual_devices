# Compare guest edits

Use two Windows recordings and two Coldplate recordings of the same edit.
Each recording must come from a fresh virtual OCTO using the
[1021 fixture](../../fixtures/octo-1021/).
[Guest safety](../../docs/safety.md) applies during recording.
Attach only the virtual device and only inside the guest.
Keep the captures and comparison output in the ignored `local/` directory.

The command reads QEMU usbmon files offline with Python 3.11 or newer.
It opens no USB device and starts no guest.
You supply the recordings. The Windows software, guest disks, desktop
automation and recordings stay private.

| Argument | Change from the fixture |
|---|---|
| `preset` | Fan 8 power from 0 to 37% |
| `offset` | Sensor 1 offset from 0 to −0.50 K |
| `correction` | Flow correction from 0 to −0.50% |

## Record and compare

1. Follow the [Windows guest guide](../../docs/windows-guest.md) and
   [Linux guest guide](../../docs/linux-guest.md). Record the one virtual
   device with QEMU from attachment through the save.
2. Start with the fixture each time. Read settings and names. Make one
   change in the Windows software or through the Coldplate service.
   Wait for a settings report and a save. Finish recording before any
   other edit. Repeat separately on each platform.
3. Run from the repository root with two distinct captures per side.

```sh
python3 -m vm.comparison preset \
  --windows local/win-a.pcap local/win-b.pcap \
  --coldplate local/linux-a.pcap local/linux-b.pcap > local/candidate.json
```

The command rejects a different seed, unpaired control or bulk transfers,
a bad checksum, another outbound command or two different edits on one side.
It permits enumeration, the device query and the exact settings and save
requests used here. Each recorded read-back must agree with the edit.

The JSON gives both report hashes and every differing byte before the CRC.
Offsets count from the report ID at zero. Each entry includes the original,
requested and two observed values. The full report hashes include the CRC.
The [observed Windows edits](../../docs/windows-guest.md) explain why
unrelated settings can differ even when the requested value agrees.

Exit 0 means the edit passed. Exit 1 calls for review of differences or a
failed check. Exit 2 means the comparison could not run.
Keep a reviewed result for each field. Repeat the command with
`--expect local/reviewed-preset.json` to check later captures against it.
A changed report or a new difference then fails. A reviewed file cannot
excuse a wrong target, a Coldplate edit to another byte, a missing
Coldplate read-back or a save outside the timing window.

## Timing and recovery

The case ID stays the same across repeat runs with the same reports and
check results. Individual capture hashes, save delays and read-back times
remain in the output. Delays start at the settings request. The comparison
windows are 3,700–4,100 ms on Windows and 3,700–4,800 ms on Linux.
These are test tolerances for a single idle edit. They exclude saves on
close, sleep or another edit.

Recovery is **modelled**. The tool applies each observed settings report
to a new in-memory OCTO. It cuts virtual power before save and checks the
original reports. It retries, saves after the observed delay, restarts
and checks the edited report and unchanged names. It then restores the
original bytes, saves and checks both reports after another restart.
This tests the [simulator's persistence rules](../../docs/fidelity.md).
Physical power-loss behaviour remains open.

Run the synthetic capture tests with `python3 -m unittest vm.comparison.test_comparison`.
