"""Lauflicht für die LED-Matrix, wie die Front von KITT aus der Serie Knight Rider.

Ein heller Kopf läuft hin und her, ein Schweif zieht hinterher und verblasst. Der MAX7219 hat
keine Graustufen pro Pixel. Deshalb verblasst der Schweif räumlich: Er wird nach hinten
niedriger (8, 6, 4, 2 Zeilen, mittig) und zuletzt lückenhaft.

Jede Spalte hat eine Helligkeit 0..1. Der Kopf setzt sie auf 1, danach sinkt sie linear und
ist nach tail_px / speed_px_s Sekunden bei 0. Dadurch klingt der Schweif auch an den Enden
richtig ab, wenn der Kopf kurz stehen bleibt und umkehrt.
"""
from __future__ import annotations

from .config import ScannerConfig


def _band(rows: int) -> int:
    """Bitmaske für rows Zeilen in der Mitte einer 8er-Spalte (Bit 0 = oben)."""
    top = (8 - rows) // 2
    return ((1 << rows) - 1) << top


# Helligkeit -> Zeilen: Kopf voll, dann 6, 4, 2
LEVELS = ((0.999, 8), (0.66, 6), (0.33, 4), (0.0, 2))
SPARSE_BELOW = 0.15     # darunter nur jede zweite Spalte


class Scanner:
    def __init__(self, width: int, cfg: ScannerConfig):
        self.width = width
        self.head = max(1, min(cfg.width_px, width))
        self.speed = cfg.speed_px_s
        self.decay = cfg.speed_px_s / cfg.tail_px if cfg.tail_px else float("inf")
        self.end_pause = cfg.end_pause_s
        self.x = 0.0                    # linke Kante des Kopfes
        self.dir = 1
        self._pause = 0.0
        self._last: float | None = None
        self.level = [0.0] * width

    def _move(self, dt: float):
        travel = self.width - self.head
        while dt > 0:
            if self._pause > 0:
                used = min(dt, self._pause)
                self._pause -= used
                dt -= used
                continue
            if travel <= 0:
                return
            target = travel if self.dir > 0 else 0
            dist = abs(target - self.x)
            step = self.speed * dt
            if step < dist:
                self.x += step * self.dir
                return
            self.x = float(target)
            dt -= dist / self.speed
            self.dir = -self.dir
            self._pause = self.end_pause

    def frame(self, now: float) -> bytes:
        dt = 0.0 if self._last is None else max(0.0, min(0.5, now - self._last))
        self._last = now
        # In kleinen Schritten, damit der Kopf bei großem dt keine Lücken im Schweif lässt
        steps = max(1, int(self.speed * dt) + 1)
        for _ in range(steps):
            self._move(dt / steps)
            fade = self.decay * dt / steps
            self.level = [max(0.0, v - fade) for v in self.level]
            x0 = int(round(self.x))
            for c in range(x0, min(self.width, x0 + self.head)):
                self.level[c] = 1.0
        out = bytearray(self.width)
        for c, v in enumerate(self.level):
            if v <= 0 or v < SPARSE_BELOW and c % 2:
                continue
            for threshold, rows in LEVELS:
                if v >= threshold:
                    out[c] = _band(rows)
                    break
        return bytes(out)
