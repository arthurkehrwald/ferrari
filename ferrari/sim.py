"""Steuerlogik des virtuellen Autos um den Motor herum (Meilenstein 3).

Die Physik (Drehzahl, Geschwindigkeit, Abwürgen) rechnet engine-sim (engine.py) bzw. das
Ersatzmodell (simple_engine.py). Car ersetzt, was ein Fahrer mit Kupplungspedal täte, und
leitet die Anzeigen ab:
- Anlassen mit Anlasser und etwas Gas, bis der Motor läuft
- Kupplungsautomatik: schleift im 1. Gang beim Anfahren, sonst geschlossen
- Schalten wie ein Paddle-Getriebe: Kupplung kurz auf, beim Hochschalten ohne Gas, beim
  Runterschalten mit Zwischengas
- Warnungen und Abwürgen, Begrenzer-Anzeige, Haftungsverlust (für das Quietschen)

Car kennt keine Uhr: Der Aufrufer übergibt dt. Parameter: Abschnitt drive in config.yaml,
Plan: docs/meilenstein3.md.

    python -m ferrari.sim     Volllasttabelle mit engine-sim (offline) zum Abstimmen
"""
from __future__ import annotations

from dataclasses import dataclass

from .config import DriveConfig
from .engine import Engine

NEUTRAL = 0

OFF = "off"             # Zündung aus (Standby, abgestellt, abgewürgt)
CRANKING = "cranking"   # Anlasser dreht
RUNNING = "running"


@dataclass(frozen=True)
class CarState:
    speed_kmh: float = 0.0
    rpm: float = 0.0
    gear: int = NEUTRAL         # 0 = N, 1..6
    limiter: bool = False       # Drehzahlgrenze im 1. bis 5. Gang, mit Haltezeit ("HOCHSCHALTEN!")
    stall_warning: bool = False # Drehzahl gefährlich niedrig ("RUNTERSCHALTEN!")
    stalled: bool = False       # abgewürgt, Motor aus
    starting: bool = False      # Anlasser dreht
    clutch: float = 1.0         # 1 = geschlossen
    skid: float = 0.0           # Haftungsverlust 0..1 (Quietschen)
    distance_m: float = 0.0     # zurückgelegte Strecke (Nitro-Meter, M10)

    @property
    def gear_label(self) -> str:
        return "N" if self.gear == NEUTRAL else str(self.gear)


def _clamp(x: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, x))


class Car:
    def __init__(self, cfg: DriveConfig, engine: Engine):
        self.cfg = cfg
        self.engine = engine
        self.phase = OFF
        self.gear = NEUTRAL
        self.stalled = False
        self.start_failed = False   # vom letzten start(); Drive meldet es
        self.crank_s = 0.0
        self.shift_left = 0.0       # Kupplung offen wegen Schaltvorgang
        self.shift_dir = 0          # +1 hoch, -1 runter
        self.limiter_left = 0.0
        self.skid = 0.0
        self.drift = 0.0            # Haftungsverlust durch Lenken, hält bis zum Einschwenken
        self.drift_dir = 0          # Lenkrichtung des Drifts (−1/+1), 0 = kein Drift
        self.drift_peak = 0.0       # größter Lenkeinschlag im Drift
        self.accel = 0.0            # geglättete Beschleunigung, m/s²
        self.distance = 0.0
        self.last_steer: float | None = None
        self.v = engine.speed_ms
        self._state = CarState()
        self._apply_off()

    @property
    def gears(self) -> int:
        return len(self.cfg.gear_ratios)

    @property
    def rpm(self) -> float:
        return self.engine.rpm

    # --- Zündung ----------------------------------------------------------------------

    def start(self):
        """Zündung an, Anlasser dreht. Das Auto bleibt dabei in N."""
        self.engine.resume()
        self.phase = CRANKING
        self.gear = NEUTRAL
        self.stalled = False
        self.start_failed = False
        self.crank_s = 0.0
        self.shift_left = 0.0
        self.limiter_left = 0.0

    def stop(self):
        """Zündung aus: Der Motor läuft hörbar aus."""
        self.phase = OFF
        self.gear = NEUTRAL
        self.shift_left = 0.0
        self._apply_off()

    def _apply_off(self):
        e = self.engine
        e.ignition = False
        e.starter = False
        e.throttle = 0.0
        e.gear = -1
        e.clutch = 1.0
        # Bremst im Standby voll, damit das Auto beim nächsten Start steht
        e.brake = 1.0

    # --- Schalten ---------------------------------------------------------------------

    def _rpm_at(self, gear: int, v: float) -> float:
        return v * 3.6 / self.cfg.kmh_per_1000rpm(gear) * 1000

    def _can_engage(self, gear: int) -> bool:
        """Verweigert Gänge, in denen die Drehzahl über max_rpm läge."""
        return gear == NEUTRAL or self._rpm_at(gear, self.v) <= self.cfg.max_rpm

    def _shift(self, gear: int) -> bool:
        if self.phase != RUNNING or not 0 <= gear <= self.gears or not self._can_engage(gear):
            return False
        self.shift_dir = 1 if gear > self.gear else -1
        self.gear = gear
        self.shift_left = self.cfg.shift_time_s
        return True

    def shift_up(self) -> bool:
        return self._shift(self.gear + 1)

    def shift_down(self) -> bool:
        return self._shift(self.gear - 1)

    # --- Takt -------------------------------------------------------------------------

    def _in_launch_zone(self) -> bool:
        return self.gear == 1 and self.v * 3.6 < self.cfg.launch_kmh

    def _clutch(self) -> float:
        c = self.cfg
        if self.gear == NEUTRAL:
            return 1.0
        if self.shift_left > 0:
            return 0.0
        if self._in_launch_zone():
            # Schleifende Kupplung: greift mit steigender Drehzahl (wie t80_demo.py)
            return _clamp((self.rpm - c.idle_rpm * 1.1) / (c.idle_rpm * 0.8), 0.0, 1.0)
        return 1.0

    def step(self, dt: float, throttle: float, brake: float, steer: float = 0.0,
             nitro: bool = False) -> CarState:
        """Ein Tick: Steuerwerte setzen, Motor weiterlaufen lassen, Zustand ableiten.
        Außerhalb des Fahrtmodus mit throttle = brake = 0 aufrufen (Motor läuft aus, Auto
        bremst, danach wird die Simulation pausiert)."""
        c, e = self.cfg, self.engine
        if dt <= 0:
            return self._state
        prev_steer = steer if self.last_steer is None else self.last_steer
        steer_rate = abs(steer - prev_steer) / dt
        self.last_steer = steer
        self.shift_left = max(0.0, self.shift_left - dt)
        self.limiter_left = max(0.0, self.limiter_left - dt)

        if self.phase == OFF:
            self._apply_off()
        elif self.phase == CRANKING:
            e.ignition = True
            e.starter = True
            e.throttle = c.start.throttle
            e.gear = -1
            e.clutch = 1.0
            e.brake = brake
        else:
            e.ignition = True
            e.starter = False
            e.gear = self.gear - 1
            e.clutch = self._clutch()
            if self.shift_left > 0 and self.shift_dir > 0:
                throttle = 0.0                              # Zugkraftunterbrechung
            elif self.shift_left > 0 and self.shift_dir < 0:
                throttle = max(throttle, c.shift_blip)      # Zwischengas
            e.throttle = throttle
            e.brake = brake

        e.advance(dt)
        v_old, self.v = self.v, e.speed_ms
        self.distance += (v_old + self.v) / 2 * dt
        self.accel += ((self.v - v_old) / dt - self.accel) * min(1.0, dt / 0.1)
        rpm = e.rpm

        warn = False
        if self.phase == CRANKING:
            self.crank_s += dt
            if rpm >= c.start.running_rpm and self.crank_s >= c.start.min_crank_s:
                self.phase = RUNNING
                e.starter = False
            elif self.crank_s >= c.start.timeout_s:
                self.start_failed = True
                self.stop()
        elif self.phase == RUNNING:
            coupled = (self.gear != NEUTRAL and self.shift_left == 0
                       and not self._in_launch_zone())
            if coupled and rpm < c.stall_rpm:
                self.stalled = True
                self.stop()
            else:
                warn = coupled and rpm < c.warn_rpm
                # "HOCHSCHALTEN!" nur, wenn es einen höheren Gang gibt (nicht in N, nicht im 6.)
                if rpm >= c.max_rpm and NEUTRAL < self.gear < self.gears:
                    self.limiter_left = c.limiter_hold_s
        elif rpm < 1 and self.v < 0.01:
            e.pause()   # ausgelaufen und steht: Simulation anhalten (Standby)

        # Haftungsverlust: Verhältnis zur jeweiligen Schwelle, 50 % darüber = voll
        kmh = self.v * 3.6
        ratio = max(0.0, self.accel) / c.skid.accel if self.phase == RUNNING else 0.0
        steer_ratio = 0.0
        if kmh > c.skid.min_kmh:
            ratio = max(ratio, brake * c.max_brake / c.skid.brake)
            steer_ratio = steer_rate * kmh / 100 / c.skid.steer_rate
        level = lambda r: _clamp((r - 1) / 0.5, 0.0, 1.0)  # noqa: E731
        self._update_drift(steer, prev_steer, level(steer_ratio), kmh)
        target = max(level(ratio), level(steer_ratio), self.drift) if self.v > 0 else 0.0
        self.skid = max(target, self.skid - dt / 0.2)       # klingt kurz nach

        self._state = CarState(
            speed_kmh=kmh,
            rpm=rpm,
            gear=self.gear,
            limiter=self.limiter_left > 0,
            stall_warning=warn,
            stalled=self.stalled,
            starting=self.phase == CRANKING,
            clutch=e.clutch,
            skid=self.skid,
            distance_m=self.distance,
        )
        return self._state

    def _update_drift(self, steer: float, prev_steer: float, steer_level: float, kmh: float):
        """Abruptes Einlenken nach außen startet einen Drift. Er hält, solange das Lenkrad in
        dieselbe Richtung eingeschlagen bleibt, und endet beim Einschwenken (zurück unter
        drift_release des größten Einschlags) oder unter min_kmh."""
        c = self.cfg.skid
        side = (steer > 0) - (steer < 0)
        outward = side != 0 and abs(steer) > abs(prev_steer) and steer * prev_steer >= 0
        if steer_level > 0 and outward:
            if side != self.drift_dir:
                self.drift, self.drift_peak = 0.0, 0.0
            self.drift_dir = side
            self.drift = max(self.drift, steer_level)
        if self.drift_dir:
            self.drift_peak = max(self.drift_peak, abs(steer))
            if (side != self.drift_dir or abs(steer) < c.drift_release * self.drift_peak
                    or kmh <= c.min_kmh or self.phase != RUNNING):
                self.drift, self.drift_dir, self.drift_peak = 0.0, 0, 0.0

    @property
    def state(self) -> CarState:
        return self._state


# --- Abstimmung: python -m ferrari.sim ----------------------------------------------------

def _start(car: Car, dt: float) -> float:
    car.start()
    t = 0.0
    while car.phase == CRANKING:
        car.step(dt, 0.0, 0.0)
        t += dt
    return t


def full_throttle_run(cfg: DriveConfig, engine: Engine, seconds: float = 60.0,
                      dt: float = 0.02):
    """Volllast ab Stand, Schalten kurz vor max_rpm. Liefert (Zeitpunkte, Spitze, Schaltungen)."""
    car = Car(cfg, engine)
    _start(car, dt)
    car.shift_up()
    marks, shifts = {}, []
    t = 0.0
    while t < seconds:
        st = car.step(dt, 1.0, 0.0)
        t += dt
        for kmh in (50, 100, 150, 200, 250, 280, 300):
            if kmh not in marks and st.speed_kmh >= kmh:
                marks[kmh] = t
        if st.rpm >= 0.98 * cfg.max_rpm and car.gear < car.gears and car.shift_left == 0:
            car.shift_up()
            shifts.append((t, car.gear, st.speed_kmh))
    return marks, car.state.speed_kmh, shifts


def main():
    import logging

    from . import config
    from .engine import EngineSimEngine

    logging.basicConfig(level=logging.WARNING)
    cfg = config.load().drive
    eng = EngineSimEngine(cfg, realtime=False)
    print("Volllast ab Stand mit engine-sim (Schalten bei 98 % von max_rpm):")
    marks, top, shifts = full_throttle_run(cfg, eng)
    for kmh, t in marks.items():
        print(f"  0-{kmh:<3} km/h  {t:5.1f} s")
    print(f"  Spitze nach 60 s: {top:.0f} km/h")
    print("Schaltpunkte:", ", ".join(f"{g}. bei {v:.0f} km/h ({t:.1f} s)" for t, g, v in shifts))
    eng.close()


if __name__ == "__main__":
    main()
