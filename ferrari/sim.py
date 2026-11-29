"""Rudimentäres Fahrzeugmodell: Geschwindigkeit, Drehzahl, Gänge, Abwürgen, Haftung.

Rein rechnerisch, ohne Geräte und ohne Uhr: Der Aufrufer übergibt dt und die Pedale.
Realismus ist zweitrangig, es soll sich eindrucksvoll anfühlen. Modell und Werte:
docs/meilenstein1.md, Parameter: Abschnitt drive in config.yaml.

    python -m ferrari.sim     Tabelle mit Volllastzeiten zum Abstimmen der Werte
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import DriveConfig

NEUTRAL = 0


@dataclass(frozen=True)
class CarState:
    speed_kmh: float = 0.0
    rpm: float = 0.0            # geglättet, für Anzeige und Ton
    gear: int = NEUTRAL         # 0 = N, 1..6
    limiter: bool = False       # Drehzahlbegrenzer, mit Haltezeit ("HOCHSCHALTEN!")
    power_cut: bool = False     # Leistung gerade unterbrochen (Begrenzer, Ton stottert)
    stall_warning: bool = False # Drehzahl gefährlich niedrig ("RUNTERSCHALTEN!")
    stalled: bool = False       # abgewürgt, Motor aus
    skid: float = 0.0           # Haftungsverlust 0..1 (Quietschen)
    distance_m: float = 0.0     # zurückgelegte Strecke (Nitro-Meter, M10)

    @property
    def gear_label(self) -> str:
        return "N" if self.gear == NEUTRAL else str(self.gear)


def _interp(curve: list[tuple[float, float]], x: float) -> float:
    if x <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return curve[-1][1]


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


class Car:
    def __init__(self, cfg: DriveConfig):
        self.cfg = cfg
        self.reset()

    def reset(self):
        """Motor läuft im Leerlauf, Auto steht."""
        self.v = 0.0                    # m/s
        self.gear = NEUTRAL
        self.rpm = self.cfg.idle_rpm    # roh
        self.rpm_out = self.rpm         # geglättet
        self.stalled = False
        self.cut_left = 0.0             # verbleibende Leistungsunterbrechung
        self.limiter_left = 0.0         # verbleibende Anzeige "HOCHSCHALTEN!"
        self.skid = 0.0
        self.distance = 0.0
        self.last_steer: float | None = None

    @property
    def gears(self) -> int:
        return len(self.cfg.kmh_per_1000rpm)

    # --- Schalten ---------------------------------------------------------------------

    def _rpm_at(self, gear: int, v: float) -> float:
        return v * 3.6 / self.cfg.kmh_per_1000rpm[gear - 1] * 1000

    def _can_engage(self, gear: int) -> bool:
        """Verweigert Gänge, in denen die Drehzahl über max_rpm läge."""
        return gear == NEUTRAL or self._rpm_at(gear, self.v) <= self.cfg.max_rpm

    def shift_up(self) -> bool:
        if self.stalled or self.gear >= self.gears or not self._can_engage(self.gear + 1):
            return False
        self.gear += 1
        return True

    def shift_down(self) -> bool:
        if self.stalled or self.gear == NEUTRAL or not self._can_engage(self.gear - 1):
            return False
        self.gear -= 1
        return True

    # --- Simulation -------------------------------------------------------------------

    def _clutch_slips(self) -> bool:
        return self.gear == 1 and self.v * 3.6 < self.cfg.clutch_kmh

    def _engine_rpm(self, throttle: float) -> float:
        """Drehzahl im Gang aus der Geschwindigkeit, mit schleifender Kupplung im 1. Gang."""
        c = self.cfg
        rpm = self._rpm_at(self.gear, self.v)
        if self._clutch_slips():
            rpm = max(rpm, c.idle_rpm + throttle * (c.launch_rpm - c.idle_rpm))
        return rpm

    def step(self, dt: float, throttle: float, brake: float, steer: float = 0.0,
             nitro: bool = False) -> CarState:
        c = self.cfg
        if dt <= 0:
            return self.state
        steer_rate = 0.0 if self.last_steer is None else abs(steer - self.last_steer) / dt
        self.last_steer = steer

        self.cut_left = max(0.0, self.cut_left - dt)
        self.limiter_left = max(0.0, self.limiter_left - dt)
        power = 0.0 if self.stalled or self.cut_left > 0 else throttle

        a_drive = a_engine_brake = 0.0
        if self.stalled:
            self.rpm = 0.0
        elif self.gear == NEUTRAL:
            target = c.idle_rpm + power * (c.max_rpm - c.idle_rpm)
            rate = c.rev_up_rpm_s if target > self.rpm else c.rev_down_rpm_s
            step = rate * dt
            self.rpm = _clamp(target, self.rpm - step, self.rpm + step)
        else:
            torque = _interp(c.torque_curve, self.rpm)
            a_drive = power * torque * c.accel_scale / c.kmh_per_1000rpm[self.gear - 1]
            if nitro:
                a_drive *= c.nitro_power
            if throttle == 0 and not self._clutch_slips():
                a_engine_brake = c.engine_brake * self.rpm / c.max_rpm

        a_resist = c.rolling_resistance + c.air_drag * self.v ** 2 if self.v > 0 else 0.0
        a_brake = brake * c.max_brake
        v_old = self.v
        self.v = max(0.0, self.v + (a_drive - a_resist - a_engine_brake - a_brake) * dt)
        if self.gear != NEUTRAL and not self.stalled:
            # Im Gang kann der Begrenzer nicht überfahren werden
            self.v = min(self.v, c.max_rpm * c.kmh_per_1000rpm[self.gear - 1] / 1000 / 3.6)
        self.distance += (v_old + self.v) / 2 * dt

        if self.gear != NEUTRAL and not self.stalled:
            self.rpm = self._engine_rpm(throttle)
            if not self._clutch_slips() and self.rpm < c.stall_rpm:
                self.stalled = True
                self.rpm = 0.0

        if not self.stalled and self.rpm >= c.max_rpm - 1 and self.cut_left == 0:
            self.cut_left = c.limiter_cut_s
            self.limiter_left = c.limiter_hold_s

        # Haftungsverlust: Verhältnis zur jeweiligen Schwelle, 50 % darüber = voll
        kmh = self.v * 3.6
        ratio = a_drive / c.skid.accel
        if kmh > c.skid.min_kmh:
            ratio = max(ratio, a_brake / c.skid.brake,
                        steer_rate * kmh / 100 / c.skid.steer_rate)
        target_skid = _clamp((ratio - 1) / 0.5, 0.0, 1.0) if self.v > 0 else 0.0
        self.skid = max(target_skid, self.skid - dt / 0.2)  # klingt kurz nach

        if c.rpm_smoothing_s > 0 and not self.stalled:
            self.rpm_out += (self.rpm - self.rpm_out) * min(1.0, dt / c.rpm_smoothing_s)
        else:
            self.rpm_out = self.rpm
        return self.state

    @property
    def state(self) -> CarState:
        c = self.cfg
        warn = (not self.stalled and self.gear != NEUTRAL and not self._clutch_slips()
                and self.rpm < c.warn_rpm)
        return CarState(
            speed_kmh=self.v * 3.6,
            rpm=self.rpm_out,
            gear=self.gear,
            limiter=self.limiter_left > 0,
            power_cut=self.cut_left > 0,
            stall_warning=warn,
            stalled=self.stalled,
            skid=self.skid,
            distance_m=self.distance,
        )


# --- Abstimmung: python -m ferrari.sim ----------------------------------------------------

def full_throttle_run(cfg: DriveConfig, seconds: float = 90.0, dt: float = 0.02):
    """Volllast ab Stand, Schalten kurz vor dem Begrenzer. Liefert (Zeitpunkte, Spitze)."""
    car = Car(cfg)
    car.shift_up()
    marks = {}
    shifts = []
    t = 0.0
    while t < seconds:
        st = car.step(dt, 1.0, 0.0)
        t += dt
        for kmh in (50, 100, 150, 200, 250, 280, 300):
            if kmh not in marks and st.speed_kmh >= kmh:
                marks[kmh] = t
        if car.rpm >= 0.97 * cfg.max_rpm and car.gear < car.gears:
            car.shift_up()
            shifts.append((t, car.gear, st.speed_kmh))
    return marks, car.state.speed_kmh, shifts


def coast_time(cfg: DriveConfig, frm: float, to: float, gear: int = 0, dt: float = 0.02):
    car = Car(cfg)
    car.v = frm / 3.6
    car.gear = gear
    t = 0.0
    while car.v * 3.6 > to and t < 600:
        car.step(dt, 0.0, 0.0)
        t += dt
    return t


def main():
    from . import config
    cfg = config.load().drive
    marks, top, shifts = full_throttle_run(cfg)
    print("Volllast ab Stand (Schalten bei 97 % von max_rpm):")
    for kmh, t in marks.items():
        print(f"  0-{kmh:<3} km/h  {t:5.1f} s")
    print(f"  Spitze nach 90 s: {top:.0f} km/h")
    print("Schaltpunkte:", ", ".join(f"{g}. bei {v:.0f} km/h ({t:.1f} s)" for t, g, v in shifts))
    print(f"Ausrollen 100->50 km/h in N: {coast_time(cfg, 100, 50):.1f} s, "
          f"im 4. Gang: {coast_time(cfg, 100, 50, 4):.1f} s")
    print(f"Vollbremsung 100->0: {100 / 3.6 / cfg.max_brake:.1f} s")


if __name__ == "__main__":
    main()
