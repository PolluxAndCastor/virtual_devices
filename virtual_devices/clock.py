import heapq
import itertools
import sys
import threading
import time
import traceback
from typing import Callable


class Timer:
    def __init__(self, when_ms: int, fn: Callable[[], None]):
        self.when_ms = when_ms
        self.fn = fn
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class Series(Timer):
    def __init__(self):
        super().__init__(0, lambda: None)
        self.current: Timer | None = None

    def cancel(self) -> None:
        self.cancelled = True
        if self.current is not None:
            self.current.cancel()


class Clock:
    def __init__(self):
        self._queue: list[tuple[int, int, Timer]] = []
        self._order = itertools.count()
        self._guard = threading.Condition(threading.Lock())

    def now_ms(self) -> int:
        raise NotImplementedError

    def call_at(self, when_ms: int, fn: Callable[[], None]) -> Timer:
        timer = Timer(int(when_ms), fn)
        with self._guard:
            heapq.heappush(self._queue, (timer.when_ms, next(self._order), timer))
            self._guard.notify()
        return timer

    def call_later(self, delay_ms: int, fn: Callable[[], None]) -> Timer:
        return self.call_at(self.now_ms() + max(0, int(delay_ms)), fn)

    def every(self, period_ms: int, fn: Callable[[], None], first_ms: int | None = None) -> Timer:
        if period_ms <= 0:
            raise ValueError("period_ms must be positive")
        series = Series()
        start = self.now_ms() + period_ms if first_ms is None else int(first_ms)

        def run(k: int) -> None:
            if series.cancelled:
                return
            series.current = self.call_at(start + (k + 1) * period_ms, lambda: run(k + 1))
            fn()

        series.current = self.call_at(start, lambda: run(0))
        return series

    def _pop_due(self, until_ms: int) -> Timer | None:
        with self._guard:
            while self._queue and self._queue[0][0] <= until_ms:
                timer = heapq.heappop(self._queue)[2]
                if not timer.cancelled:
                    return timer
            return None


class ManualClock(Clock):
    def __init__(self, start_ms: int = 0):
        super().__init__()
        self._now = int(start_ms)

    def now_ms(self) -> int:
        return self._now

    def advance(self, ms: int) -> None:
        if ms < 0:
            raise ValueError("time does not run back")
        self.run_until(self._now + int(ms))

    def run_until(self, when_ms: int) -> None:
        when_ms = int(when_ms)
        while (timer := self._pop_due(when_ms)) is not None:
            self._now = max(self._now, timer.when_ms)
            timer.fn()
        self._now = max(self._now, when_ms)


class RealClock(Clock):
    def __init__(self):
        super().__init__()
        self._origin = time.monotonic_ns()
        self._thread: threading.Thread | None = None
        self._stopping = False

    def now_ms(self) -> int:
        return (time.monotonic_ns() - self._origin) // 1_000_000

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stopping = False
        self._thread = threading.Thread(target=self._run, name="clock", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._guard:
            self._stopping = True
            self._guard.notify()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join()
        self._thread = None

    def _run(self) -> None:
        while True:
            with self._guard:
                if self._stopping:
                    return
            timer = self._pop_due(self.now_ms())
            if timer is not None:
                try:
                    timer.fn()
                except Exception:
                    traceback.print_exc(file=sys.stderr)
                continue
            with self._guard:
                if self._stopping:
                    return
                wait = 0.05
                if self._queue:
                    wait = min(wait, max(0.0, (self._queue[0][0] - self.now_ms()) / 1000))
                self._guard.wait(wait)
