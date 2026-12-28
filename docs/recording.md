# Record your device

Make a virtual copy of an Aqua Computer device you own and send it here as a pull request.
[What would help](coverage.md#what-would-help) lists the gaps. You need Linux and the device on USB.

| Way | What you get | What it takes |
|---|---|---|
| `python3 -m recorder --no-vm` | What the device says about itself | About two minutes per device |
| `python3 -m recorder` | Also every page of the Windows software and what each control writes | One to three hours, mostly without you, and [the things below](#what-it-needs) |
| [Coldplate Device Collector](https://github.com/sknowledge1/Coldplate/blob/main/collect_devices/README.md) 0.6.0 or newer | A recording from Linux or Windows. On Linux, after a yes for that device, also how it reacts to changed settings, which it puts back | One download, no Python, no virtual machine |

This page is about the recorder. It never writes to a device, so a run of the collector helps after it too. You can start with the
short way and run the full one later, as long as you keep the folder `local/`. If your recording was merged in between, only the pages are added.

## What it does

```sh
git clone https://github.com/sknowledge1/virtual_devices
cd virtual_devices
python3 -m recorder
```

It stops when it needs you. Run the same command again, and it goes on where it was. Add `--no-vm` each time for the
short way, which leaves out steps 3 and 4.

1. It shows what you agree to.
2. It reads each device for two minutes.
3. It installs Windows in a virtual machine, once.
4. For each device it installs the maker's software in a fresh copy of that Windows, opens every page and uses every control once.
   Of two devices with the same model and firmware only one goes through the pages.
5. It writes `fixtures/<model>-<firmware>/`, or the next free number such as `octo-1020-2`, plays the files back as a virtual device
   and compares them. It never replaces a folder.
6. It stops. **Nothing is public yet.** Look at the files. Then `python3 -m recorder send` opens the pull request with your GitHub login.

## Choose what to send

The recorder [compares](../fixtures/README.md#comparing-submissions) your recordings with those in your checkout and recommends
which to send. **SKIP** means the others already cover it. To send only some, name their folders:

```sh
python3 -m recorder send --only d5next-1027 highflow-1017-2
```

Without `--only` it sends every folder of the run. Use the same selection to update a submission, as another one uses another branch.
CI compares again with the latest state and flags duplicates and overwrites.

`send` needs `git` and GitHub's `gh`, logged in. It makes your fork, one commit and the pull request, and leaves your own branches
and local edits alone.

## Your device is only read

The recorder passes the device's answers to the virtual machine. What the Windows software writes stays in the recorder's memory, and
the software sees that copy from then on. So its pages work as usual, while the pump, the fans and every alarm stay as you set them.
The part that talks to the device, `recorder/usbfs.py`, has no call that writes to it, and the bridge asks only for descriptors and the reports the device
lists, without save commands. Tests check this. A device that sends no status by itself, such as an aquastream XT,
is asked for it once a second. However the recorder ends, a helper process gives the device back to Linux.

- The recorder never clicks a firmware update or a factory reset.
- Linux programs cannot reach a device while it is recorded. A pump or fan that follows one of the device's own sensors goes on as
  before. **One that follows a software sensor runs at its fallback power until the device is back.**
- **A LEAKSHIELD can press keys to shut the computer down.** While it is recorded, those keys reach the virtual machine and not your
  computer. Stay near it.

## What it needs

With `--no-vm` only Python 3.11 or newer and the device. For the pages also:

- an x86-64 computer with virtualization, 6 GB of free memory and 45 GB of disk space;
- QEMU with usb-redir, UEFI firmware for QEMU, `xorriso` and the `ssh` client.

| Distribution | Packages |
|---|---|
| Fedora | `qemu-system-x86 qemu-img qemu-device-usb-redirect edk2-ovmf xorriso` |
| Debian, Ubuntu | `qemu-system-x86 qemu-utils ovmf xorriso openssh-client` |
| Arch | `qemu-system-x86 qemu-img qemu-hw-usb-redirect edk2-ovmf libisoburn openssh` |

Windows is Microsoft's 90-day evaluation, the device software comes from its maker. Both run only inside the virtual machine. The
software registers the device with its maker online, as on any Windows computer.

## What becomes public

The folders you send, each with a README, and the updated [catalogue](coverage.md).
[Recorded devices](../fixtures/README.md) explains the files.

- Serial numbers of all connected devices become made-up ones such as `10000-00001` or `10000`. A report that holds half of a
  serial number is left out.
- Names the device stores for fans, sensors and profiles become `Name1`, `Name2` and so on. Pictures on a display are left out.
- **A name shown on a page of the Windows software can remain.** Usual words such as `Pump` or `Fan 1` normally stay.
- It stops if it finds a mail address in a file, or your user name, computer name or home folder in the device's settings, descriptors,
  first readings or a text field. It does not look for those three in the labels of the pages.
- `device.json` lists what was replaced in the device's reports and what is missing.

Nobody knows yet what every byte means. `local/recorder/names.txt` lists the texts still in the text fields, the feature reports and the
first reading of each status report. It leaves out later readings and the labels in `pages.jsonl`. It finds only Latin, Greek and
Cyrillic words, and can miss short ones and those with several
accented letters such as `Łódź` or `été`. So look through the files for your own names too, and hide one with:

```sh
python3 -m recorder pack --hide "that text"
```

After that, run `send` again to replace the commit. A name that was public once may stay readable on GitHub, so look **before** the first
`send`.

Raw reports, screen pictures and the virtual machine stay in `local/`, which git ignores. By it the recorder knows your unit again, and
without it makes a second folder. Delete it when the pull request is merged and you do not want to add pages.

## With an AI assistant

Give it this page. It needs no other file.

- Ask the person which way they want, or whether they take the collector instead. Its questions and every yes in it are theirs.
- Run `python3 -m recorder` in the background. It ends by itself when it is done or needs a person, and prints about 20 lines. If
  your tool tells you when a command ends, do not look before. Else run `python3 -m recorder status` every 15 minutes at most.
- When it stops, do what it says and run it again. Show the person the points to agree to, and wait for their answer before `--agree`.
- Leave commands with `sudo` to the person.
- Do not read files in `local/` or `fixtures/`. They are large. `status` and the texts it prints are enough.
- `python3 -m recorder look` saves the virtual machine's screen as a picture. Use it only when a step fails twice.
- Do not change the recorder to get past a stop. Report the message on the pull request or the issue, without serial numbers.
- At the end, show the person `local/recorder/names.txt` and ask what to hide. Run `python3 -m recorder send` only after they agree.

## If it stops for good

A device that cannot be finished does not hold up the others.

| What it says | What to do |
|---|---|
| Another program uses the device | Close Coldplate, liquidctl or other fan programs |
| The software does not show the device's pages | Say so on the issue. `python3 -m recorder pack` makes the files without the pages, which help too |
| A device sends no status report | It is left out. Say so on the issue |
| A folder already holds this recording and is part of the repository | Nothing. Your pull request was merged |
| Pages were left unfinished | Run it once more. It tries only those, then goes on without them |

`python3 -m recorder stop` stops the virtual machine.
