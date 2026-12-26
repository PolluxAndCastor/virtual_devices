import unittest

from devices.octo.plant import Header, Plant
from devices.octo.readout import Readout
from devices.virtual_d5 import VirtualD5
from devices.virtual_fan import RPM, VirtualFan

TICK = 25


def run(model, ms, *args):
    for _ in range(ms // TICK):
        model.step(TICK, *args)


class VirtualFanTest(unittest.TestCase):
    def test_each_fan_settles_on_its_measured_speeds(self):
        for number, speeds in enumerate(RPM, 1):
            fan = VirtualFan(number)
            for power, rpm in ((3000, speeds[7]), (10000, speeds[-1]), (1000, speeds[2])):
                run(fan, 20000, power)
                self.assertAlmostEqual(fan.speed, rpm, delta=2, msg=f"fan {number} at {power}")

    def test_starts_at_10_percent_keeps_turning_at_6_and_stops_at_5(self):
        fan = VirtualFan(2)
        run(fan, 5000, 900)
        self.assertEqual(fan.speed, 0)
        run(fan, 5000, 1000)
        run(fan, 20000, 600)
        self.assertGreater(fan.speed, 100)
        run(fan, TICK, 500)
        self.assertEqual(fan.speed, 0)

    def test_a_start_draws_more_than_the_settled_current(self):
        fan = VirtualFan(1)
        run(fan, 1500, 10000)
        start = fan.current_halves
        run(fan, 20000, 10000)
        self.assertGreater(start, fan.current_halves + 30)

    def test_only_six_fans_were_measured(self):
        for number in (0, 7):
            with self.assertRaises(ValueError):
                VirtualFan(number)


class VirtualD5Test(unittest.TestCase):
    def test_runs_at_full_speed_without_a_signal_and_at_800_rpm_up_to_30_percent(self):
        pump = VirtualD5()
        for power, rpm in ((0, 4813), (1, 798), (3000, 800), (5000, 1756), (10000, 4813)):
            run(pump, 15000, power)
            self.assertAlmostEqual(pump.speed, rpm, delta=2, msg=power)


class ReadoutTest(unittest.TestCase):
    def test_a_jump_shows_at_once_and_a_small_change_creeps(self):
        readout = Readout()
        run(readout, 10000, 1000)
        near = readout.shown
        self.assertAlmostEqual(near, 1000, delta=100)
        run(readout, 120000, 1000)
        self.assertAlmostEqual(readout.shown, 1000, delta=4)
        run(readout, 10000, 1090)
        self.assertTrue(1010 < readout.shown < 1040, readout.shown)
        run(readout, 10000, 1300)
        self.assertGreater(readout.shown, 1200)

    def test_holds_the_last_speed_for_3_s_after_the_pulses_stop(self):
        readout = Readout()
        run(readout, 10000, 1000)
        run(readout, 3000, 0)
        self.assertGreater(readout.shown, 900)
        run(readout, TICK, 0)
        self.assertEqual(readout.shown, 0)


class HeaderTest(unittest.TestCase):
    def test_the_default_plant_is_the_measured_hardware(self):
        headers = Plant().environment()["headers"]
        self.assertEqual(headers, {**{str(n): f"virtual_fan:{n}" for n in range(1, 7)}, "7": "virtual_d5",
                                   "8": "empty:1500"})

    def test_every_header_text_can_be_given_back(self):
        plant = Plant()
        before = plant.environment()["headers"]
        self.assertEqual(plant.set_environment({"headers": before})["headers"], before)

    def test_attaches_and_removes_at_rest(self):
        plant = Plant()
        plant.set_environment({"headers": {"8": "virtual_fan:3", "7": "fan:1200", "1": "virtual_d5"}})
        run(plant, 60000, [5000] * 8)
        fans = plant.readings().fans
        self.assertAlmostEqual(fans[7].rpm, 747, delta=100)
        self.assertAlmostEqual(fans[6].rpm, 600, delta=5)
        self.assertGreater(fans[6].current, 0)
        self.assertAlmostEqual(fans[0].rpm, 1756, delta=100)
        plant.set_environment({"headers": {"8": "empty"}})
        self.assertEqual(plant.readings().fans[7].rpm, 0)

    def test_refuses_what_was_not_measured(self):
        plant = Plant()
        for text in ("virtual_fan:0", "virtual_fan:7", "virtual_fan:x", "virtual_d5:3000"):
            with self.subTest(text), self.assertRaises(ValueError):
                plant.set_environment({"headers": {"8": text}})

    def test_the_pump_shows_full_speed_at_0_volts(self):
        plant = Plant(headers=[Header("virtual_d5")] + [Header("empty")] * 7)
        run(plant, 60000, [0] * 8)
        fan = plant.readings().fans[0]
        self.assertAlmostEqual(fan.rpm, 4813, delta=30)
        self.assertEqual((fan.voltage, fan.current), (0, 0))


if __name__ == "__main__":
    unittest.main()
