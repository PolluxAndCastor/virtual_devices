"""The EK-Loop D5 G3 PWM pump on the owner's OCTO, measured on output 7 (docs/fidelity.md, R:e1 to R:e4).

The pump has its own supply. Without a PWM signal, at 0 % on the OCTO, it runs at full speed.
"""

from dataclasses import dataclass

from devices._curve import between

CURVE = ((1, 798), (2000, 800), (3000, 800), (3200, 881), (3400, 968), (3500, 1014), (3700, 1109), (4000, 1254),
         (4500, 1499), (5000, 1756), (5500, 2027), (6000, 2320), (6500, 2606), (7000, 2914), (7500, 3244),
         (8000, 3597), (8500, 3962), (9000, 4355), (9500, 4771), (10000, 4813))
POWERS, RPM = zip(*CURVE)
FULL = RPM[-1]


@dataclass(frozen=True)
class Pump:
    """What was measured on one pump: settled speed at each power, at 0 % too, and how it gets there.
    One that runs from the controller has half milliamperes for each power."""

    powers: tuple
    rpm: tuple
    unpowered: int
    settles_s: float
    rpm_per_s: float
    half_ma: tuple = ()


D5 = Pump(POWERS, RPM, FULL, 0.4, 1100)


class VirtualD5:
    def __init__(self, pump: Pump = D5):
        self.pump = pump
        self.stop()

    def stop(self) -> None:
        self.power = None
        self.speed = self.current_halves = 0.0

    def step(self, dt_ms: int, power: int) -> None:
        pump = self.pump
        if power != self.power:
            self.power, self.settles = power, between(pump.powers, pump.rpm, power) if power else pump.unpowered
            self.current_halves = between(pump.powers, pump.half_ma, power) if power and pump.half_ma else 0.0
        rate = max(-pump.rpm_per_s, min(pump.rpm_per_s, (self.settles - self.speed) / pump.settles_s))
        self.speed += rate * dt_ms / 1000
