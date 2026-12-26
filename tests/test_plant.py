import math
import unittest

from virtual_octo.plant import Header, Noise, Plant

TICK = 25


def run(plant: Plant, ms: int, powers) -> None:
    for _ in range(ms // TICK):
        plant.step(TICK, powers)


def generic() -> Plant:
    speeds = (1680, 1450, 1380, 1335, 1465, 1360)
    return Plant(headers=[Header("fan", rpm) for rpm in speeds] + [Header("pump", 2780, 0), Header("empty")])


def only(fan: int, power: int) -> list[int]:
    powers = [0] * 8
    powers[fan] = power
    return powers


class NoiseTest(unittest.TestCase):
    def test_xorshift32_from_the_demo_seed_repeats_and_stays_within_half(self):
        a, b = Noise(0x2F6E2B1D), Noise(0x2F6E2B1D)
        first = [a.next() for _ in range(1000)]
        self.assertEqual(first, [b.next() for _ in range(1000)])
        self.assertTrue(all(-0.5 <= x < 0.5 for x in first))
        x = 0x2F6E2B1D
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        self.assertEqual(first[0], (x >> 8) / 2**24 - 0.5)


class FanTest(unittest.TestCase):
    def test_starts_at_10_percent_not_at_8(self):
        plant = Plant()
        run(plant, 5000, only(0, 800))
        self.assertEqual(plant.readings().fans[0].rpm, 0)
        run(plant, 5000, only(0, 1000))
        self.assertGreater(plant.readings().fans[0].rpm, 0)

    def test_speed_signal_2_s_after_a_start_and_reading_held_3_s_after_a_stop(self):
        plant = generic()
        run(plant, 1975, only(0, 10000))
        self.assertFalse(plant.readings().fans[0].speed_signal)
        plant.step(TICK, only(0, 10000))
        self.assertTrue(plant.readings().fans[0].speed_signal)
        run(plant, 10000, only(0, 10000))
        run(plant, 3000, only(0, 500))
        held = plant.readings().fans[0]
        self.assertTrue(held.speed_signal)
        self.assertGreater(held.rpm, 0)
        plant.step(TICK, only(0, 500))
        self.assertEqual((plant.readings().fans[0].rpm, plant.readings().fans[0].speed_signal), (0, False))

    def test_keeps_turning_above_5_percent_once_started(self):
        plant = Plant()
        run(plant, 5000, only(0, 3000))
        run(plant, 10000, only(0, 600))
        self.assertTrue(plant.readings().fans[0].speed_signal)

    def test_speed_settles_at_full_speed_times_output(self):
        plant = generic()
        run(plant, 60000, [5000] * 8)
        rpms = [f.rpm for f in plant.readings().fans]
        for rpm, full in zip(rpms[:7], (1680, 1450, 1380, 1335, 1465, 1360, 2780)):
            self.assertAlmostEqual(rpm, full / 2, delta=5)
        self.assertEqual(rpms[7], 0)

    def test_default_fans_follow_the_measured_speeds(self):
        plant = Plant()
        plant.set_environment({"headers": {"2": "fan:2000"}})
        run(plant, 120000, [2669] * 6 + [1, 0])
        for fan, rpm in zip(plant.readings().fans, (455, 534, 377, 362, 377, 371)):
            self.assertAlmostEqual(fan.rpm, rpm, delta=25, msg="R:a14 with a custom fan on output 2")

    def test_currents_and_powers_at_32_87_percent_match_the_dump(self):
        plant = Plant()
        powers = [3287] * 6 + [3323, 0]
        run(plant, 30000, powers)
        fans = plant.readings().fans
        for fan, halves in zip(fans, (27, 6, 6, 8, 8, 7, 0, 0)):
            self.assertAlmostEqual(fan.current_halves, halves, delta=1, msg="input-01.bin 0x21")
            self.assertEqual(fan.current, fan.current_halves // 2)
        self.assertEqual([f.voltage for f in fans], [1216] * 7 + [0])
        self.assertGreater(fans[6].rpm, 0)

    def test_power_and_torque_follow_the_words(self):
        plant = Plant()
        run(plant, 30000, [6000] * 8)
        for fan in plant.readings().fans[:6]:
            self.assertEqual(fan.electrical, fan.voltage * fan.current // 1000)
            self.assertEqual(fan.torque, int(fan.electrical / (fan.rpm * 2 * math.pi / 60) * 100))

    def test_a_standing_fan_given_power_draws_7_ma(self):
        plant = Plant()
        plant.step(TICK, only(0, 300))
        self.assertEqual(plant.readings().fans[0].current, 7)
        self.assertAlmostEqual(plant.readings().fans[0].current_halves, 15, delta=1)
        plant.step(TICK, only(1, 300))
        self.assertEqual(plant.readings().fans[1].current_halves, 0)

    def test_empty_header_has_supply_voltage_but_no_speed_or_current(self):
        plant = Plant()
        run(plant, 10000, only(7, 4000))
        fan = plant.readings().fans[7]
        self.assertEqual((fan.rpm, fan.voltage, fan.current, fan.torque, fan.speed_signal),
                         (0, 1216, 0, 0, False))
        plant.step(TICK, [0] * 8)
        self.assertEqual(plant.readings().fans[7].voltage, 0)

    def test_power_cut_stops_every_fan(self):
        plant = Plant()
        run(plant, 10000, [5000] * 8)
        plant.power_cut()
        self.assertEqual({(f.rpm, f.speed_signal) for f in plant.readings().fans}, {(0, False)})


class EnvironmentTest(unittest.TestCase):
    def test_water_drifts_between_20_and_45_and_repeats_with_the_seed(self):
        a, b = Plant(), Plant()
        seen = set()
        for _ in range(100):
            run(a, 1000, [0] * 8)
            run(b, 1000, [0] * 8)
            seen.add(a.readings().temperatures[0])
            self.assertEqual(a.readings(), b.readings())
        self.assertGreater(len(seen), 10)
        self.assertTrue(all(2000 <= t <= 4500 for t in seen))
        self.assertEqual(a.readings().temperatures[1:], (None, None, None))

    def test_fixed_water_and_sensors(self):
        plant = Plant()
        env = plant.set_environment({"water": 31.5, "sensors": {"2": 25.25, "3": "none"}})
        run(plant, 5000, [0] * 8)
        self.assertEqual(plant.readings().temperatures, (3150, 2525, None, None))
        self.assertEqual(env["water"], 31.5)
        self.assertEqual(env["sensors"], {"2": 25.25, "3": "none"})
        plant.set_environment({"sensors": {"1": "none"}})
        self.assertIsNone(plant.readings().temperatures[0])

    def test_no_drift_keeps_the_water(self):
        plant = Plant()
        plant.set_environment({"drift": False})
        run(plant, 30000, [0] * 8)
        self.assertEqual(plant.readings().temperatures[0], 3350)

    def test_flow_meter_pulses(self):
        plant = Plant()
        self.assertIsNone(plant.readings().flow_pulses_per_hour)
        plant.set_environment({"flow": 120})
        self.assertEqual(plant.readings().flow_pulses_per_hour, 120 * 169)
        plant.set_environment({"pulses": 509})
        self.assertEqual(plant.readings().flow_pulses_per_hour, 120 * 509)
        plant.set_environment({"flow": None})
        self.assertIsNone(plant.readings().flow_pulses_per_hour)

    def test_headers_change_in_place_keeping_their_speed(self):
        plant = generic()
        run(plant, 30000, [5000] * 8)
        before = plant.readings().fans[0].rpm
        env = plant.set_environment({"headers": {"1": "fan:3000", "7": "empty"}})
        self.assertEqual(env["headers"]["1"], "fan:3000")
        self.assertEqual(env["headers"]["7"], "empty:2780")
        self.assertEqual(plant.readings().fans[0].rpm, before)
        self.assertEqual(plant.readings().fans[6].rpm, 0)
        run(plant, 60000, [5000] * 8)
        self.assertAlmostEqual(plant.readings().fans[0].rpm, 1500, delta=5)

    def test_supply_sets_the_fan_voltage(self):
        plant = Plant()
        plant.set_environment({"supply": 12.17})
        plant.step(TICK, [100] * 8)
        self.assertEqual({f.voltage for f in plant.readings().fans}, {1217})
        self.assertEqual(plant.readings().supply, 1217)

    def test_bad_changes_are_refused(self):
        plant = Plant()
        for changes in ({"rain": 1}, {"headers": {"9": "fan"}}, {"headers": {"1": "blower:100"}},
                        {"sensors": {"5": 20}}, {"pulses": 0}):
            with self.assertRaises(ValueError):
                plant.set_environment(changes)

    def test_a_refused_change_applies_nothing_and_nan_is_refused(self):
        plant = Plant()
        before = plant.environment()
        for changes in ({"water": 40, "sensors": {"9": 1}}, {"water": float("nan")}, {"water": "inf"},
                        {"sensors": {"2": float("nan")}}, {"flow": float("inf")}, {"supply": "x"},
                        {"water": 40, "headers": {"1": "fan:1500", "2": "blower"}}, {"water": 400}):
            with self.subTest(changes), self.assertRaises(ValueError):
                plant.set_environment(changes)
            self.assertEqual(plant.environment(), before)
        plant.step(TICK, [5000] * 8)
        self.assertIsNotNone(plant.readings().temperatures[0])

    def test_custom_headers(self):
        plant = Plant(headers=[Header("pump", 3000, 0)] + [Header("empty", 0)] * 7)
        run(plant, 30000, [10000] * 8)
        fans = plant.readings().fans
        self.assertAlmostEqual(fans[0].rpm, 3000, delta=5)
        self.assertEqual(fans[0].current, 0)
        with self.assertRaises(ValueError):
            Plant(headers=[Header()])


if __name__ == "__main__":
    unittest.main()
