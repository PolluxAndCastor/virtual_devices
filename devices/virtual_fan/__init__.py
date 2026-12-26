"""The six fans on the owner's OCTO, measured on outputs 1 to 6 (docs/fidelity.md, R:e1 to R:e4)."""

from dataclasses import dataclass

from devices._curve import between

STARTS, STOPS = 1000, 500
POWERS = (600, 800, 1000, 1200, 1500, 2000, 2500, 3000, 3500, 4000, 5000, 6000, 7000, 8000, 9000, 10000)
RPM = (
    (154, 152, 157, 180, 238, 314, 398, 510, 595, 685, 849, 993, 1148, 1289, 1426, 1554),
    (132, 132, 139, 153, 201, 274, 353, 437, 513, 596, 740, 872, 1009, 1139, 1267, 1384),
    (134, 134, 138, 157, 206, 274, 357, 422, 520, 600, 747, 878, 1015, 1141, 1271, 1391),
    (126, 129, 125, 149, 196, 269, 347, 409, 507, 589, 730, 858, 990, 1119, 1241, 1353),
    (134, 133, 133, 156, 205, 276, 354, 442, 519, 600, 749, 882, 1016, 1145, 1271, 1386),
    (130, 130, 130, 152, 199, 273, 351, 426, 512, 593, 736, 868, 1001, 1131, 1255, 1365),
)
HALF_MA = (
    (18.4, 18.2, 17.7, 18.1, 18.7, 20.8, 23.4, 24.7, 27.0, 30.5, 38.4, 47.5, 60.1, 74.8, 92.0, 111.1),
    (0.0, 0.0, 0.0, 0.0, 0.0, 1.1, 3.0, 5.2, 7.1, 10.3, 18.0, 26.7, 38.7, 52.0, 68.3, 85.6),
    (0.0, 0.0, 0.0, 0.0, 0.0, 0.8, 2.5, 4.8, 6.3, 9.5, 17.3, 26.5, 38.4, 51.8, 68.4, 86.2),
    (0.0, 0.0, 0.0, 0.2, 0.7, 2.3, 4.9, 8.2, 8.5, 11.9, 20.0, 29.0, 40.3, 53.8, 70.3, 88.1),
    (0.0, 0.1, 0.0, 0.4, 1.0, 2.6, 5.0, 6.9, 8.6, 11.9, 19.5, 28.5, 39.5, 52.2, 68.6, 85.0),
    (0.0, 0.0, 0.0, 0.0, 0.0, 1.3, 3.5, 5.7, 7.4, 10.5, 18.1, 27.3, 38.3, 51.2, 67.4, 84.3),
)
STALLED_HALF_MA = (15, 0, 0, 0, 0, 0)


@dataclass(frozen=True)
class Motion:
    kick_ms: int
    kick_power: int
    up_s: float
    down_s: float
    rpm_per_s: float
    pull: float
    current_s: float


FIRST = Motion(600, 2400, 0.9, 0.9, 660, 0.035, 0.5)
OTHERS = Motion(400, 2000, 0.75, 1.5, 450, 0.025, 0.7)


@dataclass(frozen=True)
class Fan:
    """What was measured on one fan: settled speed and half milliamperes at each power, and how it gets there."""

    powers: tuple
    rpm: tuple
    half_ma: tuple
    stalled: float
    motion: Motion
    starts: int = STARTS
    stops: int = STOPS


FANS = tuple(Fan(POWERS, *measured, OTHERS if n else FIRST)
             for n, measured in enumerate(zip(RPM, HALF_MA, STALLED_HALF_MA)))


class VirtualFan:
    COUNT = len(FANS)

    def __init__(self, number: int = 1, fan: Fan | None = None):
        if not 1 <= number <= self.COUNT:
            raise ValueError(f"virtual_fan {number} is not 1..{self.COUNT}")
        self.fan = fan or FANS[number - 1]
        self.drive = None
        self.stop()

    def stop(self) -> None:
        self.turns = False
        self.kick_ms = 0
        self.speed = self.current_halves = 0.0

    def step(self, dt_ms: int, power: int) -> None:
        fan, motion = self.fan, self.fan.motion
        if power <= fan.stops:
            self.turns, self.speed = False, 0.0
        elif not self.turns and power >= fan.starts:
            self.turns, self.kick_ms = True, motion.kick_ms
        if not self.turns:
            self.current_halves = fan.stalled if power else 0.0
            return
        drive = max(power, motion.kick_power) if self.kick_ms > 0 else power
        self.kick_ms -= dt_ms
        if drive != self.drive:
            self.drive, self.settles = drive, between(fan.powers, fan.rpm, drive)
            self.needs = between(fan.powers, fan.half_ma, drive)
        gap = self.settles - self.speed
        if gap > 0:
            rate = min(gap / motion.up_s, motion.rpm_per_s * drive / 10000)
        else:
            rate = gap / motion.down_s
        self.speed += rate * dt_ms / 1000
        asked = max(0.0, self.needs + motion.pull * drive / 5000 * gap)
        self.current_halves += (asked - self.current_halves) * min(1, dt_ms / 1000 / motion.current_s)
