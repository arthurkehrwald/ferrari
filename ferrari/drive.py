"""Modi Standby und Fahrt: Zündschloss, Schaltwippen, Leerlauf-Timeout, Abwürgen.

Drive verarbeitet Ereignisse der Geräte (handle) und den Lenkradzustand (tick) und meldet
seinerseits Ereignisse. Ton (sounds.py) und der Fernseher (tv/) hängen sich daran.
Seit Meilenstein 3 läuft der Motor in engine-sim: Anlassen und Auslaufen sind hörbar, der
Motor läuft im Standby aus und wird dann angehalten.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from . import devices as dev
from .config import Config
from .devices.wheel import WheelState, is_pressed
from .persist import Store
from .engine import Engine
from .sim import RUNNING, Car, CarState

log = logging.getLogger("ferrari.drive")

STANDBY = "standby"
DRIVING = "driving"

# Hinweis "Motor mit dem Schlüssel starten" (Pedal oder Lenkrad im Standby) höchstens so oft
PEDAL_HINT_S = 3.0


@dataclass(frozen=True)
class EngineStarted:
    pass


@dataclass(frozen=True)
class EngineStopped:
    reason: str  # "ignition", "idle", "stall", "start_failed"


@dataclass(frozen=True)
class Stalled:
    count: int

    @property
    def milestone(self) -> bool:
        """Runde Zahl: Konfetti und Partytröte."""
        return self.count % 10 == 0


@dataclass(frozen=True)
class Shifted:
    gear: int


@dataclass(frozen=True)
class ShiftRefused:
    gear: int  # der Gang, der verweigert wurde


@dataclass(frozen=True)
class ControlsInStandby:
    """Pedal getreten oder Lenkrad gedreht, obwohl der Motor aus ist (Hinweis auf dem
    Fernseher: Zündschlüssel drehen)."""


class Drive:
    def __init__(self, cfg: Config, store: Store, engine: Engine | None = None):
        if engine is None:
            from .simple_engine import SimpleEngine
            engine = SimpleEngine(cfg.drive)
        self.wheel_cfg = cfg.wheel
        self.car = Car(cfg.drive, engine)
        self.idle_timeout_s = cfg.drive.idle_timeout_s
        self.store = store
        self.mode = STANDBY
        self.idle_s = 0.0               # Zeit ohne Pedal im Fahrtmodus
        self._out: list = []
        self._dpad_held: set[str] = set()
        self._pedals_were_pressed = False
        self._steer_rest: float | None = None   # Lenkeinschlag beim letzten Hinweis
        self.hint_steer = cfg.drive.hint_steer
        self._hint_cooldown = 0.0

    # --- Eingaben -----------------------------------------------------------------------

    def handle(self, e) -> None:
        if isinstance(e, dev.SwitchChanged) and e.name == "ignition":
            self._ignition()
        elif isinstance(e, dev.WheelButton) and e.pressed:
            self._control(e.index)

    def _control(self, control):
        w = self.wheel_cfg
        if control == w.ignition_button:
            self._ignition()
        elif self.mode == DRIVING and control in (w.shift_up, w.shift_down):
            up = control == w.shift_up
            target = self.car.gear + (1 if up else -1)
            if (self.car.shift_up() if up else self.car.shift_down()):
                self._emit(Shifted(self.car.gear))
            elif self.car.phase == RUNNING and 0 <= target <= self.car.gears:
                self._emit(ShiftRefused(target))

    def _ignition(self):
        if self.mode == STANDBY:
            self._start()
        else:
            self._stop("ignition")

    # --- Moduswechsel -------------------------------------------------------------------

    def _start(self):
        self.car.start()
        self.mode = DRIVING
        self.idle_s = 0.0
        self._emit(EngineStarted())

    def _stop(self, reason: str):
        self.car.stop()
        self.mode = STANDBY
        self._steer_rest = None     # Lenkrad gilt in seiner jetzigen Stellung als Ruhe
        self._emit(EngineStopped(reason))

    def _emit(self, e):
        log.info("%s", e)
        self._out.append(e)

    # --- Takt ---------------------------------------------------------------------------

    def tick(self, dt: float, ws: WheelState) -> list:
        """Einmal pro Durchlauf der Hauptschleife. Liefert die Ereignisse seit dem letzten
        Aufruf, auch die aus handle()."""
        # D-Pad-Richtungen erzeugen keine WheelButton-Ereignisse: Flanken hier erkennen
        for c in (self.wheel_cfg.ignition_button, self.wheel_cfg.shift_up,
                  self.wheel_cfg.shift_down):
            if isinstance(c, str):
                if is_pressed(ws, c):
                    if c not in self._dpad_held:
                        self._dpad_held.add(c)
                        self._control(c)
                else:
                    self._dpad_held.discard(c)

        pedals = ws.throttle > 0 or ws.brake > 0
        self._hint_cooldown = max(0.0, self._hint_cooldown - dt)
        if self.mode == STANDBY:
            self.car.step(dt, 0.0, 0.0, ws.steer)   # Motor läuft aus, Auto bremst
            if self._steer_rest is None:
                self._steer_rest = ws.steer
            steered = abs(ws.steer - self._steer_rest) > self.hint_steer
            if steered:
                self._steer_rest = ws.steer
            if (pedals and not self._pedals_were_pressed or steered) \
                    and self._hint_cooldown == 0:
                self._hint_cooldown = PEDAL_HINT_S
                self._emit(ControlsInStandby())
        else:
            st = self.car.step(dt, ws.throttle, ws.brake, ws.steer)
            if self.car.start_failed:
                self._stop("start_failed")
            elif st.stalled:
                count = self.store.get("stall_count") + 1
                self.store.set("stall_count", count)
                self._emit(Stalled(count))
                self._stop("stall")
            else:
                self.idle_s = 0.0 if pedals else self.idle_s + dt
                if self.idle_s >= self.idle_timeout_s:
                    self._stop("idle")
        self._pedals_were_pressed = pedals

        out, self._out = self._out, []
        return out

    @property
    def car_state(self) -> CarState | None:
        """Zustand des Autos im Fahrtmodus, sonst None."""
        return self.car.state if self.mode == DRIVING else None

    @property
    def stall_count(self) -> int:
        return self.store.get("stall_count")
