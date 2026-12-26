"""How the OCTO turns a fan's pulses into the speed it reports (docs/fidelity.md, R:e1 to R:e4)."""

READING_HELD_MS = 3000


class Readout:
    PERIOD_MS, FIRST_MS, WINDOW_MS = 1000, 1000, 750
    JUMP_RPM, SHARE = 100, 32

    def __init__(self, share: int = SHARE):
        self.share = share
        self.stop()

    def stop(self) -> None:
        self.value = 0.0
        self.shown = 0
        self.silent_ms = READING_HELD_MS + 1
        self.shown_ms = 0
        self.due_ms = self.FIRST_MS
        self.measured = 0.0

    def step(self, dt_ms: int, speed: float) -> int:
        if speed <= 0:
            self.silent_ms += dt_ms
            if self.silent_ms > READING_HELD_MS:
                self.stop()
            return self.shown
        if self.silent_ms:
            self.silent_ms = 0
            self.measured = 0.0
        self.measured += (speed - self.measured) * min(1, dt_ms / self.WINDOW_MS)
        self.due_ms -= dt_ms
        if self.due_ms <= 0:
            self.due_ms += self.PERIOD_MS
            gap = self.measured - self.value
            self.value += gap if not self.value or abs(gap) > self.JUMP_RPM else gap / self.share
            if abs(self.value - self.shown) >= 2:
                self.shown = round(self.value)
        self.shown_ms = self.shown_ms + dt_ms if self.shown else 0
        return self.shown
