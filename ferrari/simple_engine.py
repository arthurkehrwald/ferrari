"""Einfaches Motor- und Fahrzeugmodell mit derselben Schnittstelle wie engine-sim.

Zwei Zwecke:
- Tests der Steuerlogik in sim.Car, schnell und ohne libenginesim.so.
- Rückfallebene, wenn engine-sim nicht lädt: Das Auto fährt dann lautlos.

Es soll sich qualitativ wie engine-sim verhalten (Anlasser, Leerlauf, Kupplung, Abwürgen bei
geschlossener Kupplung und niedriger Drehzahl), nicht genau gleich.
"""
from __future__ import annotations

import math

from .config import DriveConfig

IDLE_RPM = 990          # Leerlauf des F136 in engine-sim
CRANK_RPM = 250         # Anlasser
CATCH_S = 0.3           # so lange muss der Anlasser drehen, bis der Motor anspringt
REV_LIMIT = 9100
REV_UP = 9000           # U/min pro s, frei hochdrehen
REV_DOWN = 4000
TORQUE_NM = 560
AIR_DENSITY = 1.2


class SimpleEngine:
    has_sound = False

    def __init__(self, cfg: DriveConfig):
        self.cfg = cfg
        self.throttle = 0.0
        self.clutch = 1.0
        self.brake = 0.0
        self.gear = -1
        self.ignition = False
        self.starter = False
        self.rpm = 0.0
        self.speed_ms = 0.0
        self.running = False      # verbrennt
        self.paused = False
        self._crank = 0.0

    @property
    def gear_count(self) -> int:
        return len(self.cfg.gear_ratios)

    def _wheel_rpm(self) -> float:
        """Motordrehzahl, die die Räder im eingelegten Gang erzwingen."""
        v = self.cfg.vehicle
        wheel = self.speed_ms / (2 * math.pi * v.tire_radius_m) * 60
        return wheel * self.cfg.gear_ratios[self.gear] * v.diff_ratio

    def advance(self, dt: float) -> None:
        if self.paused or dt <= 0:
            return
        c, v = self.cfg, self.cfg.vehicle
        if not self.ignition:
            self.running = False
        if self.ignition and self.starter and not self.running:
            self._crank += dt
            if self._crank >= CATCH_S:
                self.running = True
        else:
            self._crank = 0.0

        # Freie Drehzahl (Kupplung offen)
        if self.running:
            target = IDLE_RPM + self.throttle * (REV_LIMIT - IDLE_RPM)
        elif self.starter and self.ignition:
            target = CRANK_RPM
        else:
            target = 0.0
        rate = REV_UP if target > self.rpm else REV_DOWN
        free = max(min(target, self.rpm + rate * dt), self.rpm - rate * dt)

        a = 0.0
        coupled = self.gear >= 0 and self.clutch > 0
        if coupled:
            ratio = c.gear_ratios[self.gear] * v.diff_ratio
            wheel = self._wheel_rpm()
            if self.running and free > wheel:
                torque = TORQUE_NM * self.throttle * self.clutch
                a += torque * ratio / v.tire_radius_m / v.mass_kg
            # Kupplung zieht die Drehzahl zur Raddrehzahl, geschlossen ganz
            self.rpm = wheel * self.clutch + free * (1 - self.clutch)
            if self.running and self.rpm > REV_LIMIT:
                a = min(a, 0.0)
        else:
            self.rpm = free

        if self.speed_ms > 0:
            a -= v.rolling_resistance_n / v.mass_kg
            a -= 0.5 * AIR_DENSITY * v.drag_coefficient * v.frontal_area_m2 \
                * self.speed_ms ** 2 / v.mass_kg
            a -= self.brake * c.max_brake
            if coupled and self.clutch >= 0.99 and self.throttle == 0:
                a -= 1.5 * self.rpm / REV_LIMIT     # Motorbremse
        self.speed_ms = max(0.0, self.speed_ms + a * dt)
        if coupled and self.clutch >= 0.99:
            self.rpm = self._wheel_rpm()
        self.rpm = max(0.0, min(self.rpm, REV_LIMIT + 50))

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def close(self) -> None:
        pass
