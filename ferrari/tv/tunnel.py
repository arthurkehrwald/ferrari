"""Tunnel-Rechtecke am Rand der Fahranzeige (rein rechnerisch, ohne pygame).

Jedes Rechteck ist der sichtbare Bereich, um den Mittelpunkt auf den Faktor s verkleinert.
Es erscheint start_mm vom Rand (s_min) und wandert nach außen bis knapp über den Rand. Die
Bewegung ist gleichmäßig in der Tiefe z = 1/s, auf dem Schirm also erst langsam, dann schnell
wie bei einer Fahrt durch einen Tunnel. Innen dünn und dunkel, außen dick und hell. Lenken
verschiebt die inneren Rechtecke stärker als die äußeren, aber auch die äußeren deutlich, damit
der Effekt bei hoher Geschwindigkeit sichtbar bleibt (Wurzel statt linear).
"""
from __future__ import annotations

from dataclasses import dataclass

from ..config import TunnelConfig

OUT_MARGIN_MM = 1.0     # so weit muss die Linie über den Rand hinaus, bevor es innen neu beginnt
FADE_IN = 0.12          # Anteil des Wegs, auf dem ein neues Rechteck eingeblendet wird
STEER_SMOOTH_S = 0.25   # Zeitkonstante für den Lenkwert


@dataclass(frozen=True)
class TunnelRect:
    x: float            # mm im sichtbaren Bereich
    y: float
    w: float
    h: float
    line_mm: float
    grey: float         # 0..1
    t: float            # 0 innen .. 1 am Rand


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


class Tunnel:
    def __init__(self, cfg: TunnelConfig, w_mm: float, h_mm: float):
        self.cfg = cfg
        self.w, self.h = w_mm, h_mm
        # start_mm ist der seitliche Abstand; oben und unten ist er im Verhältnis kleiner
        self.s_min = max(0.05, 1 - 2 * cfg.start_mm / w_mm)
        # Ende: Das Rechteck samt Linie (innen am Rand gezeichnet) ist ganz aus dem Bild
        s_end = 1 + 2 * (max(cfg.line_mm) + OUT_MARGIN_MM) / min(w_mm, h_mm)
        self.z_far, self.z_near = 1 / self.s_min, 1 / s_end
        self.phase = 0.0
        self.steer = 0.0

    def update(self, dt: float, speed_kmh: float, steer: float):
        self.phase = (self.phase + self.cfg.rate * max(0.0, speed_kmh) / 100 * dt) % 1.0
        a = min(1.0, dt / STEER_SMOOTH_S) if dt > 0 else 0.0
        self.steer += (max(-1.0, min(1.0, steer)) - self.steer) * a

    def rects(self) -> list[TunnelRect]:
        """Von innen nach außen, so gezeichnet liegen die hellen oben."""
        out = []
        n = self.cfg.count
        for i in range(n):
            f = (self.phase + i / n) % 1.0
            z = _lerp(self.z_far, self.z_near, f)
            s = 1 / z
            t = max(0.0, min(1.0, (s - self.s_min) / (1 - self.s_min)))
            w, h = self.w * s, self.h * s
            dx = self.steer * self.cfg.steer_mm * (1 - t) ** 0.5
            g = _lerp(*self.cfg.grey, t) * min(1.0, f / FADE_IN)
            out.append(TunnelRect((self.w - w) / 2 + dx, (self.h - h) / 2, w, h,
                                  _lerp(*self.cfg.line_mm, t), g, t))
        out.sort(key=lambda r: r.t)
        return out
