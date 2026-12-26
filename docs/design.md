# Design

This page describes how virtual_devices is built: where each behaviour lives in the code and how the parts call each other.
It is for contributors who change the simulator.

The specs in [`docs/spec/`](spec/) say what the OCTO does.
[Fidelity](fidelity.md) lists the facts each behaviour rests on.
Coldplate's earlier fake OCTO, [audited in the specs](spec/existing-fake.md), is called "the earlier fake" below.

## Contents

- [Layout](#layout)
- [Units](#units)
- [Clock](#clock)
- [Threading](#threading)
- [One tick (25 ms)](#one-tick-25-ms)
- [Interfaces](#interfaces)
- [Choices on open points](#choices-on-open-points)
- [Modules and tests](#modules-and-tests)
- [The harness's names](#the-harnesss-names)

## Layout

```text
virtual_devices/
  __main__.py     list, serve, check, fit, ctl, verify
  lab.py          ports, control sockets and lifetime for a set of devices
  setups.py       devices that are served together
  models.py       synthetic descriptors, report routing and storage
  families.py     where each model keeps serial, firmware, settings, names, counters
  recorded.py     reads a folder in fixtures/
  playback.py     RecordedDevice: plays it
  reactions.py    reads and writes reactions.jsonl
  check.py        compares a recording with what the player answers
  outputs.py      where the outputs are in an OCTO, QUADRO and D5 NEXT, and the measured OCTO as a model of them
  fit.py          finds that model's numbers in a recording
  contracts.py    independent checks against Coldplate definitions
  clock.py        Clock, ManualClock, RealClock, Timer
  descriptors.py  Setup, Reply, UsbState, Descriptors: every EP0 answer but HID reports
  usbip.py        UsbipServer
  usbredir.py     UsbredirServer, Reader, encode
  control.py      Simulator, handle, ControlServer, control, parse_words
devices/<key>/   one model per folder
devices/virtual_fan/, devices/virtual_d5/   the measured fans and pump; no USB
devices/octo/
  __init__.py     FIXTURES, fixture(), SERIAL
  reports.py      CRC, report and packet layouts, Settings, Status
  memory.py       Flash, Rules, Memory: RAM and flash, save, counters, profile
  firmware.py     Override, Drive, TargetController, SoftwareSensors, Firmware
  plant.py        Header, FanReading, Readings, Plant: fans, pump, water, flow, supply
  readout.py      Readout: the speed the OCTO reports for the measured hardware
  device.py       Options, Faults, Listener, Device: the USB-level facade
  __main__.py     original OCTO command line
virtual_octo/     compatibility imports and entry point
recorder/
  __main__.py     the one command, its steps and the pull request
  usbfs.py        reads a real device; has no call that writes
  read.py         everything a device tells about itself, into a private folder
  mask.py         the rules for serial numbers, names and private words
  pack.py         a private folder into a public one
  bridge.py, guest.py, screen.py, session.py, walk.py   the Windows guest and its pages
setups/*.json     the recorded devices of one person
tests/test_*.py   python3 -m unittest
```

Calls go down this list only:

- transports and control call `device`;
- `device` calls `memory`, `firmware`, `plant`, `descriptors` and `reports`;
- `firmware` reads `plant.Readings` and `reports.Settings`;
- `memory` uses `reports`.

Nothing imports a transport but `__main__`.

## Units

Every number inside the simulator is an `int` in the device's own unit.
Floats appear only inside `plant` and in `Device.state()`.

| Quantity | Unit |
|---|---|
| time | ms of device time (`int`) |
| temperature, target, curve point, alarm limit, sensor offset | 0.01 °C, signed |
| power, preset, limits, controller output, override output offset | 0.01 %, 0..10000 |
| override input offset | 0.01 K; override scale × 1000 |
| flow | 0.1 l/h |
| supply, fan voltage | 0.01 V |
| current | mA |
| electrical power | 0.01 W |
| torque | 0.01 N·cm |
| speed | rpm |
| uptime word | 0.1 s |
| "no value" | `None` in Python, `0x7FFF` on the wire |

Report fields are big-endian, USB descriptor fields little-endian. Offsets
count from the report ID byte.

## Clock

One injectable clock drives everything. It is a discrete-event scheduler in
whole milliseconds.

```python
class Timer:
    def cancel(self) -> None

class Clock:
    def now_ms(self) -> int
    def call_at(self, when_ms: int, fn: Callable[[], None]) -> Timer
    def call_later(self, delay_ms: int, fn) -> Timer
    def every(self, period_ms: int, fn, first_ms: int | None = None) -> Timer

class ManualClock(Clock):          # tests
    def __init__(self, start_ms: int = 0)
    def advance(self, ms: int) -> None
    def run_until(self, when_ms: int) -> None

class RealClock(Clock):            # serving
    def __init__(self)
    def start(self) -> None
    def stop(self) -> None
```

- Callbacks run in order of `when`, ties in order of scheduling. A callback
  may schedule more; those run in the same `advance` if due.
- `ManualClock.advance` sets `now_ms()` to each callback's `when` before it
  runs it, then to the end time. Nothing runs until a test advances. A
  callback's exception propagates to the test.
- `RealClock` runs callbacks on its own thread ("clock thread"). `now_ms()`
  is `time.monotonic_ns()` since `start()`. Late callbacks run back to back
  until it has caught up. An exception is printed to stderr and the clock
  goes on.
- `every` is fixed rate: run *k* is due at `first + k × period`, never
  drifting with run time. `first_ms` defaults to `now + period`.

The device schedules two series on it at construction:

| Series | Period | Phase | What runs |
|---|---|---|---|
| control tick | 25 ms | from power-on | `Device._tick`: firmware loop, plant step, flags, alarms, counters |
| status report | `Options.status_period_ms` (1010) | first report one period after power-on | on the tick if due there, otherwise a timer between ticks |

The next report deadline advances by the requested period, at least one tick.
When the deadline falls between ticks, a one-shot timer sends the most
recent state. Power loss and close cancel both timers.
`device.now_ms` is the time of the last tick and moves in steps of 25 ms.
Requests between ticks act at that time.
A software sensor packet is the exception: it is stamped with `clock.now_ms()` at its arrival.
Its 15 s run from then, and it lapses at the first tick at or after arrival + 15000 ms.

A transport's delayed reply (`Reply.delay_ms`) goes through
`clock.call_later`, so `slow` faults stay deterministic under `ManualClock`.

## Threading

| Thread | Owner | Does |
|---|---|---|
| main | `__main__` | builds the `Simulator`, waits for `stopping` |
| clock | `RealClock` | device ticks; delayed replies |
| accept, one per server | each transport | accepts TCP on 127.0.0.1 |
| reader, one per connection | each transport | parses packets, calls the device |
| writer, one per connection | each transport | drains the connection's send queue to the socket |
| control | `ControlServer` | one thread per control client |

Rules:

1. `Device.lock` is an `RLock`. Every public `Device` method takes it
   itself. A transport also holds it while it changes its own pending-URB
   or pending-packet tables, so those need no lock of their own.
2. Lock order: `Device.lock` first. A writer queue (`queue.Queue`) is a
   leaf. Nothing calls into the device while it holds another lock.
3. No socket write happens under `Device.lock`. Replies go into the
   connection's send queue; the writer thread sends them.
4. `Listener` callbacks (below) run under `Device.lock`, on whichever
   thread caused them (clock thread for a new status report). They may call
   back into the device (the lock is re-entrant) and enqueue sends. They
   must not block.
5. Under `ManualClock` a unit test is single-threaded: it calls the device
   and advances the clock itself.

## One tick (25 ms)

```text
_tick():
  now_ms += 25
  readings = plant.readings()                    # before this evaluation (turning)
  drives = firmware.tick(memory.parsed, readings, now_ms)
  plant.step(25, [d.output for d in drives])     # output is 100 % while boosting
  memory.tick(now_ms)                            # 0x0F delay, 1200 s steps
  if now_ms >= next_report_ms:
      report = build the status (below); next_report_ms += period
      put it in the interrupt buffer; listeners.in_ready(0x83)
  if the next report is due before the next tick:
      schedule one timer to send it at that deadline
```

`Device` builds each status as a `reports.Status`, filled from these parts:

- `memory`: serial, hardware, firmware, `0x0F`, uptime, starts, operating seconds;
- `firmware.sensed`: temperatures with offsets, software sensors, flow;
- `plant.readings()`: supply, per-fan words;
- `firmware`: power words, flags, controller records, alarms.
 Totals `0x77` and `0x79` are the sums
of the fan words. `reports.build_status(status, template)` writes it over
the dump's `input-01.bin`, which supplies every byte of unknown meaning.

The budget is under 0.1 ms per tick. A simulated minute (2400 ticks) then runs in a quarter second.
The code decodes `Memory.parsed` once per settings write, never per tick.

## Interfaces

### `__init__.py`

```python
FIXTURES: Path                  # <repo>/fixtures/octo-1021
SERIAL = "10000-00001"
def fixture(name: str) -> bytes # FIXTURES / name, e.g. "feature-03.bin", "descriptors/bos.bin"
```

### `descriptors.py`

```python
@dataclass(frozen=True)
class Setup:
    request_type: int; request: int; value: int; index: int; length: int
    @classmethod
    def parse(cls, raw: bytes) -> "Setup"      # 8 bytes, little-endian

OK, STALL, ERROR, BABBLE, HANG, DROP = "ok", "stall", "error", "babble", "hang", "drop"

@dataclass(frozen=True)
class Reply:
    kind: str = OK
    data: bytes = b""          # IN data, already no longer than asked
    actual: int = 0            # OUT bytes taken
    delay_ms: int = 0

@dataclass
class UsbState:
    configuration: int = 1
    alt: dict[int, int]        # {0: 0, 1: 0}
    halted: set[int]           # endpoint addresses
    idle_rate: int = 0
    def reset(self) -> None    # usbredir reset: configuration and alts kept, no halts, idle 0, protocol 1

class Descriptors:
    def __init__(self, serial: str)
    device: bytes              # 18
    configuration: bytes       # 65
    hid: bytes                 # 9, from the configuration
    report: bytes              # 60
    bos: bytes                 # 33
    msos20: bytes              # 178
    def string(self, index: int, langid: int) -> bytes | None
    def interfaces(self) -> list[tuple[int, int, int, int]]          # number, class, subclass, protocol
    def endpoints(self) -> list[tuple[int, int, int, int, int]]      # address, type, interval, interface, max packet
    def answer(self, setup: Setup, data: bytes, usb: UsbState) -> Reply | None
```

- Bytes come from `fixtures/octo-1021/` (device and configuration from
  `usb-descriptors.bin`; the rest from `descriptors/`). String 3 is built
  from `serial` in UTF-16LE.
- `answer` covers standard requests and HID class requests other than
  GET_REPORT and SET_REPORT. It also covers HID GET_DESCRIPTOR (`81 06 21xx`, `22xx`) and
  vendor requests (MS OS 2.0 set, MS OS 1.0 answers). It returns `None` for
  GET_REPORT and SET_REPORT on interface 1, which the device handles. Any
  other request gets `Reply(STALL)`.
- IN answers are cut to wLength. Device qualifier and other-speed
  configuration stall (seen).
- [`fixtures/octo-1021/descriptors/`](../fixtures/octo-1021/descriptors/README.md)
  gives these answers:
  - string `0xEE` answers `MSFT100` with vendor code 7;
  - the 178-byte MS OS 2.0 set binds WinUSB to interface 0;
  - the MS OS 1.0 vendor requests (`C0 07` wIndex 4, `C0`/`C1 07` wIndex 5)
    answer zeros, 40 and 146 bytes before the cut;
  - string 0 is `0x0409` alone;
  - `bos.bin` holds one capability, the MS OS 2.0 platform one.
- SET_CONFIGURATION, SET_INTERFACE, CLEAR_FEATURE(ENDPOINT_HALT),
  SET_FEATURE(ENDPOINT_HALT), SET_IDLE change `usb`; GET_* read it.

### `reports.py`

Pure functions and frozen dataclasses; no state.

```python
STATUS_LEN, SETTINGS_LEN, NAMES_LEN, SAVE_LEN = 327, 1631, 1013, 11
SENSORS_LEN, OVERRIDES_LEN, SOUND_LEN, QUERY_ANSWER_LEN = 51, 63, 51, 12
SCREEN_LEN, SCREEN_SLOTS, LED_CONTROLLERS = 364, 90, 12
SAVE_REPORT = bytes.fromhex("0200000002000000 0034c6")
QUERY = b"\xc8\x64"
NO_VALUE = 0x7FFF
FAN_BASES = (0x7D, 0x8A, 0x97, 0xA4, 0xB1, 0xBE, 0xCB, 0xD8)
CONTROLLERS = 0xE5
FAN_SETUP, FAN_SETUP_LEN, CHANNEL, CHANNEL_LEN = 0x12, 9, 0x5B, 85

class PacketError(ValueError)

def crc16_usb(data: bytes) -> int
def checksum_ok(report: bytes) -> bool
def sealed(report: bytes) -> bytes
def u16(data, offset) -> int; i16(data, offset) -> int
def put16(data: bytearray, offset, value) -> None; put32(...)
def serial_halves(text: str) -> tuple[int, int]        # PacketError above 65535 or not "AAAAA-BBBBB"

@dataclass(frozen=True)
class FanSetup:   flags: int; minimum: int; maximum: int; fallback: int; chart_rpm: int
                  hold_minimum: bool; start_boost: bool  # bits 0, 1 of flags
@dataclass(frozen=True)
class Channel:    mode: int; preset: int; source: int; target: int; p: int; i: int; d: int
                  reset: int; hysteresis: int; unknown: int; startup: int
                  curve: tuple[tuple[int, int], ...]     # 16 × (temperature, power)
@dataclass(frozen=True)
class Settings:   raw: bytes; structure: int; pulses: int; flow_correction: int
                  sensor_offsets: tuple[int, ...]         # 4
                  fans: tuple[FanSetup, ...]; channels: tuple[Channel, ...]   # 8 each
                  brightness: int; strip_flags: int; signal_output: int
                  alarm_switches: int; temperature_limits: tuple[int, ...]; flow_limit: int
                  profile: int; checksum: int
    @classmethod
    def parse(cls, report: bytes) -> "Settings"          # no validation

def parse_names(report: bytes) -> list[str]               # 42 slots, text up to the first 00
def build_names(texts: Sequence[str], template: bytes) -> bytes   # sealed

@dataclass(frozen=True)
class FanStatus:        power: int; voltage: int; current: int; electrical: int
                        rpm: int; torque: int; flags: int
@dataclass(frozen=True)
class ControllerStatus: input_offset: int; output_offset: int; scale: int; output: int
@dataclass(frozen=True)
class Status:   serial: tuple[int, int]; hardware: int; firmware: int; saved_checksum: int
                uptime: int; starts: int; operating_seconds: int
                temperatures: tuple[int | None, ...]      # 4
                software: tuple[int | None, ...]          # 16
                supply: int; total_current: int; total_power: int; flow: int
                fans: tuple[FanStatus, ...]               # 8
                controllers: tuple[ControllerStatus, ...] # 10
                alarms_now: int; alarms_seen: int

def build_status(status: Status, template: bytes) -> bytes   # 327
def parse_status(report: bytes) -> Status

@dataclass(frozen=True)
class SoftwareSensorsPacket: values: tuple[int | None, ...]; units: tuple[int, ...]
def parse_software_sensors(packet: bytes) -> SoftwareSensorsPacket   # PacketError
def build_software_sensors(values, units) -> bytes
def parse_overrides(packet: bytes) -> tuple[tuple[int, int, int], ...]   # 10 × (in, out, scale)
def build_overrides(overrides) -> bytes
def parse_sound(packet: bytes) -> bytes                     # 48 data bytes
@dataclass(frozen=True)
class ScreenPacket: controller: int; count: int; raw: bytes   # raw: the whole packet
def parse_screen(packet: bytes) -> ScreenPacket             # 364 bytes, record 0..11, count 1..90; no CRC
def is_query(packet: bytes) -> bool
def query_answer(serial: tuple[int, int], hardware: int, firmware: int, profile: int) -> bytes
def is_save(report: bytes) -> bool                          # exactly SAVE_REPORT
```

`parse_*` raise `PacketError` for a wrong selector, length or CRC, and
`parse_screen` also for a record or LED count out of range. What to
do then is the device's choice (see "Choices").

### `memory.py`

```python
FACTORY_NAMES: tuple[str, ...]          # 42; the seen ones exact, the rest assumed

@dataclass
class Flash:
    settings: bytes                     # saved copy, 1631
    names: bytes                        # saved copy, 1013
    starts: int
    operating_seconds: int
    names_valid: bool = True            # False after an unsaved names write
    older: list[bytes] = []             # earlier saved settings, newest last
    @classmethod
    def from_dump(cls, settings: bytes | None = None, names: bytes | None = None) -> "Flash"
    @classmethod
    def load(cls, path: Path) -> "Flash"     # JSON, hex bytes
    def store(self, path: Path) -> None

@dataclass(frozen=True)
class Rules:
    check_length: bool = True
    check_checksum: bool = True
    check_structure: bool = True
    save_exact: bool = True             # only the 11 known bytes save
    feature_save: bool = True           # SET_REPORT feature 2 saves too
    checksum_rule: str = "seen"         # "seen" | "save-only"
    checksum_delay_ms: int = 0

class Memory:
    def __init__(self, flash: Flash, rules: Rules = Rules(), path: Path | None = None)
    flash: Flash
    settings: bytes                     # in force
    names: bytes                        # in force
    parsed: Settings                    # reports.Settings.parse(settings), renewed on write
    def power_on(self, now_ms: int, old_settings: bool = False, factory_names: bool = False) -> None
    def power_cut(self, now_ms: int) -> None
    def write_settings(self, report: bytes, now_ms: int) -> bool    # False: refused, nothing changed
    def write_names(self, report: bytes, now_ms: int) -> bool
    def save(self, report: bytes, now_ms: int) -> bool
    def tick(self, now_ms: int) -> None
    def saved_checksum(self, now_ms: int) -> int    # status 0x0F
    def uptime(self, now_ms: int) -> int            # 0.1 s since power-on
    def starts(self) -> int
    def operating_seconds(self, now_ms: int) -> int
    def profile(self) -> int                        # settings in force, 0x65C
```

- `power_on` takes settings and names from flash, with factory names when
  `names_valid` is false. It adds a start and sets uptime 0. It adds 1 to the
  operating seconds as `behaviour.md` "Operating seconds" says. It stores
  the flash file when `path` is set.
- `save` copies RAM to flash and stores the file.
- Overrides and software sensors are not here: they are firmware RAM.

### `firmware.py`

A port of Coldplate's `firmware.rs` in integers, plus every rule of
`behaviour.md`.

```python
@dataclass(frozen=True)
class Override:  input_offset: int = 0; output_offset: int = 0; scale: int = 1000
NEUTRAL = Override()

@dataclass(frozen=True)
class Gains:     p: int; i: int; d: int; reset: int; hysteresis: int

@dataclass
class Drive:     controller: int = 0; output: int = 0; boosting: bool = False
                 # output is what the header gets: 10000 while boosting

class TargetController:
    LOOPS_PER_SECOND = 40
    INTEGRAL_FULL = 10_000 * 131_072
    memory: int; integral: int; loops: int; held: int      # 0 at power-on
    def run_loop(self, error: int, gains: Gains) -> None
    def worked_out(self, error: int, gains: Gains) -> int
    def output(self, error: int, gains: Gains) -> int

class SoftwareSensors:
    KEPT_MS = 15_000
    def supply(self, values: Sequence[int | None], now_ms: int) -> None   # None keeps
    def values(self, now_ms: int) -> tuple[int | None, ...]               # 16
    def clear(self) -> None

@dataclass(frozen=True)
class Sensed:
    temperatures: tuple[int | None, ...]   # 4, offsets added
    flow: int                              # 0.1 l/h, 0 without a meter
    flow_valid: bool                       # source 4 has a value
    software: tuple[int | None, ...]       # 16

class Firmware:
    def __init__(self)
    software: SoftwareSensors
    overrides: list[Override]              # 10: fans 1..8, strips 1, 2
    drives: list[Drive]                    # 8, last tick
    sensed: Sensed                         # last tick
    flags: list[int]                       # 8, fan status +12 (0x04, 0x08)
    alarms_now: int
    alarms_seen: int
    signal: bool                           # signal output on
    def power_on(self) -> None
    def tick(self, settings: Settings, readings: Readings, now_ms: int) -> list[Drive]
    def controller_status(self) -> list[ControllerStatus]   # 10, status 0xE5 + 8n
```

`tick` does, in order:

1. software sensor ages;
2. `Sensed` from `readings` and the settings (offsets, flow from pulses);
3. the three passes of `behaviour.md` "Per-fan control", with one target
   loop per target fan per tick and the live error;
4. fan flags;
5. alarms with their measured delays;
6. the signal output.

### `plant.py`

What hangs on the OCTO: sensors, fans, pump, flow meter, supply. Floats
inside; `Readings` in device units.

```python
@dataclass
class Header:
    kind: str = "fan"          # "fan" | "pump" | "empty" | "spare" | "virtual_fan" | "virtual_d5"
    full_rpm: int = 1500
    full_ma: int = 20
    number: int = 0            # which virtual_fan

@dataclass(frozen=True)
class FanReading:
    rpm: int; voltage: int; current: int; electrical: int; torque: int
    speed_signal: bool
    current_halves: int = 0
    boost_over: bool | None = None   # None: with speed_signal

@dataclass(frozen=True)
class Readings:
    temperatures: tuple[int | None, ...]   # 4, before offsets; None = not connected
    flow_pulses_per_hour: int | None       # None: no flow meter
    supply: int
    fans: tuple[FanReading, ...]           # 8

class Plant:
    def __init__(self, seed: int = 0x2F6E2B1D, headers: Sequence[Header] | None = None)
    def step(self, dt_ms: int, powers: Sequence[int], boosts: Sequence[bool] = ()) -> None    # 8 × 0.01 %
    def readings(self) -> Readings
    def power_cut(self) -> None                                    # fans stop
    def environment(self) -> dict
    def set_environment(self, changes: dict) -> dict
```

Environment keys, as in the earlier fake's `env`:

| Key | Value |
|---|---|
| `water` | °C, or `None` to drift |
| `drift` | bool |
| `flow` | l/h; a number fits a meter, `None` removes it |
| `sensors` | {"1".."4": °C or "none"} |
| `headers` | {"1".."8": "kind:full_rpm", "virtual_fan:1".."virtual_fan:6" or "virtual_d5"} |
| `supply` | V |
 Generic fans keep their speed
on a change. Attaching or removing the measured `spare`, `virtual_fan` or
`virtual_d5` profile starts from rest. Power and boost state drive its estimated speed and current.
Noise comes from the seeded xorshift32 of
`behaviour.md` "How the demo drives the model", so runs repeat.

### `device.py`

```python
FAULTS: dict[str, tuple[str, ...]]     # name -> default targets
READS = ("status", "settings", "names", "query")
WRITES = ("write-settings", "write-names", "save", "sensors", "overrides", "sound", "screen", "unknown")

class Faults:
    def __init__(self, record=None, removed=None)   # removed(name), None for all: on set(on=False), clear
    def set(self, name: str, on: bool = True, targets: Sequence[str] | None = None,
            count: int | None = None, value: float | None = None) -> None
    def clear(self) -> None
    def take(self, name: str, target: str | None = None) -> dict | None   # counts one use
    def active(self) -> dict

@dataclass
class Options:
    serial: str = SERIAL
    firmware: int = 1021
    hardware: int = 1000
    settings: bytes | None = None        # start settings, in flash; default the dump
    names: bytes | None = None
    state_path: Path | None = None       # flash file; read if it exists
    status_period_ms: int = 1010
    seed: int = 0x2F6E2B1D
    rules: Rules = Rules()
    refused_writes: str = "ack"          # "ack" | "stall"
    faults: Sequence[tuple[str, float | None]] = ()
    paced: bool = True

class Listener(Protocol):
    def in_ready(self, endpoint: int) -> None
    def power(self, on: bool) -> None

class Device:
    def __init__(self, clock: Clock, options: Options | None = None)
    lock: threading.RLock
    clock: Clock
    descriptors: Descriptors; usb: UsbState
    memory: Memory; firmware: Firmware; plant: Plant; faults: Faults
    counters: dict[str, int]; events: deque[str]          # 400 lines
    now_ms: int                                           # property: last tick
    powered: bool
    def control(self, setup: bytes, data: bytes = b"") -> Reply
    def bulk_out(self, endpoint: int, data: bytes) -> Reply
    def bulk_in(self, endpoint: int, length: int) -> Reply | None        # None: NAK, try on in_ready
    def interrupt_in(self, endpoint: int, length: int) -> Reply | None   # None: NAK
    def set_configuration(self, value: int) -> bool
    def get_configuration(self) -> int
    def set_alt_setting(self, interface: int, alt: int) -> bool
    def get_alt_setting(self, interface: int) -> int | None
    def reset(self) -> None
    def add_listener(self, listener: Listener) -> None
    def remove_listener(self, listener: Listener) -> None
    def power_cut(self) -> None
    def power_on(self) -> None
    def restart(self, off_ms: int = 0) -> None
    def status_report(self) -> bytes
    def record(self, kind: str, text: str) -> None
    def state(self) -> dict
    def close(self) -> None              # stops its clock series, stores flash
```

- `control` parses the setup and applies faults. GET_REPORT and SET_REPORT on interface 1 go to its own handlers.
  These are settings 3, names 8, input 1, and the save as output 2 and as feature 2. Everything else goes to
  `descriptors.answer`.
- `interrupt_in(0x83, n)` returns up to `n` bytes of the report being sent;
  the rest stays for the next call. A transfer never crosses into the next
  report. With no report waiting it returns `None`.
- `bulk_out(0x02, …)` takes `0x04`, `0x0C`, `0x0A`, `0x0B` and `C8 64`. The query
  queues its 12-byte answer for `bulk_in(0x81, n)`, FIFO; `n` below 12 gives
  `Reply(BABBLE, answer[:n])`.
- `power_cut` tells listeners `power(False)`; `power_on` tells
  `power(True)`. Transports unplug and plug on them.
- While `powered` is false every USB call returns `Reply(ERROR)`.

Faults, as in the earlier fake, plus new ones:

| Fault | Default targets | Effect |
|---|---|---|
| `garbage` | status, settings, names, query | random bytes (status keeps `01`) |
| `slow` | settings, names, query, writes | reply `value` ms late (1500) |
| `checksum` | settings, names | last two bytes XOR `5A A5` |
| `stall` | writes | `Reply(STALL)`, nothing applied |
| `hang` | writes | `Reply(HANG)`, nothing applied |
| `disconnect` | writes | `Reply(DROP)`, once unless `count` |
| `firmware` | none | status and query report `value` (9999); bcdDevice stays; `count` runs down per report or answer |
| `silent` | status | no status reports |
| `reject` | writes | acknowledged, not kept |
| `short`, `long` | status | status of `value` bytes |
| `serial` | status | status with serial `value` |
| `stale` | status | the previous report again |
| `old-settings` | none | next power-on loads `flash.older[-1]` |
| `factory-names` | none | next power-on loads `FACTORY_NAMES` |
| `eproto` | settings, names | `Reply(ERROR)` for feature requests within `value` ms (500) of a bulk packet |
| `halt` | status, query | the endpoint halts: `Reply(STALL)` until CLEAR_FEATURE. Over usbredir the guest sees the stall, as with QEMU usb-host passthrough; usbredirhost would clear it itself (`docs/spec/usbredir.md`, Interrupt IN) |
| `latency` | every request | every reply `value` ms late; a status report is late as a whole, taken once at its first piece |
| `busy` | settings, names | `Reply(STALL)` for a read within `value` ms (5) of a settings write, by the clock. Names reads stalling is assumed |
| `wedge` | settings, names, write-settings, write-names, save | Count gaps of at most `value` ms (100) between valid settings writes while armed. Rejects and invalid reports do not count. On the second short gap (`WEDGE_PAIRS`, assumed from R:b6), the write gets `Reply(HANG)` without changing RAM. Later requests on the targets get `Reply(STALL)`. The output-report save stalling is assumed. Status reports, bulk and descriptors stay normal. A USB reset, detach, power cut, `Faults.clear` or switching `wedge` off clears the fault state and count. `state()["wedged"]` shows the state. The fault stays armed until its `count` runs out or it is switched off |

`Faults.set` checks `value` and `count`:

- `slow`, `latency`, `eproto`, `busy` and `wedge` take 0..3600000 ms;
- `short` takes 0..327 and `long` 327..65535;
- `firmware` takes 0..65535;
- `serial` takes `AAAAA-BBBBB` or 0..65535;
- `count` is a whole number from 1.
 Anything else is a `ValueError`, so the control API refuses it and
nothing fails later inside a transfer or a tick.

`Device.claim(owner)` and `release(owner)` keep one host at a time. A
transport claims the device when it plugs in or imports it and releases it
when it unplugs or the connection ends. A release tells the other
listeners through `device_free()`, so a waiting usbredir guest plugs in.

`state()` keeps the earlier fake's keys and shapes:

- `serial`, `firmware`, `settings`, `names`, `saved-settings`, `saved-names`;
- `overrides` as 10 × `[in, out, scale]`;
- `software` as 16 raw or `null`;
- `drive` as 8 × `{controller, output, rpm, boost}` in % floats;
- `temperatures` in °C, `flow` in l/h, `alarms` `[now, seen]`;
- `faults`, `counters`, `starts`, `environment`.

It adds `uptime`, `saved-checksum`, `profile`, `signal`, `flags`,
`time-ms`, `wedged`, `last-sound` and `last-screen`.

- `last-sound` holds the 48 data bytes of the last accepted sound packet,
  or `null` before the first one since power on.
- `last-screen` holds 12 entries, one per LED controller record. Each is
  the last accepted screen packet for it as hex, or `null` before the first
  one since power on.

Counter kinds are the earlier fake's plus `sound`, `screen`, `unknown`,
`wedge` (each time it sets in) and `unwedge` (each time it clears).
Event lines are `"<device ms> <kind>: <text>"`.

### `usbip.py`

```python
BUSID, BUSNUM, DEVNUM, USBIP_VERSION = "99-1", 99, 1, 0x0111
OP_REQ_DEVLIST, OP_REP_DEVLIST, OP_REQ_IMPORT, OP_REP_IMPORT = 0x8005, 0x0005, 0x8003, 0x0003
CMD_SUBMIT, CMD_UNLINK, RET_SUBMIT, RET_UNLINK = 1, 2, 3, 4
EPIPE, ECONNRESET, EOVERFLOW, EPROTO = -32, -104, -75, -71

def recv_exact(sock: socket.socket, count: int) -> bytes | None
def device_record(device: Device, busid: str = BUSID, busnum: int = BUSNUM,
                  devnum: int = DEVNUM) -> bytes                        # 312

class UsbipServer:
    name = "usbip"
    def __init__(self, device: Device, clock: Clock, port: int = 3241,
                 busid: str = BUSID, busnum: int = BUSNUM, devnum: int = DEVNUM)
    port: int                 # bound port, after start
    attached: bool
    def start(self) -> None   # binds 127.0.0.1
    def stop(self) -> None
    def disconnect(self) -> None
```

`attached` is a property in both transports. One importer at a time, and
none while a usbredir guest has the device: then the device list is empty
and an import gets `ST_DEV_BUSY`. It registers as a `Listener` while
imported: `in_ready` answers waiting URBs on `0x81` and `0x83`;
`power(False)` drops the connection, as the earlier fake's `restart` does. URBs on one
IN or bulk endpoint complete in order. A bulk IN answer that a bulk OUT
produced waits until that OUT's RET_SUBMIT has gone out. An exception
inside a request answers that URB with `EPROTO` and keeps the connection.

### `usbredir.py`

```python
OUR_CAPS = 0xFE

def encode(type_: int, id_: int, body: bytes, ids64: bool) -> bytes
def type_header_len(type_: int, caps: int) -> int        # caps both sides set
class Reader:
    ids64: bool
    def feed(self, data: bytes) -> list[tuple[int, int, bytes]]   # (type, id, body)

class UsbredirServer:
    name = "usbredir"
    def __init__(self, device: Device, clock: Clock, port: int = 47011)
    port: int
    attached: bool
    def start(self) -> None   # binds 127.0.0.1; QEMU connects with reconnect-ms
    def stop(self) -> None
    def disconnect(self) -> None   # device_disconnect, then plugs in again after the ack
```

A new connection replaces the old one. It registers as a `Listener`:

- `in_ready(0x83)` while receiving pulls `interrupt_in(0x83, 64)` until
  `None` and sends each piece as an `interrupt_packet`;
- `in_ready(0x81)` answers pending bulk IN packets;
- `power(False)` sends `device_disconnect`;
- `power(True)` sends `interface_info`, `ep_info`, `device_connect`.

`set_configuration`, `get_configuration`, `set_alt_setting`,
`get_alt_setting` packets go to the `Device` methods of those names;
`reset` goes to `Device.reset()` after the pending packets are cancelled.
The guest plugs in only while no USB/IP importer has the device; it plugs
in when the importer lets go. Interrupt pieces go out in order: a late
piece holds back those after it. The bulk IN answer to `C8 64` goes out
after the bulk OUT's reply. An exception inside a control or bulk packet
answers it with status 3 (ioerror).

### `control.py`

```python
class Transport(Protocol):
    name: str; port: int; attached: bool
    def start(self) -> None; def stop(self) -> None; def disconnect(self) -> None

@dataclass
class Simulator:
    device: Device
    clock: Clock
    transports: list[Transport]
    stopping: threading.Event

def handle(sim: Simulator, request: dict) -> dict       # reply without "ok"; ValueError for a bad one
class ControlServer:
    def __init__(self, sim: Simulator, path: Path)
    def start(self) -> None
    def stop(self) -> None
def control(path: str | Path, request: dict, timeout: float = 10.0) -> dict
def parse_words(words: Sequence[str]) -> dict
```

Commands: `state` (adds `attached`, `port`, `transports`), `events`,
`fault`, `clear`, `env`, `restart` (optional `off_ms`), `disconnect`,
`quit`. One JSON object per line in; `{"ok": true, …}` or `{"ok": false,
"error": …}` per line out. Word syntax as in the earlier fake's `ctl`.
The `env` command is all or nothing. A refused change, NaN or infinity
included, leaves the environment as it was.

`start` makes the socket's folder. It refuses a path that is not a socket.
It also refuses a socket another simulator answers on.
A stale socket is replaced.
`stop` removes the socket only while it is still the one it bound.

### `__main__.py`

```text
python3 -m virtual_octo serve [--usbip PORT] [--usbredir PORT] [--control PATH]
    [--ready FILE] [--state FILE] [--fault NAME[=VALUE]]... [--firmware N]
    [--serial S] [--settings FILE] [--names FILE] [--interval SECONDS] [--unpaced]
python3 -m virtual_octo ctl --control PATH WORDS...
```

```python
def build(args: argparse.Namespace) -> Simulator
def main(argv: Sequence[str] | None = None) -> int
```

- `--port` is kept as another name for `--usbip`. Port 0 takes a free one.
  Without `--usbip` and `--usbredir`, USB/IP on 3241.
- `--ready` gets the bare port with one transport, or
  `{"usbip": P, "usbredir": Q}` with both, once all listen.
- There is no `--host`: every server binds 127.0.0.1. A QEMU guest
  reaches it as 10.0.2.2 through user networking.
- `serve` starts a `RealClock`, counts a start, and on `quit` or SIGINT
  stores the flash file and removes the control socket. The flash file's
  folder is made when missing. A bad option, fault value or path ends the
  start with a one-line message and exit status 2.
- `ctl` exits 0 when the reply is `ok` and 1 when the simulator refused the
  command. It exits 2 when it cannot reach the simulator or read the words.

## Choices on open points

Where the specs leave a fact open, the code takes these choices, so the
modules agree. Each is **assumed** in [Fidelity](fidelity.md).

| Point | Choice | Module |
|---|---|---|
| Firmware evaluation rate (b16) | every 25 ms tick, live readings | `firmware.py` |
| Report waiting while no host polls (a13) | the newest replaces an untouched one; a started one finishes first | `device.py` |
| First report | one period after power-on | `device.py` |
| GET_REPORT input 1 (a8) | answered with a freshly built status | `device.py` |
| GET_REPORT wLength ≠ length (a9) | `min(wLength, length)` bytes | `device.py` |
| Bad settings or names write (b3, b4) | refused, acknowledged (`refused_writes="ack"`), counted `refused` | `memory.py`, `device.py` |
| `0x0F` delay after a save (b1) | 0 ms so the first report carries the new checksum (P:58, R:b1) | `memory.py` |
| Bad CRC or length on `0x04`, `0x0C`, `0x0A` (b7) | ignored, acknowledged, counted `refused` | `device.py` |
| `0x0B` of another length, record or LED count | ignored, acknowledged, counted `refused` | `device.py` |
| Unknown bulk selector | acknowledged, counted `unknown` | `device.py` |
| Several queries before a read (a22) | answers queue FIFO | `device.py` |
| SET_IDLE, SET_PROTOCOL | acknowledged | `descriptors.py` |
| GET_STATUS interface, endpoint | `00 00`; endpoint bit 0 while halted | `descriptors.py` |
| USB reset, SET_CONFIGURATION (b21) | device state kept; the interrupt buffer and bulk IN answers cleared; a reset keeps the configuration | `device.py` |
| Overrides at power-on (d1) | neutral | `firmware.py` |
| Controller state at power-on (d4) | running, target state 0 | `firmware.py` |
| Temperature offsets (d9) | in the report and the controller input | `firmware.py` |
| Flow from pulses (d7) | pulses per hour × 10 / pulses per litre × (10000 + correction) / 10000, floored | `firmware.py` |
| Signal output (d8) | acts on alarms raised now | `firmware.py` |
| Zero-length packet after a multiple of 64 | none sent; no OCTO transfer is one | `usbip.py`, `usbredir.py` |

## Modules and tests

| Files | Tests |
|---|---|
| `clock.py`, `__init__.py` | `test_clock.py` |
| `descriptors.py`, `reports.py` | `test_descriptors.py`, `test_reports.py` |
| `memory.py` | `test_memory.py` |
| `firmware.py`, `plant.py` | `test_firmware.py`, `test_plant.py` |
| `readout.py`, `devices/virtual_fan/`, `devices/virtual_d5/` | `test_attached.py` |
| `reactions.py`, `playback.py`, `check.py` | `test_reactions.py`, `test_playback.py`, `test_check.py` |
| `fit.py`, `outputs.py` | `test_fit.py` |
| `device.py`, `control.py`, `__main__.py` | `test_device.py`, `test_control.py` |
| `usbip.py` | `test_usbip.py` |
| `usbredir.py` | `test_usbredir.py` |
| all of them, through each transport | `test_integration.py` |

- Tests use `ManualClock` and bind sockets to 127.0.0.1 port 0. The whole
  suite stays well under a minute. [Testing](testing.md) shows how to run it.
- A test that holds device bytes names the fixture or vector it took them
  from.
- Each behaviour the code reproduces has a row in [Fidelity](fidelity.md).
  The row gives the behaviour, the mark (seen, measured, reported, decoded,
  assumed, open), and the source as the specs cite it.

## The harness's names

Coldplate's test kit reads some names the earlier fake also offers. They
live here:

| Name | Module |
|---|---|
| `STATUS_LEN`, `SETTINGS_LEN`, `NAMES_LEN`, `FAN_BASES`, `CHANNEL`, `CHANNEL_LEN`, `NO_VALUE`, `SAVE_REPORT`, `checksum_ok`, `sealed`, `u16`, `i16`, `put16` | `reports` |
| `BUSID`, `BUSNUM`, `DEVNUM`, `USBIP_VERSION`, op codes, `EPIPE`, `ECONNRESET`, `recv_exact` | `usbip` |
| `DUMP` (as `FIXTURES`), `SERIAL` | `virtual_octo` |
| `control` | `control` |
