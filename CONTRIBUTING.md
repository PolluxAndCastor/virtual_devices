# Contributing

This page says how to send a change to virtual_devices.

Read [Safety](docs/safety.md) first. Its rules hold for every change and every test run.

## Code

Python 3.11 or newer, standard library only.
[Design](docs/design.md) says where each part lives.
Run the tests before you send a change ([Testing](docs/testing.md)):

```sh
python3 -m unittest
```

## Evidence

Every behaviour carries its source, marked **seen**, **measured**, **reported**, **decoded**, **assumed** or **open**.
The marks follow Coldplate's protocol notes. [OCTO behaviour](docs/spec/behaviour.md#evidence-and-sources) says what each one means.
[Fidelity](docs/fidelity.md) lists each behaviour with its mark.

What was never measured on the real device is modelled, and says so.
A test that holds bytes says where they were recorded.

## Words and data

- Never name the manufacturer's Windows software. Say "the Windows software".
- No real serial numbers or personal details in tracked files. The virtual OCTO's serial is `10000-00001`.
- Large or private files, such as VM images and captures, go in `local/`, which git ignores.

## Commits

A commit title names the area, then what holds now:

```text
usbredir: answers the hello
```

## Device data

Check the [contribution wishlist](docs/coverage.md#what-would-help) for gaps your setup could fill. [Record it](docs/recording.md) with one command.
The recorder reads the device, walks its pages in the Windows software and prepares the pull request.
The Coldplate Device Collector does so without a virtual machine and can test how the device reacts.
A pull request with a recording only adds files: its own folders under `fixtures/` and, from the collector, one file in `setups/`.
The recorder adds the regenerated `docs/coverage.md` too.
The recorder [lets you choose folders](docs/recording.md#choose-what-to-send) and generates the
catalogue when you send. For a manual PR, run `python3 -m virtual_devices coverage --write`
and include the updated document. CI verifies it with `--check`.
Only a pull request that changes nothing outside `fixtures/` and `setups/` may leave the catalogue as it is,
because those who send with the collector have no Python. CI then passes with a notice in its summary.
Run `python3 -m virtual_devices compare fixtures/<folder>` before sending.
[Comparing submissions](fixtures/README.md#comparing-submissions) explains when to keep a second unit
and how to review the CI summary.

For anything else about a device, open an issue in [Coldplate's issues](https://github.com/sknowledge1/Coldplate/issues).

### Merging a recording

This step is the maintainer's. First look at the list of files in the pull request.
CI does not check that every file in `fixtures/` and `setups/` belongs there.

If the CI summary has the notice, update the catalogue and README counts before merging.

```sh
gh pr checkout <number>
git pull --no-rebase --no-edit origin main
python3 -m virtual_devices coverage --write
git commit -m "Coverage: the new recordings are listed" docs/coverage.md README.md
git push
```

If you cannot push to the contributor's branch, merge first and update the catalogue on `main` right after.
Until then CI passes on `main`, but every pull request that changes anything else fails with the stale catalogue.
