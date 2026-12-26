# Testing

This page shows how to run the tests and check the simulator against recordings of the real OCTO.

See [the lab](lab.md) for the catalogue check against Coldplate and the
disposable Linux guest. The [comparison tests](../vm/comparison/README.md)
also run offline with synthetic captures.

## Unit and integration tests

```sh
python3 -m unittest
```

The device runs on an injectable clock, so tests step time instead of sleeping.
`tests/test_integration.py` runs a whole host session through each transport.
`tests/test_check.py` plays every [recorded device](../fixtures/README.md) and compares each answer with its files.
To check one folder alone, run `python3 -m virtual_devices check fixtures/<folder>`.
If the folder has reactions, that also sends every recorded write at its recorded time.

`tests/test_reactions.py` does so with the made-up folder in `tests/vectors/reactions/`.
`tests/test_fit.py` checks [the fitted numbers](models.md#fitted-numbers). `tests/golden.py` turns the recordings of
the owner's OCTO 1021 into a folder with reactions for it, in a temporary folder. What was not recorded then, such as
outputs 1 to 7 while output 8 was tested, comes from the virtual OCTO and proves nothing.
The QUADRO and the D5 NEXT in that test are virtual devices with known numbers, which have to come back.

## Offline replay

```sh
python3 -m bench.replay
```

It checks 2650 recorded observations offline and opens no device.
[Bench replay](../bench/README.md#offline-replay) lists the recordings and also compares Windows captures.
See [the paired Windows runs](windows-guest.md#physical-and-virtual-octo) for the scope of the comparison.

## Large and private files

Large or private files, such as VM images and transcripts, go in `local/`, which git ignores.
