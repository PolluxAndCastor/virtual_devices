# Documentation

This page lists every document in virtual_devices and what you find in each.

## Device lab

- [Run multiple devices](lab.md)
- [Models and limits](models.md)
- [Compare guest edits](../vm/comparison/README.md)

## Using it

| Page | What you find |
|---|---|
| [Getting started](getting-started.md) | Requirements, the `serve` options, one host at a time, stopping |
| [Control and faults](control.md) | `ctl` commands, exit codes, environment keys, faults and their targets |
| [Safety](safety.md) | Rules that keep the virtual OCTO away from a real one, and a real OCTO safe |

## Recording a device

| Page | What you find |
|---|---|
| [Recording coverage](coverage.md) | Public recordings, observed ranges, missing evidence and contribution priorities |
| [Record your device](recording.md) | One command that makes a virtual copy of a device you own, and what a pull request with it holds |
| [Recorded devices](../fixtures/README.md) | The files of a recording and of a setup, key by key |

## Virtual machines

| Page | What you find |
|---|---|
| [A Linux guest](linux-guest.md) | A throwaway Fedora guest that gets the virtual OCTO over usbredir or USB/IP |
| [Coldplate window on the virtual OCTO](linux-window.md) | The Coldplate window in a sandbox, driving the service in the Linux guest |
| [The virtual OCTO under Windows](windows-guest.md) | A Windows guest, libvirt setup, and what the Windows software did with the virtual and real OCTO |

## How it works

| Page | What you find |
|---|---|
| [Design](design.md) | Where each part of the OCTO's behaviour lives in the code, and how the parts call each other |
| [Fidelity](fidelity.md) | Each behaviour the simulator reproduces, with its evidence |

## Protocol reference

| Page | What you find |
|---|---|
| [OCTO wire format](spec/wire.md) | Every byte the OCTO sends and every byte a host sends it |
| [OCTO behaviour, firmware 1021](spec/behaviour.md) | What the OCTO does with its settings, as testable rules |
| [usbredir: the device side](spec/usbredir.md) | How the simulator acts as the usb-host side of QEMU's usbredir protocol |
| [Hosts](spec/hosts.md) | Every request the kernel, Coldplate and the Windows software send, and the answers they need |
| [Open questions](spec/open-questions.md) | Facts the sources do not give, grouped by the cheapest way to answer them |

## Evidence and testing

| Page | What you find |
|---|---|
| [Testing](testing.md) | Unit tests, integration tests, offline replay, where large files go |
| [Bench](../bench/README.md) | Write tests on a real OCTO's output 8, their guards, and the offline replay |
| [Golden byte vectors](spec/golden.md) | The byte vectors from Coldplate's tests and how well each is known |
| [Descriptors read from the real OCTO](../fixtures/octo-1021/descriptors/README.md) | The descriptor dump, with the request behind each file |
| [The existing fake OCTO: an audit](spec/existing-fake.md) | What Coldplate's older fake OCTO did, and what this simulator keeps or changes |

## Contributing

| Page | What you find |
|---|---|
| [Contributing](../CONTRIBUTING.md) | How to send a change: code rules, evidence marks, commit titles |
