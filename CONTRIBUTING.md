# Contributing

[Safety](docs/safety.md) comes first. Its rules hold for every change and every test run. The rules on words, private data and
evidence marks are in [AGENTS.md](AGENTS.md) and hold for people too. [OCTO fidelity](docs/fidelity.md#evidence-and-sources) explains the marks.

## Code

Python 3.11 or newer, standard library only. Run `python3 -m unittest` before you send a change.
[Running the simulator](docs/running.md#checking) lists the other checks. A commit title names the area, then what holds now:
`usbredir: answers the hello`.

Each model lives in `devices/`, the transports in `virtual_devices/`. Threads follow these rules:

- Take `Device.lock` first. A writer queue is a leaf: nothing calls into the device while it holds another lock.
- Never write to a socket under `Device.lock`. The connection's writer thread sends.
- Listener callbacks run under `Device.lock`, on any thread. They may call the device and enqueue, and must not block.
- Under `ManualClock` a test is single-threaded and advances the time itself.

Coldplate's test kit uses names from here: the constants in `reports.py` and `usbip.py`, `DUMP` and `SERIAL` of `virtual_octo`,
`control.control`, the keys of `state()`, and bus ID `99-1`. Change them there too.

`tests/test_docs.py` limits the length of each page and of all together. If new text does not fit, shorten something else. Raise a limit only
for facts that have no other home.

## Device data

The [wishlist](docs/coverage.md#what-would-help) shows the gaps, [Record your device](docs/recording.md) the way. A pull request with a recording
only adds files: its own folders under `fixtures/` and, from the collector, one file in `setups/`. The recorder also adds the regenerated
`docs/coverage.md`. For a manual one run

```sh
python3 -m virtual_devices compare fixtures/<folder>     # is it worth keeping?
python3 -m virtual_devices coverage --write              # updates docs/coverage.md and the README's counts
```

Only a pull request that changes nothing outside `fixtures/` and `setups/` may leave the catalogue stale, because senders with the collector have no
Python. CI then passes with a notice. Report anything else about a device in [Coldplate's issues](https://github.com/sknowledge1/Coldplate/issues).

### Merging a recording

For the maintainer. First look at the list of files: CI does not check that every file in `fixtures/` and `setups/` belongs there. If the CI
summary has the notice, update the catalogue and the README's counts before merging:

```sh
gh pr checkout <number>
git pull --no-rebase --no-edit origin main
python3 -m virtual_devices coverage --write
git commit -m "Coverage: the new recordings are listed" docs/coverage.md README.md
git push
```

If you cannot push to the contributor's branch, merge first and update `main` right after. Until then every pull request that changes anything
but recordings fails with the stale catalogue.
