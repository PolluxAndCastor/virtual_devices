# Record your device

This page shows how to make a virtual copy of an Aqua Computer device you own, and how to send it here as a pull request.
Check [what would help](coverage.md#what-would-help) first. You need Linux and the device on USB.

**No room for a virtual machine, or no Linux?** Take the
[Coldplate Device Collector](https://github.com/sknowledge1/Coldplate/blob/main/collect_devices/README.md),
version 0.6.0 or newer. It is one download without Python. On Linux it can also test how a device reacts, after a yes for
that device. Such a test changes settings and puts them back. The recorder never writes to a device, so a run of the
collector helps after it too.

This page is about the recorder. Choose one of two ways:

| Command | What you get | What it takes |
|---|---|---|
| `python3 -m recorder --no-vm` | What the device says about itself | About two minutes for each device. No virtual machine, no Windows |
| `python3 -m recorder` | The same, and every page of the Windows software with what each control writes | One to three hours in which the computer mostly works alone, and [the things below](#what-it-needs) |

You can start with the first and run the second later, as long as you keep the folder `local/`. If your
recording was merged in between, only the pages are added to it.

## What it does

One command does everything it can by itself and stops when it needs you. Add `--no-vm` each time
for the short way, which leaves out steps 3 and 4:

```sh
git clone https://github.com/sknowledge1/virtual_devices
cd virtual_devices
python3 -m recorder
```

Run the same command again after each stop. It goes on where it was.

1. It shows what you agree to.
2. It reads each device for two minutes.
3. It installs Windows in a virtual machine, once.
4. For each device it installs the maker's software in a fresh copy of that Windows, opens every page and uses every control once.
5. It writes `fixtures/<model>-<firmware>/`, plays the files back as a virtual device and compares them.
   If that folder exists, yours gets the next number, such as `octo-1020-2`. No existing folder is replaced.
6. It stops. Nothing is public yet. Look at the files, then `python3 -m recorder send` opens the pull request with your GitHub login.

Two devices of one model with the same firmware get a folder each, but only one goes through the pages.

## Choose what to send

The recorder [compares](../fixtures/README.md#comparing-submissions) the prepared recordings with
the copies in your checkout. Prefer ones that fill gaps. A **SKIP** recommendation leaves your
copy alone. When only some folders add evidence, give their names without the `fixtures/` prefix.

```sh
python3 -m recorder send --only d5next-1027 highflow-1017-2
```

With no selection, `send` includes every folder from the run. Use the same selection when
updating a submission. A different selection uses a different branch. CI compares the submission
with the latest PR base. It flags duplicates and overwrites even if your checkout is older.

## Your device is only read

The recorder passes the device's answers to the virtual machine.
It keeps everything the Windows software writes in its own memory and shows it that copy from then on.
So the pages work as usual, while the pump, the fans and every alarm stay as you set them.
`recorder/usbfs.py` has no call that writes to a device, and the bridge asks it only for descriptors and
the reports the device lists. Tests check both.
While it reads a device it leaves out a report that is a save command. A device that sends no status by
itself, such as an aquastream XT, is asked for it once a second.
However the recorder ends, a small helper process gives the device back to Linux.

- The recorder never clicks a firmware update or a factory reset.
- Linux programs cannot reach a device while it is recorded. A pump or fan that follows one of the device's own sensors goes on as before. One that follows a software sensor runs at its fallback power until the device is back.
- A LEAKSHIELD can press keys to shut the computer down. While it is recorded, those keys reach the virtual machine and not your computer. Stay near it.

## What it needs

With `--no-vm` it needs only Python 3.11 and the device. The rest is for the pages:

- An x86-64 computer with virtualization, 6 GB of free memory and 45 GB of disk space
- QEMU with its usb-redir device, UEFI firmware for QEMU, `xorriso` and the `ssh` client

| Distribution | Packages |
|---|---|
| Fedora | `qemu-system-x86 qemu-img qemu-device-usb-redirect edk2-ovmf xorriso` |
| Debian, Ubuntu | `qemu-system-x86 qemu-utils ovmf xorriso openssh-client` |
| Arch | `qemu-system-x86 qemu-img qemu-hw-usb-redirect edk2-ovmf libisoburn openssh` |

Windows comes from Microsoft as a 90-day evaluation. The device software comes from its maker.
Both work only inside the virtual machine. The software registers the device with its maker online, as on any Windows computer.

## What becomes public

The selected recording folders and the generated [coverage catalogue](coverage.md). Each folder has a README, and
[Recorded devices](../fixtures/README.md) explains them.

- Serial numbers of all connected devices become made-up ones such as `10000-00001`, or `10000` for a device with one word.
- Names the device stores for fans, sensors and profiles become `Name1`, `Name2` and so on.
- A name shown on a page of the Windows software can remain. The recorder normally keeps usual words such as `Pump` or `Fan 1` there.
- Pictures on a display are left out.
- A report in which the recorder finds half of a serial number is left out.
- It stops if it finds a mail address in a file. It also stops if it finds your user name, your computer's name or your home folder
  in the device's settings, descriptors or first readings, or in a text field. It does not look for those three in the labels of the pages.
- `device.json` lists each place that was replaced in the device's reports, and what is missing.

Nobody knows yet what every byte means. `local/recorder/names.txt` lists the texts that are
still in the text fields, in the feature reports and in the first reading of each status report.
It leaves out later readings and the labels in `pages.jsonl`. It finds most words of three
letters or more in Latin, Greek and Cyrillic script. A short one with several accented letters,
such as `Łódź` or `été`, can be missing, so look through the files for your own names too. Hide one with:

```sh
python3 -m recorder pack --hide "that text"
```

The raw reports, pictures of the screen and the virtual machine stay in `local/`, which git ignores.
The recorder looks up a retained capture by its private USB string. New folders for devices
with a serial get random names. Older folders still work when the USB string is available.
The catalogue and comparison never use the private files to identify a unit.
Delete that folder when the pull request is merged and you do not want to add the pages later. Without
it the recorder does not know your unit again and makes a second folder for it.

`send` needs `git` and GitHub's `gh`, logged in. It makes your fork, one commit and the pull request.
It generates the catalogue from the public files in that commit without staging your local edits.
Your own branches stay as they are. After another `pack --hide`, run `send` again to replace the commit.
A name that was already public may stay readable on GitHub, so look before the first `send`.

## With an AI assistant

Give it this page. These rules keep it cheap and safe:

- Ask the person which of the two ways they want, or whether they take the collector instead. Its questions and every yes in it are theirs.
- Run `python3 -m recorder` in the background. It ends by itself when it is done or needs a person, and prints about 20 lines in all. If your tool tells you when a command ends, do not look before. Else run `python3 -m recorder status` every 15 minutes at most.
- When it stops, do what it says and run it again. Show the person the points to agree to, and wait for their answer before `--agree`.
- Leave commands with `sudo` to the person.
- Do not read files in `local/` or `fixtures/`. They are large. `status` and the texts it prints are enough.
- `python3 -m recorder look` saves the virtual machine's screen as a picture. Use it only when a step fails twice.
- Do not change the recorder to get past a stop. Report the message on the pull request or the issue, without serial numbers.
- At the end, show the person `local/recorder/names.txt` and ask what to hide. Run `python3 -m recorder send` only after they agree.

## If it stops for good

A device that cannot be finished does not hold up the others. They get their folders, and it says what is left.

| What it says | What to do |
|---|---|
| Another program uses the device | Close Coldplate, liquidctl or other fan programs |
| The software does not show the device's pages | Say so on the issue. `python3 -m recorder pack` makes the files without the pages, and they are useful too |
| A device sends no status report | The recorder leaves it out. Say so on the issue |
| A folder already holds this recording and is part of the repository | Nothing. Your pull request was merged |
| Pages were left unfinished | Run it once more. It tries only those pages, then goes on without them |

`python3 -m recorder stop` stops the virtual machine. `python3 -m recorder pack` makes the public files from what is there.
