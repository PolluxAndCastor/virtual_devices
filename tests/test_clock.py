import threading
import unittest

from virtual_octo.clock import ManualClock, RealClock


class ManualClockTest(unittest.TestCase):
    def test_callbacks_run_in_time_order_at_their_time(self):
        clock = ManualClock()
        seen = []
        clock.call_at(30, lambda: seen.append(("b", clock.now_ms())))
        clock.call_at(10, lambda: seen.append(("a", clock.now_ms())))
        clock.call_at(30, lambda: seen.append(("c", clock.now_ms())))
        clock.advance(29)
        self.assertEqual(seen, [("a", 10)])
        clock.advance(100)
        self.assertEqual(seen, [("a", 10), ("b", 30), ("c", 30)])
        self.assertEqual(clock.now_ms(), 129)

    def test_every_keeps_a_fixed_rate_and_stops_when_cancelled(self):
        clock = ManualClock()
        ticks = []
        series = clock.every(25, lambda: ticks.append(clock.now_ms()))
        clock.advance(100)
        self.assertEqual(ticks, [25, 50, 75, 100])
        series.cancel()
        clock.advance(100)
        self.assertEqual(len(ticks), 4)

    def test_a_callback_may_schedule_one_due_in_the_same_advance(self):
        clock = ManualClock()
        seen = []
        clock.call_later(10, lambda: clock.call_later(5, lambda: seen.append(clock.now_ms())))
        clock.advance(20)
        self.assertEqual(seen, [15])

    def test_a_cancelled_timer_never_runs(self):
        clock = ManualClock()
        seen = []
        clock.call_later(5, lambda: seen.append(1)).cancel()
        clock.advance(10)
        self.assertEqual(seen, [])


class RealClockTest(unittest.TestCase):
    def test_runs_callbacks_on_its_thread(self):
        clock = RealClock()
        done = threading.Event()
        clock.start()
        try:
            clock.call_later(10, done.set)
            self.assertTrue(done.wait(2))
        finally:
            clock.stop()


if __name__ == "__main__":
    unittest.main()
