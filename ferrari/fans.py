"""Ventilatorstufen aus der Geschwindigkeit (Meilenstein 2).

Rein rechnerisch wie sim.py: Fans kennt weder Relais noch Uhr. Der Aufrufer übergibt dt,
die Geschwindigkeit (None im Standby) und ob die Ventilatoren am Schalter freigegeben sind,
und gibt die Stufen an relay.set_fan() weiter.

- Alle Ventilatoren bekommen dieselbe Zielstufe, gewechselt wird nacheinander im Abstand
  stagger_s (Einschaltstrom, Klackern).
- Hochschalten ab einer Schwelle, Zurückschalten erst hysteresis_kmh darunter.
- Nach einem Wechsel bleibt ein Ventilator min_stage_s auf seiner Stufe, damit die Relais
  nicht klappern. Standby und Schalter schalten ohne diese Wartezeit ab.
"""
from __future__ import annotations

import logging
import math

from .config import FanConfig

log = logging.getLogger("ferrari.fans")

MAX_STAGE = 3
EPS = 1e-9   # gegen Rundungsfehler beim Aufsummieren von dt


class Fans:
    def __init__(self, cfg: FanConfig, count: int):
        self.cfg = cfg
        self.stages = [0] * count
        self.target = 0                       # gemeinsame Zielstufe nach Hysterese
        self._since = [math.inf] * count      # Zeit seit dem letzten Wechsel je Ventilator
        self._stagger = 0.0                   # Wartezeit bis zum Wechsel eines anderen
        self._last: int | None = None         # zuletzt gewechselter Ventilator

    def update(self, dt: float, speed_kmh: float | None, enabled: bool) -> list[int]:
        """Einmal pro Tick. Liefert die Stufe (0..3) jedes Ventilators."""
        self._since = [t + dt for t in self._since]
        self._stagger = max(0.0, self._stagger - dt)

        forced = speed_kmh is None or not enabled
        if forced:
            self.target = 0
        else:
            self.target = self._level(speed_kmh)

        for i, stage in enumerate(self.stages):
            if stage == self.target:
                continue
            # Der Versatz gilt nur zwischen verschiedenen Ventilatoren
            if self._stagger > EPS and i != self._last:
                break
            if not forced and self._since[i] < self.cfg.min_stage_s - EPS:
                continue
            log.info("Ventilator %d: Stufe %d -> %d", i + 1, stage, self.target)
            self.stages[i] = self.target
            # Abschalten durch Standby/Schalter startet keine Mindestdauer: Beim
            # Wiedereinschalten laufen die Ventilatoren sofort an.
            self._since[i] = math.inf if forced else 0.0
            self._stagger = self.cfg.stagger_s
            self._last = i
        return list(self.stages)

    def _level(self, v: float) -> int:
        th, h = self.cfg.thresholds_kmh, self.cfg.hysteresis_kmh
        level = self.target
        while level < MAX_STAGE and v >= th[level]:
            level += 1
        while level > 0 and v < th[level - 1] - h:
            level -= 1
        return level
