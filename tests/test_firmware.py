import unittest
from dataclasses import replace

from virtual_octo import fixture
from virtual_octo.firmware import (
    NEUTRAL, Drive, Firmware, Gains, Override, SoftwareSensors, TargetController, on_curve,
)
from virtual_octo.plant import FanReading, Plant, Readings
from virtual_octo.reports import Channel, FanSetup, Settings, sealed

PRESET, TARGET, CURVE = 0, 1, 2
NONE = 0xFFFF
TICK = 25


def follow(fan_number: int) -> int:
    return 2 + fan_number


def flat(power: int) -> tuple[tuple[int, int], ...]:
    return tuple((1000 + 100 * i, power) for i in range(16))


def curve(*points: tuple[int, int]) -> tuple[tuple[int, int], ...]:
    return tuple(points) + (points[-1],) * (16 - len(points))


def setup(**changes) -> FanSetup:
    base = dict(flags=0, minimum=300, maximum=10000, fallback=10000, chart_rpm=2000,
                hold_minimum=False, start_boost=False)
    return FanSetup(**base | changes)


def channel(**changes) -> Channel:
    base = dict(mode=PRESET, preset=0, source=NONE, target=3500, p=0, i=0, d=0, reset=0,
                hysteresis=0, unknown=1, startup=0, curve=flat(0))
    return Channel(**base | changes)


def settings(fans: dict | None = None, channels: dict | None = None, **changes) -> Settings:
    fans, channels = fans or {}, channels or {}
    base = dict(raw=b"", structure=2, pulses=169, flow_correction=0, sensor_offsets=(0,) * 4,
                fans=tuple(fans.get(n, setup()) for n in range(8)),
                channels=tuple(channels.get(n, channel()) for n in range(8)),
                brightness=255, strip_flags=2, signal_output=1, alarm_switches=0,
                temperature_limits=(5000,) * 4, flow_limit=350, profile=1, checksum=0)
    return Settings(**base | changes)


def readings(temperatures=(None,) * 4, turning=(True,) * 8, flow=None) -> Readings:
    fans = tuple(FanReading(1000 if t else 0, 1216, 0, 0, 0, t) for t in turning)
    return Readings(tuple(temperatures), flow, 1216, fans)


def water(value: int, **kwargs) -> Readings:
    return readings((value, None, None, None), **kwargs)


def s16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 2], "big", signed=True)


def u16(data: bytes, offset: int) -> int:
    return int.from_bytes(data[offset:offset + 2], "big")


def dump_settings() -> Settings:
    raw = fixture("feature-03.bin")
    fans = []
    for n in range(8):
        at = 0x12 + 9 * n
        flags = raw[at]
        fans.append(FanSetup(flags, u16(raw, at + 1), u16(raw, at + 3), u16(raw, at + 5),
                             u16(raw, at + 7), bool(flags & 1), bool(flags & 2)))
    channels = []
    for n in range(8):
        b = 0x5B + 85 * n
        points = tuple((s16(raw, b + 0x14 + 2 * i), u16(raw, b + 0x34 + 2 * i)) for i in range(16))
        channels.append(Channel(raw[b - 1], u16(raw, b), u16(raw, b + 2), s16(raw, b + 4),
                                u16(raw, b + 6), u16(raw, b + 8), u16(raw, b + 10), u16(raw, b + 12),
                                u16(raw, b + 14), u16(raw, b + 16), s16(raw, b + 18), points))
    return Settings(raw, u16(raw, 1), u16(raw, 6), s16(raw, 8),
                    tuple(s16(raw, 0x0A + 2 * n) for n in range(4)), tuple(fans), tuple(channels),
                    raw[0x304], u16(raw, 0x305), raw[0x64F], u16(raw, 0x650),
                    tuple(s16(raw, 0x652 + 2 * n) for n in range(4)), u16(raw, 0x65A), raw[0x65C],
                    u16(raw, 0x65D))


OUTPUT_8, OUTPUT_8_SETUP = 0x2AE, 0x51


def bench(edits: dict[int, bytes]) -> Settings:
    raw = bytearray(fixture("feature-03.bin"))
    for offset, data in edits.items():
        raw[offset:offset + len(data)] = data
    return Settings.parse(sealed(bytes(raw)))


def be16(value: int) -> bytes:
    return (value & 0xFFFF).to_bytes(2, "big")


def bench_target(target: int, p: int = 1400, minimum: int = 300, maximum: int = 10000) -> Settings:
    return bench({OUTPUT_8 - 1: bytes([TARGET]), OUTPUT_8 + 2: be16(0), OUTPUT_8 + 4: be16(target),
                  OUTPUT_8 + 6: be16(p), OUTPUT_8 + 8: be16(0), OUTPUT_8 + 10: be16(0),
                  OUTPUT_8 + 14: be16(0), OUTPUT_8_SETUP + 1: be16(minimum), OUTPUT_8_SETUP + 3: be16(maximum)})


def bench_curve(t: int, mode: int = CURVE) -> Settings:
    edits = {OUTPUT_8 - 1: bytes([mode]), OUTPUT_8: be16(0), OUTPUT_8 + 2: be16(0), OUTPUT_8 + 18: be16(t + 400)}
    for i in range(16):
        edits[OUTPUT_8 + 0x14 + 2 * i] = be16(t - 1000 + 100 * i)
        edits[OUTPUT_8 + 0x34 + 2 * i] = be16(0 if i <= 4 else (i - 4) * 900)
    return bench(edits)


class Run:
    def __init__(self, firmware: Firmware | None = None):
        self.firmware = firmware or Firmware()
        self.now = 0

    def tick(self, s: Settings, r: Readings) -> list[Drive]:
        self.now += TICK
        return self.firmware.tick(s, r, self.now)

    def for_ms(self, ms: int, s: Settings, r: Readings) -> list[Drive]:
        drives = []
        for _ in range(ms // TICK):
            drives = self.tick(s, r)
        return drives

    def fan(self, s: Settings, r: Readings, n: int = 0) -> tuple[int, int]:
        drive = self.tick(s, r)[n]
        return drive.controller, drive.output


class TargetControllerTest(unittest.TestCase):
    def loops(self, error: int, gains: Gains, count: int = 1, controller=None) -> TargetController:
        controller = controller or TargetController()
        for _ in range(count):
            controller.run_loop(error, gains)
        return controller

    def test_p_gives_3_9_percent_per_kelvin_at_1000(self):
        gains = Gains(1000, 0, 0, 40, 0)
        self.assertEqual(self.loops(100, gains).output(100, gains), 390)

    def test_i_adds_0_3_percent_a_second_per_kelvin_at_1000(self):
        gains = Gains(0, 1000, 0, 40, 0)
        self.assertEqual(self.loops(100, gains, 40).output(100, gains), 30)

    def test_i_4000_at_2_kelvin_gives_2_44_percent_a_second_both_ways_stopping_at_0(self):
        gains = Gains(0, 4000, 0, 40, 0)
        controller = self.loops(200, gains, 40)
        self.assertEqual(controller.output(200, gains), 244)
        self.loops(-200, gains, 40, controller)
        self.assertEqual(controller.output(-200, gains), 0)
        self.assertEqual(controller.integral, 0)

    def test_reset_time_plays_no_part_in_i(self):
        outputs = {self.loops(100, Gains(0, 1000, 0, r, 0), 40).output(100, Gains(0, 1000, 0, r, 0))
                   for r in (0, 1, 5, 40, 100)}
        self.assertEqual(outputs, {30})

    def test_p_and_d_are_added_then_floored_once(self):
        gains = Gains(1, 0, 4095, 0, 0)
        controller = TargetController()
        controller.memory = 0
        controller.run_loop(1, gains)
        self.assertEqual(controller.memory, 1)
        self.assertEqual(controller.output(1, gains), (16 + 4095) >> 12)

    def test_d_memory_swings_0_64_and_0_percent_second_by_second(self):
        gains = Gains(0, 0, 1000, 40, 0)
        controller = TargetController()
        controller.memory = -165
        seen = []
        for _ in range(4):
            self.loops(100, gains, 40, controller)
            seen.append(controller.output(100, gains))
        self.assertEqual(seen, [64, 0, 64, 0])

    def test_d_memory_steps_every_nth_loop_and_reset_0_counts_as_1(self):
        for reset, steps in ((0, 8), (1, 8), (4, 2)):
            controller = TargetController()
            memories = []
            for _ in range(8):
                controller.run_loop(100, Gains(0, 0, 0, reset, 0))
                memories.append(controller.memory)
            changes = sum(1 for a, b in zip([0] + memories, memories) if a != b)
            self.assertEqual(changes, steps, reset)

    def test_hysteresis_is_a_dead_band_and_its_edge_is_outside(self):
        gains = Gains(1000, 0, 0, 0, 20)
        controller = self.loops(100, gains)
        self.assertEqual(controller.output(19, gains), 390)
        self.assertEqual(controller.output(-19, gains), 390)
        self.assertEqual(controller.output(20, gains), 78)

    def test_d_memory_goes_on_stepping_inside_the_band(self):
        gains = Gains(0, 0, 0, 0, 50)
        controller = self.loops(10, gains, 3)
        self.assertEqual(controller.memory, 10)
        self.assertEqual(controller.loops, 3)

    def test_p_30000_overflows_as_measured(self):
        gains = Gains(30000, 0, 0, 1, 0)
        cases = {4470: 10000, 4475: 0, 9000: 6111, 12000: 10000, 20000: 10000, 30000: 10000,
                 -4475: 10000, -9000: 0}
        for error, output in cases.items():
            self.assertEqual(self.loops(error, gains).output(error, gains), output, error)

    def test_i_30000_holds_at_270_kelvin_and_cycles_above_279(self):
        gains = Gains(0, 30000, 0, 1, 0)
        controller = self.loops(27000, gains, 10)
        self.assertEqual(controller.output(27000, gains), 10000)
        for error, step in ((27900, 6385), (28000, 6408), (29000, 6637)):
            controller = TargetController()
            seen = []
            for _ in range(6):
                controller.run_loop(error, gains)
                seen.append(controller.output(error, gains))
            self.assertEqual(seen, [step, 10000, 0, step, 10000, 0], error)

    def test_below_zero_target_minus_5_p_2560(self):
        gains = Gains(2560, 0, 0, 1, 0)
        cases = {-800: 0, -550: 0, -500: 0, -499: 10, -400: 1000, -200: 3000, 0: 5000, 300: 8000}
        for source, output in cases.items():
            error = source + 500
            self.assertEqual(self.loops(error, gains).output(error, gains), output, source)
        self.assertEqual(self.loops(-700, gains).output(-700, gains), 0)


class SoftwareSensorsTest(unittest.TestCase):
    def test_a_value_runs_out_15_s_after_its_last_real_value(self):
        sensors = SoftwareSensors()
        sensors.supply([1234] + [None] * 15, 1000)
        sensors.supply([None] * 16, 10_000)
        self.assertEqual(sensors.values(15_975)[0], 1234)
        self.assertIsNone(sensors.values(16_000)[0])
        self.assertEqual(sensors.values(16_000)[1:], (None,) * 15)

    def test_a_new_value_renews_and_clear_drops_all(self):
        sensors = SoftwareSensors()
        sensors.supply([1] * 16, 0)
        sensors.supply([2] + [None] * 15, 10_000)
        self.assertEqual(sensors.values(20_000), (2,) + (None,) * 15)
        sensors.clear()
        self.assertEqual(sensors.values(20_000), (None,) * 16)

    def test_ends_of_the_range_are_values(self):
        sensors = SoftwareSensors()
        sensors.supply([-0x8000, 0x7FFE] + [None] * 14, 0)
        self.assertEqual(sensors.values(0)[:2], (-0x8000, 0x7FFE))


class CurveTest(unittest.TestCase):
    def test_floors_between_points_and_holds_the_ends(self):
        points = curve((-500, 4000), (500, 8000))
        cases = {-4000: 4000, -3000: 4000, -800: 4000, -200: 5200, 0: 6000, 300: 7200,
                 -499: 4004, 499: 7996, 4000: 8000}
        for at, power in cases.items():
            self.assertEqual(on_curve(points, at), power, at)

    def test_dump_curves_at_33_87_give_the_reported_controller_outputs(self):
        s = dump_settings()
        self.assertEqual(on_curve(s.channels[2].curve, 3387), 3080)
        self.assertEqual(on_curve(s.channels[6].curve, 3387), 3117)


class FirmwareTest(unittest.TestCase):
    def test_dump_settings_give_the_dump_status_outputs(self):
        run = Run()
        drives = run.tick(dump_settings(), water(3387))
        self.assertEqual([d.controller for d in drives], [3080] * 6 + [3117, 0])
        self.assertEqual([d.output for d in drives], [3287] * 6 + [3323, 0])
        status = run.firmware.controller_status()
        self.assertEqual([c.output for c in status], [3080] * 6 + [3117, 0, 10000, 10000])
        self.assertEqual({(c.input_offset, c.output_offset, c.scale) for c in status}, {(0, 0, 1000)})

    def test_fitting_floors_3_percent_plus_0_97_times_controller(self):
        cases = {2734: 2951, 2737: 2954, 2588: 2810, 2585: 2807, 2697: 2916, 3080: 3287,
                 3117: 3323, 3019: 3228}
        for controller, output in cases.items():
            s = settings(channels={0: channel(mode=CURVE, source=0, curve=flat(controller))})
            self.assertEqual(Run().fan(s, water(3000)), (controller, output), controller)

    def test_preset_is_exact_whatever_the_limits(self):
        for preset in (100, 3000, 10000):
            s = settings(fans={0: setup(minimum=2000, maximum=6000, flags=1, hold_minimum=True)},
                         channels={0: channel(preset=preset)})
            self.assertEqual(Run().fan(s, readings()), (preset, preset))

    def test_preset_0_gives_0_also_with_hold_minimum(self):
        s = settings(fans={0: setup(minimum=2000, flags=1, hold_minimum=True)})
        self.assertEqual(Run().fan(s, readings()), (0, 0))

    def test_preset_never_falls_back_and_the_target_state_stands_still(self):
        run = Run()
        target = settings(channels={0: channel(mode=TARGET, source=0, target=3000, i=1000)})
        run.for_ms(1000, target, water(3100))
        state = vars(run.firmware.targets[0]).copy()
        preset = replace(target, channels=(replace(target.channels[0], mode=PRESET, preset=2000),)
                         + target.channels[1:])
        self.assertEqual(run.fan(preset, readings()), (2000, 2000))
        run.for_ms(1000, preset, water(3100))
        self.assertEqual(vars(run.firmware.targets[0]), state)

    def test_target_runs_one_loop_a_tick_and_stands_still_without_a_value(self):
        run = Run()
        s = settings(channels={0: channel(mode=TARGET, source=5, target=3000, i=1000)})
        run.firmware.software.supply([3100] + [None] * 15, 0)
        run.for_ms(1000, s, readings())
        self.assertEqual(run.firmware.targets[0].loops, 40)
        self.assertEqual(run.firmware.drives[0].controller, 30)
        run.for_ms(20_000, s, readings())
        self.assertEqual(run.firmware.targets[0].loops, 14_975 // TICK)
        self.assertEqual(run.firmware.drives[0].output, 10000)

    def test_target_output_is_fitted_between_minimum_and_maximum(self):
        s = settings(fans={0: setup(minimum=2000, maximum=6000)},
                     channels={0: channel(mode=TARGET, source=0, target=3000, p=1000)})
        self.assertEqual(Run().fan(s, water(3100)), (390, 2156))

    def test_follower_gets_the_followed_fans_outputs_and_ignores_its_own_limits(self):
        own = setup(minimum=5000, maximum=6000, fallback=0, flags=1, hold_minimum=True)
        s = settings(fans={1: own}, channels={0: channel(mode=CURVE, source=0, curve=flat(3080)),
                                              1: channel(mode=follow(1))})
        run = Run()
        run.firmware.overrides[1] = Override(500, 500, 2000)
        drives = run.tick(s, water(3000))
        self.assertEqual((drives[1].controller, drives[1].output), (3080, 3287))

    def test_follow_chains_and_self_follow_keeps_its_output(self):
        s = settings(channels={0: channel(preset=4000), 1: channel(mode=follow(1)),
                               2: channel(mode=follow(2)), 3: channel(preset=2500)})
        run = Run()
        run.tick(s, readings())
        s = replace(s, channels=s.channels[:3] + (channel(mode=follow(4)),) + s.channels[4:])
        drives = run.tick(s, readings())
        self.assertEqual([d.output for d in drives[:4]], [4000, 4000, 4000, 2500])

    def test_a_loop_of_followers_or_an_unknown_mode_keeps_the_last_drive(self):
        run = Run()
        s = settings(channels={0: channel(preset=1500), 1: channel(preset=2500)})
        run.tick(s, readings())
        s = settings(channels={0: channel(mode=follow(2)), 1: channel(mode=follow(1)),
                               2: channel(mode=11)})
        drives = run.tick(s, readings())
        self.assertEqual([d.output for d in drives[:3]], [1500, 2500, 0])

    def test_only_the_followers_own_start_boost_acts(self):
        s = settings(fans={0: setup(flags=2, start_boost=True)},
                     channels={0: channel(preset=3000), 1: channel(mode=follow(1))})
        drives = Run().tick(s, readings(turning=(False,) * 8))
        self.assertEqual((drives[0].output, drives[0].boosting), (10000, True))
        self.assertEqual((drives[1].controller, drives[1].output, drives[1].boosting), (3000, 3000, False))
        s = replace(s, fans=(setup(),) + (setup(flags=2, start_boost=True),) + s.fans[2:])
        drives = Run().tick(s, readings(turning=(False,) * 8))
        self.assertEqual((drives[1].output, drives[1].boosting), (10000, True))

    def test_fallback_is_exact_for_curve_and_target_and_ignores_overrides(self):
        own = setup(minimum=2000, maximum=6000, fallback=4500)
        for mode in (CURVE, TARGET):
            for source, r in ((NONE, water(3000)), (1, water(3000)), (4, water(3000)), (20, water(3000))):
                run = Run()
                run.firmware.overrides[0] = Override(100, 100, 2000)
                s = settings(fans={0: own}, channels={0: channel(mode=mode, source=source, p=1000)})
                self.assertEqual(run.fan(s, r), (4500, 4500), (mode, source))

    def test_fallback_0_switches_off_even_with_hold_minimum(self):
        s = settings(fans={0: setup(fallback=0, flags=1, hold_minimum=True)},
                     channels={0: channel(mode=CURVE, source=NONE)})
        self.assertEqual(Run().fan(s, readings()), (0, 0))

    def test_software_sensor_source_falls_back_15_s_after_its_last_value(self):
        run = Run()
        s = settings(fans={0: setup(fallback=4500)},
                     channels={0: channel(mode=CURVE, source=20, curve=flat(5000))})
        run.firmware.software.supply([None] * 15 + [3000], 0)
        run.for_ms(14_975, s, readings())
        self.assertEqual(run.firmware.drives[0].controller, 5000)
        self.assertEqual(run.firmware.sensed.software[15], 3000)
        run.tick(s, readings())
        self.assertEqual(run.firmware.drives[0].controller, 4500)
        self.assertIsNone(run.firmware.sensed.software[15])

    def test_curve_start_cases_with_startup_25_degrees(self):
        points = curve((2100, 0), (2400, 2001))
        own = setup(minimum=2000, maximum=6000)

        def case(before: Channel, fallback: int) -> tuple[int, int]:
            run = Run()
            s = settings(fans={0: replace(own, fallback=fallback)}, channels={0: before})
            run.tick(s, water(1500))
            s = settings(fans={0: replace(own, fallback=fallback)},
                         channels={0: channel(mode=CURVE, source=0, startup=2500, curve=points)})
            if before.mode == CURVE:
                run.tick(s, water(1500))
                run.tick(s, water(None))
            return run.fan(s, water(2200))

        stopped = channel(mode=CURVE, source=0, startup=2500, curve=points)
        self.assertEqual(case(stopped, 4500), (667, 2266))
        self.assertEqual(case(stopped, 0), (0, 0))
        self.assertEqual(case(channel(preset=3000), 4500), (667, 2266))
        self.assertEqual(case(channel(preset=0), 4500), (0, 0))

    def test_curve_below_zero_stops_and_starts_at_the_startup_temperature(self):
        points = curve((-500, 0), (500, 8000))
        run = Run()
        s = settings(channels={0: channel(mode=CURVE, source=5, startup=-200, curve=points)})

        def at(value: int) -> int:
            run.firmware.software.supply([value] + [None] * 15, run.now)
            return run.fan(s, readings())[0]

        self.assertEqual([at(v) for v in (-800, -400, -300, -201, -200)], [0, 0, 0, 0, 2400])
        self.assertEqual(at(-400), 800)
        run = Run()
        s = replace(s, channels=(replace(s.channels[0], startup=-2000),) + s.channels[1:])
        self.assertEqual([at(v) for v in (-800, -499)], [0, 8])

    def test_curve_stopped_gives_the_minimum_with_hold_minimum_which_is_not_running(self):
        s = settings(fans={0: setup(minimum=2000, flags=1, hold_minimum=True)},
                     channels={0: channel(mode=CURVE, source=0, startup=2500,
                                          curve=curve((2100, 0), (2400, 2001)))})
        run = Run()
        self.assertEqual(run.fan(s, water(1500)), (0, 2000))
        self.assertEqual(run.fan(s, water(2200)), (0, 2000))
        self.assertEqual(run.fan(s, water(2500)), (2001, 2000 + 2001 * 8000 // 10000))
        self.assertEqual(run.fan(s, water(2200))[0], 667)

    def test_overrides_as_measured_on_a_preset(self):
        cases = (((0, 1000, 2000), 3000, 8000), ((2080, 2080, 2000), 0, 8320),
                 ((2080, 0, 2000), 0, 4160))
        for over, preset, output in cases:
            run = Run()
            run.firmware.overrides[0] = Override(*over)
            s = settings(fans={0: setup(minimum=2000, maximum=6000)}, channels={0: channel(preset=preset)})
            self.assertEqual(run.fan(s, readings()), (output, output), over)

    def test_override_on_a_curve_shifts_the_input_scales_the_output_and_is_echoed(self):
        run = Run()
        run.firmware.overrides[0] = Override(-200, 100, 1500)
        s = settings(channels={0: channel(mode=CURVE, source=0, curve=curve((2000, 1000), (3000, 3000)))})
        self.assertEqual(run.fan(s, water(2700)), (3150, 300 + 3150 * 9700 // 10000))
        self.assertEqual(run.firmware.controller_status()[0].output, 3150)
        self.assertEqual(run.firmware.controller_status()[0].input_offset, -200)

    def test_override_result_is_kept_between_0_and_100_percent(self):
        for over, expected in (((0, -5000, 1000), 0), ((0, 0, 5000), 10000)):
            run = Run()
            run.firmware.overrides[0] = Override(*over)
            self.assertEqual(run.fan(settings(channels={0: channel(preset=3000)}), readings())[0], expected)

    def test_power_on_restores_neutral_overrides_no_software_values_and_running_controllers(self):
        run = Run()
        run.firmware.overrides[3] = Override(1, 2, 3)
        run.firmware.software.supply([5] * 16, 0)
        run.firmware.running[0] = False
        run.firmware.power_on()
        self.assertEqual(run.firmware.overrides, [NEUTRAL] * 10)
        self.assertEqual(run.firmware.software.values(0), (None,) * 16)
        self.assertEqual(run.firmware.running, [True] * 8)

    def test_strip_controllers_echo_the_scale_and_full_brightness(self):
        firmware = Firmware()
        firmware.overrides[8] = Override(0, 0, 1235)
        self.assertEqual([(c.scale, c.output) for c in firmware.controller_status()[8:]],
                         [(1235, 10000), (1000, 10000)])

    def test_start_boost_gives_100_percent_until_the_speed_signal_shows(self):
        s = settings(fans={0: setup(flags=2, start_boost=True)}, channels={0: channel(preset=3000)})
        run = Run()
        standing = readings(turning=(False,) * 8)
        drive = run.tick(s, standing)[0]
        self.assertEqual((drive.controller, drive.output, drive.boosting), (3000, 10000, True))
        self.assertEqual(run.firmware.flags[0], 0x04)
        drive = run.tick(s, readings())[0]
        self.assertEqual((drive.output, drive.boosting, run.firmware.flags[0]), (3000, False, 0))
        s0 = settings(fans={0: setup(flags=2, start_boost=True)})
        self.assertFalse(run.tick(s0, standing)[0].boosting)

    def test_boost_on_a_header_without_speed_holds_100_percent_and_flags_0x0c(self):
        s = settings(fans={7: setup(flags=2, start_boost=True)}, channels={7: channel(preset=1000)})
        run = Run()
        drives = run.for_ms(6000, s, readings(turning=(False,) * 8))
        self.assertEqual(drives[7].output, 10000)
        self.assertEqual(run.firmware.flags[7], 0x0C)

    def test_no_speed_flag_5_s_after_output_without_speed_and_gone_at_0(self):
        s = settings(channels={7: channel(preset=1000)})
        run = Run()
        standing = readings(turning=(False,) * 8)
        run.for_ms(5000, s, standing)
        self.assertEqual(run.firmware.flags[7], 0)
        run.tick(s, standing)
        self.assertEqual(run.firmware.flags[7], 0x08)
        self.assertEqual(run.firmware.alarms_now, 0)
        run.tick(settings(), standing)
        self.assertEqual(run.firmware.flags[7], 0)

    def test_speed_alarm_after_5_s_and_none_at_0_percent(self):
        s = settings(channels={7: channel(preset=1000)}, alarm_switches=0x80 | 0x40)
        run = Run()
        standing = readings(turning=(False,) * 8)
        run.for_ms(5000, s, standing)
        self.assertEqual(run.firmware.alarms_now, 0)
        drives = run.tick(s, standing)
        self.assertEqual((run.firmware.alarms_now, run.firmware.alarms_seen), (0x80, 0x80))
        self.assertEqual(drives[7].output, 1000)

    def test_temperature_alarm_above_the_limit_after_2_s_strictly_above(self):
        s = settings(alarm_switches=0x100, temperature_limits=(4000, 5000, 5000, 5000))
        run = Run()
        run.for_ms(5000, s, water(4000))
        self.assertEqual(run.firmware.alarms_now, 0)
        run.for_ms(2000, s, water(4001))
        self.assertEqual(run.firmware.alarms_now, 0)
        run.tick(s, water(4001))
        self.assertEqual(run.firmware.alarms_now, 0x100)

    def test_temperature_alarm_counts_the_sensor_offset(self):
        s = settings(alarm_switches=0x100, temperature_limits=(4000,) * 4,
                     sensor_offsets=(1500, 0, 0, 0))
        run = Run()
        run.for_ms(2025, s, water(3000))
        self.assertEqual(run.firmware.alarms_now, 0x100)
        self.assertEqual(run.firmware.sensed.temperatures[0], 4500)

    def test_temperature_alarm_for_a_sensor_not_connected_between_1_69_and_2_69_s(self):
        for bit in (0x400, 0x800):
            run = Run()
            run.for_ms(10_000, settings(), water(3000))
            s = settings(alarm_switches=bit)
            run.for_ms(1700, s, water(3000))
            self.assertEqual(run.firmware.alarms_now, 0, "R:b17: clear at 1.69 s")
            run.for_ms(1000, s, water(3000))
            self.assertEqual((run.firmware.alarms_now, run.firmware.alarms_seen), (bit, bit), "R:b17: 2.69 s")
            run.tick(settings(), water(3000))
            self.assertEqual((run.firmware.alarms_now, run.firmware.alarms_seen), (0, 0))

    def test_negative_limit_is_signed(self):
        s = bench({0x650: be16(0x100), 0x652: bytes.fromhex("ff9c")})
        self.assertEqual(s.temperature_limits[0], -100)
        run = Run()
        run.for_ms(1800, s, water(3284))
        self.assertEqual(run.firmware.alarms_now, 0, "R:b18: clear at 1.79 s")
        run.for_ms(1000, s, water(3284))
        self.assertEqual(run.firmware.alarms_now, 0x100, "R:b18: 2.79 s")

    def test_speed_alarm_switched_on_at_a_standing_fan_raises_at_once_and_changes_nothing(self):
        preset = settings(channels={7: channel(preset=1000)})
        run = Run()
        standing = readings(turning=(False,) * 8)
        run.for_ms(8000, preset, standing)
        self.assertEqual(run.firmware.flags[7], 0x08)
        drives = run.tick(replace(preset, alarm_switches=0x80), standing)
        self.assertEqual((run.firmware.alarms_now, run.firmware.alarms_seen), (0x80, 0x80), "R:b17")
        self.assertEqual((drives[7].controller, drives[7].output), (1000, 1000))
        run.tick(preset, standing)
        self.assertEqual((run.firmware.alarms_now, run.firmware.alarms_seen, run.firmware.flags[7]), (0, 0, 0x08))

    def test_seen_alarms_stay_until_their_switch_goes_off(self):
        s = settings(alarm_switches=0x200)
        run = Run()
        run.for_ms(3000, s, water(3000))
        run.for_ms(1000, s, readings((3000, 3000, None, None)))
        self.assertEqual((run.firmware.alarms_now, run.firmware.alarms_seen), (0, 0x200))
        run.tick(settings(), water(3000))
        self.assertEqual(run.firmware.alarms_seen, 0)

    def test_flow_alarm_below_the_limit_without_a_meter(self):
        run = Run()
        run.for_ms(3000, settings(alarm_switches=0x1000), readings())
        self.assertEqual(run.firmware.alarms_now, 0x1000)
        run = Run()
        run.for_ms(3000, settings(alarm_switches=0x1000), readings(flow=400 * 169))
        self.assertEqual(run.firmware.alarms_now, 0)

    def test_flow_from_pulses_and_correction_and_as_a_source(self):
        run = Run()
        s = settings(channels={0: channel(mode=CURVE, source=4, curve=curve((1000, 1000), (2000, 2000)))})
        run.tick(s, readings(flow=120 * 169))
        self.assertEqual((run.firmware.sensed.flow, run.firmware.sensed.flow_valid), (1200, True))
        self.assertEqual(run.firmware.drives[0].controller, 1200)
        run.tick(replace(s, flow_correction=-500), readings(flow=120 * 169))
        self.assertEqual(run.firmware.sensed.flow, 1140)
        run.tick(s, readings())
        self.assertEqual((run.firmware.sensed.flow, run.firmware.sensed.flow_valid), (0, False))

    def test_signal_output_modes_act_on_alarms_raised_now(self):
        raised = settings(alarm_switches=0x200)
        for mode, quiet, alarm in ((0, True, False), (2, False, True), (3, True, False), (7, False, False)):
            run = Run()
            run.tick(settings(signal_output=mode), water(3000))
            self.assertEqual(run.firmware.signal, quiet, mode)
            run.for_ms(2025, replace(raised, signal_output=mode), water(3000))
            self.assertEqual(run.firmware.signal, alarm, mode)

    def test_signal_output_1_pulses_1_s_on_a_new_alarm(self):
        run = Run()
        s = settings(alarm_switches=0x200, signal_output=1)
        run.for_ms(2025, s, water(3000))
        self.assertTrue(run.firmware.signal)
        run.for_ms(975, s, water(3000))
        self.assertTrue(run.firmware.signal)
        run.tick(s, water(3000))
        self.assertFalse(run.firmware.signal)


class BenchTest(unittest.TestCase):
    def test_target_then_curve_below_startup_keeps_running(self):
        run = Run()
        self.assertEqual(run.fan(bench_target(3132), water(3332), 7), (1093, 1360), "R:b13 step 1")
        self.assertEqual(run.fan(bench_curve(3332), water(3332), 7), (5400, 5538), "R:b13 step 2")
        self.assertEqual(run.fan(bench_curve(3332), water(3331), 7), (5391, 5529), "R:b13 step 2")

    def test_follow_then_curve_below_startup_keeps_running(self):
        run = Run()
        self.assertEqual(run.fan(bench({}), water(3332), 7), (0, 0), "R:b13 step 3")
        self.assertEqual(run.fan(bench_curve(3332, mode=5), water(3332), 7), (2857, 3071), "R:b13 step 4")
        self.assertEqual(run.fan(bench_curve(3332), water(3331), 7), (5391, 5529), "R:b13 step 5")

    def test_preset_0_then_curve_below_startup_stays_stopped(self):
        run = Run()
        run.tick(bench({}), water(3322))
        self.assertEqual(run.fan(bench_curve(3332), water(3322), 7), (0, 0), "B:37-38")

    def test_p_above_32767_gives_0_above_the_target(self):
        for p in (0x8000, 0xFFFF):
            s = bench_target(3107, p=p)
            self.assertEqual(s.channels[7].p, p - 0x10000, "read signed: the model's choice")
            self.assertEqual(Run().fan(s, water(3308), 7), (0, 0), f"R:b14 P {p:#x}")

    def test_minimum_above_maximum_fits_and_truncates_toward_zero(self):
        s = bench_target(3107, minimum=6000, maximum=4000)
        for sensor, pair in ((3299, (1050, 5790)), (3297, (1039, 5793)), (3294, (1022, 5796))):
            self.assertEqual(Run().fan(s, water(sensor), 7), pair, "R:b14")


class BoostCycleTest(unittest.TestCase):
    def test_a_fan_asked_3_percent_with_boost_cycles_in_about_6_s(self):
        plant = Plant()
        run = Run()
        s = settings(fans={0: setup(flags=2, start_boost=True)}, channels={0: channel(preset=300)})
        starts = []
        boosting = False
        for _ in range(30_000 // TICK):
            drives = run.tick(s, plant.readings())
            if drives[0].boosting and not boosting:
                starts.append(run.now)
            boosting = drives[0].boosting
            plant.step(TICK, [d.output for d in drives])
        gaps = {b - a for a, b in zip(starts, starts[1:])}
        self.assertGreaterEqual(len(starts), 4)
        self.assertTrue(all(5000 <= gap <= 7000 for gap in gaps), gaps)


if __name__ == "__main__":
    unittest.main()
