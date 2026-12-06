"""Fahranzeige: Geschwindigkeit, Drehzahlbalken, Gänge, Ventilatoren, Tunnel, Warnungen und
die Hochgeschwindigkeits-Anzeige (Totenkopf, MEMENTO MORI).

Layout: layout.py (aus der Referenzgrafik). Reihenfolge der Ebenen von hinten nach vorn:
- normal: Tunnel, dann Anzeigen oder (bei Warnung, blinkend) Pfeil und Text
- Hochgeschwindigkeit: MEMENTO MORI, Geschwindigkeit klein, Totenkopf
Überblendung: Zwischen high_speed.normal_out_kmh blendet die normale Anzeige aus, zwischen
high_speed.fade_in_kmh die Hochgeschwindigkeits-Anzeige ein.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pygame

from ..blink import blink
from ..config import TvConfig
from . import layout as L
from .assets import Assets, grey
from .display import Screen
from .tunnel import Tunnel

GEAR_LABELS = "N123456789"
BLACK = (0, 0, 0)


@dataclass(frozen=True)
class DriveView:
    """Was die Fahranzeige braucht (aus CarState, Lenkrad und Ventilatoren)."""
    speed_kmh: float = 0.0
    rpm: float = 0.0
    gear: int = 0               # 0 = N
    limiter: bool = False       # "HOCHSCHALTEN!"
    stall_warning: bool = False # "RUNTERSCHALTEN!"
    fan_stage: int = 0          # 0..3
    steer: float = 0.0          # -1..1


def ramp(v: float, lo: float, hi: float) -> float:
    """0 unter lo, 1 über hi, linear dazwischen."""
    return max(0.0, min(1.0, (v - lo) / (hi - lo)))


class Dashboard:
    def __init__(self, cfg: TvConfig, screen: Screen, assets: Assets, max_rpm: float,
                 gears: int = 6):
        self.cfg = cfg.dashboard
        self.blink_hz = cfg.blink_hz
        self.screen = screen
        self.assets = assets
        self.max_rpm = max_rpm
        self.gears = gears
        self.tunnel = Tunnel(self.cfg.tunnel, screen.mm_w, screen.mm_h)
        self.scroll_mm = 0.0
        self._layer = pygame.Surface(screen.size)
        self._shade = pygame.Surface(screen.size)       # schwarz, zum Abdunkeln
        self._memento: tuple[pygame.Surface, int] | None = None
        self._arrow_up: pygame.Surface | None = None

    def prepare(self):
        """Alles, was beim ersten Zeichnen Zeit kostet (Rastern, MEMENTO MORI rendern),
        schon beim Start erledigen. Sonst ruckelt es, wenn man zum ersten Mal 250 km/h fährt."""
        surf = pygame.Surface(self.screen.size)
        for rpm in (0, self.max_rpm):
            self._draw_rpm(surf, rpm)
        for stage in range(4):
            self._draw_fans(surf, stage)
        for up in (False, True):
            self._draw_warning(surf, up)
        for gear in range(self.gears + 1):
            self._draw_gears(surf, gear)
        self.memento_surface()
        self._draw_high_speed(surf, DriveView(speed_kmh=300))

    def update(self, dt: float, view: DriveView):
        self.tunnel.update(dt, view.speed_kmh, view.steer)
        if ramp(view.speed_kmh, *self.cfg.memento_kmh) > 0:
            self.scroll_mm += self.cfg.memento_speed_mm_s * dt
        else:
            self.scroll_mm = 0.0        # beim nächsten Erscheinen wieder vom Anfang

    def draw(self, surf: pygame.Surface, view: DriveView, now: float):
        normal = 1 - ramp(view.speed_kmh, *self.cfg.normal_out_kmh)
        high = ramp(view.speed_kmh, *self.cfg.high_speed_kmh)
        surf.fill(BLACK)
        if normal > 0:
            self._draw_normal(surf, view, now)
            if normal < 1:
                self._shade.set_alpha(round((1 - normal) * 255))
                surf.blit(self._shade, (0, 0))
        if high >= 1:
            surf.fill(BLACK)
            self._draw_high_speed(surf, view)
        elif high > 0:
            self._layer.fill(BLACK)
            self._draw_high_speed(self._layer, view)
            self._layer.set_alpha(round(high * 255))
            surf.blit(self._layer, (0, 0))

    # --- normale Anzeige --------------------------------------------------------------------

    def _draw_normal(self, surf, view: DriveView, now: float):
        self._draw_tunnel(surf)
        if view.limiter or view.stall_warning:
            if blink(now, self.blink_hz):
                self._draw_warning(surf, up=view.limiter)
            return
        self._draw_speed(surf, view.speed_kmh, L.SPEED[1], L.SPEED[3])
        self._draw_rpm(surf, view.rpm)
        self._draw_gears(surf, view.gear)
        self._draw_fans(surf, view.fan_stage)

    def _draw_tunnel(self, surf):
        sc = self.screen
        for r in self.tunnel.rects():
            if r.grey <= 0.01:
                continue
            rect = sc.rect(r.x, r.y, r.w, r.h)
            tx, ty = max(2, round(r.line_mm * sc.sx)), max(2, round(r.line_mm * sc.sy))
            c = grey(r.grey)
            if abs(r.angle_deg) > 0.05:
                # Geneigt: jede Seite als Trapez zwischen Außen- und Innenkante
                outer = [(sc.x(x), sc.y(y)) for x, y in r.corners()]
                inner = [(sc.x(x), sc.y(y))
                         for x, y in r.corners(max(r.line_mm, 2 / min(sc.sx, sc.sy)))]
                for i in range(4):
                    j = (i + 1) % 4
                    pygame.draw.polygon(surf, c, (outer[i], outer[j], inner[j], inner[i]))
                continue
            surf.fill(c, (rect.x, rect.y, rect.w, ty))
            surf.fill(c, (rect.x, rect.bottom - ty, rect.w, ty))
            surf.fill(c, (rect.x, rect.y, tx, rect.h))
            surf.fill(c, (rect.right - tx, rect.y, tx, rect.h))

    def _draw_speed(self, surf, speed_kmh: float, top: float, cap: float):
        sc = self.screen
        v = max(0, min(999, round(speed_kmh)))
        img = self.assets.text("mono", f"{v:03d}", sc.ref_mm(cap), cap_char="0")
        img.blit_cap(surf, sc.x(sc.ref_x(L.SPEED_CENTER_X)), sc.y(sc.ref_y(top)), center=True)

    def segments_on(self, rpm: float) -> int:
        n = self.cfg.rpm_segments
        return max(0, min(n, math.ceil(rpm / self.max_rpm * n - 1e-9)))

    def _draw_rpm(self, surf, rpm: float):
        sc = self.screen
        n = self.cfg.rpm_segments
        x0, y, w, _ = L.RPM
        sw, sh = L.RPM_SEGMENT
        step = (w - sw) / (n - 1) if n > 1 else 0
        on = self.segments_on(rpm)
        for i in range(n):
            r = sc.ref_rect(x0 + i * step, y, sw, sh)
            img = self.assets.image_rect(self.cfg.rpm_on if i < on else self.cfg.rpm_off, r)
            surf.blit(img, r)

    def _draw_gears(self, surf, gear: int):
        sc = self.screen
        x = sc.x(sc.ref_x(L.GEARS_X))
        base = sc.y(sc.ref_y(L.GEARS_BASELINE))
        for i, ch in enumerate(GEAR_LABELS[: self.gears + 1]):
            active = i == gear
            img = self.assets.text("mono", ch, sc.ref_mm(L.GEAR_CAP_ACTIVE if active
                                                         else L.GEAR_CAP),
                                   1.0 if active else self.cfg.gear_dim, cap_char="0")
            surf.blit(img.surface, (round(x), round(base - img.baseline)))
            x += img.surface.get_width()

    def _draw_fans(self, surf, stage: int):
        r = self.screen.ref_rect(*L.FANS)
        path = self.cfg.fan_images[max(0, min(3, stage))]
        surf.blit(self.assets.image_rect(path, r), r)

    def _draw_warning(self, surf, up: bool):
        sc = self.screen
        r = sc.ref_rect(*L.ARROW)
        arrow = self.assets.image_rect(self.cfg.arrow, r)
        if up:
            if self._arrow_up is None or self._arrow_up.get_size() != arrow.get_size():
                self._arrow_up = pygame.transform.rotate(arrow, 180)
            arrow = self._arrow_up
        surf.blit(arrow, r)
        text = "HOCHSCHALTEN!" if up else "RUNTERSCHALTEN!"
        img = self.assets.fit_text("mono", text, sc.ref_mm(L.WARN_TEXT_CAP),
                                   sc.ref_mm(L.WARN_TEXT_W) * 1.02)
        img.blit_cap(surf, sc.x(sc.ref_x(L.SPEED_CENTER_X)), sc.y(sc.ref_y(L.WARN_TEXT_TOP)),
                     center=True)

    # --- Hochgeschwindigkeit ----------------------------------------------------------------

    def _draw_high_speed(self, surf, view: DriveView):
        m = ramp(view.speed_kmh, *self.cfg.memento_kmh)
        if m > 0:
            self._draw_memento(surf, m)
        self._draw_speed(surf, view.speed_kmh, L.HS_SPEED_TOP, L.HS_SPEED_CAP)
        r = self.screen.ref_rect(*L.HS_IMAGE)
        surf.blit(self.assets.image_rect(self.cfg.high_speed_image, r), r)

    def memento_surface(self) -> tuple[pygame.Surface, int]:
        """Der Lauftext einmal gerendert, mit senkrechtem Verlauf der Deckkraft (oben ..
        unten, bezogen auf den sichtbaren Bereich). Liefert Fläche und y-Position."""
        if self._memento is None:
            import numpy as np
            sc = self.screen
            img = self.assets.text("serif", self.cfg.memento_text, sc.ref_mm(L.MEMENTO_CAP))
            s = img.surface.copy()
            y0 = round(sc.y(sc.ref_y(L.MEMENTO_TOP)) - img.cap_top)
            top, bottom = self.cfg.memento_alpha
            rows = (np.arange(s.get_height()) + y0 - sc.vy) / sc.vh
            f = top + (bottom - top) * np.clip(rows, 0, 1)
            a = pygame.surfarray.pixels_alpha(s)
            a[:] = (a * f[None, :]).astype(np.uint8)
            del a                                   # Sperre der Fläche lösen
            self._memento = (s, y0)
        return self._memento

    def _draw_memento(self, surf, alpha: float):
        s, y = self.memento_surface()
        w = s.get_width()
        s.set_alpha(round(alpha * 255))
        # Läuft nach links. Die erste Kopie kommt von rechts herein, mit dem ersten Buchstaben
        # voran, die weiteren folgen ihr. Davor ist nichts.
        x = surf.get_width() - self.scroll_mm * self.screen.sx
        if x < -w:
            x %= w
            x -= w
        while x < surf.get_width():
            surf.blit(s, (round(x), y))
            x += w
