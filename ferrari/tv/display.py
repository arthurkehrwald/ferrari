"""Bildschirm des Röhrenfernsehers: Maßstab mm -> Pixel und Öffnen des Displays.

Gezeichnet wird in Millimetern auf dem Glas. Der sichtbare Bereich (Overscan) und seine Größe
kommen aus der Konfiguration (eingemessen mit python -m ferrari.tv.testcard). Weil 720x576 auf
einer 4:3-Röhre keine quadratischen Pixel hat, gibt es getrennte Maßstäbe für x und y.
"""
from __future__ import annotations

import logging
import os

from ..config import TvConfig

log = logging.getLogger("ferrari.tv")

# Seite der Referenzgrafik images/fahrtanzeige-referenz.svg in mm
REF_W, REF_H = 120.0, 100.0


class Screen:
    """Umrechnung mm -> px. Ursprung (0, 0) ist die linke obere Ecke des sichtbaren Bereichs."""

    def __init__(self, mode, visible_px, visible_mm):
        import pygame
        self.size = tuple(mode)
        self.vx, self.vy, self.vw, self.vh = visible_px
        self.mm_w, self.mm_h = (float(v) for v in visible_mm)
        self.sx = self.vw / self.mm_w          # px pro mm, waagerecht
        self.sy = self.vh / self.mm_h          # px pro mm, senkrecht
        self.xstretch = self.sx / self.sy      # Breite, um die quadratisch Gerendertes wächst
        self.visible = pygame.Rect(self.vx, self.vy, self.vw, self.vh)
        # Die Referenz (120 x 100 mm) wird unverzerrt und mittig in den sichtbaren Bereich gelegt
        self.k = min(self.mm_w / REF_W, self.mm_h / REF_H)
        self.ref_ox = (self.mm_w - REF_W * self.k) / 2
        self.ref_oy = (self.mm_h - REF_H * self.k) / 2

    @classmethod
    def from_config(cls, cfg: TvConfig) -> "Screen":
        return cls(cfg.mode, cfg.visible_px, cfg.visible_mm)

    # --- mm -> px ---------------------------------------------------------------------------

    def x(self, mm: float) -> float:
        return self.vx + mm * self.sx

    def y(self, mm: float) -> float:
        return self.vy + mm * self.sy

    def w(self, mm: float) -> int:
        return max(0, round(mm * self.sx))

    def h(self, mm: float) -> int:
        return max(0, round(mm * self.sy))

    def rect(self, x: float, y: float, w: float, h: float):
        """Rechteck in mm. Kanten werden einzeln gerundet, damit Nachbarn lückenlos passen."""
        import pygame
        left, top = round(self.x(x)), round(self.y(y))
        return pygame.Rect(left, top, round(self.x(x + w)) - left, round(self.y(y + h)) - top)

    # --- Koordinaten der Referenzgrafik -----------------------------------------------------

    def ref_x(self, x: float) -> float:
        """x der Referenz (mm) -> mm auf dem Glas."""
        return self.ref_ox + x * self.k

    def ref_y(self, y: float) -> float:
        return self.ref_oy + y * self.k

    def ref_rect(self, x: float, y: float, w: float, h: float):
        return self.rect(self.ref_x(x), self.ref_y(y), w * self.k, h * self.k)

    def ref_mm(self, size: float) -> float:
        """Länge der Referenz -> mm auf dem Glas."""
        return size * self.k


def open_display(cfg: TvConfig, window: bool = False):
    """Öffnet den Fernseher (KMS/DRM, Vollbild, VSync) oder ein Fenster. Liefert die
    Zeichenfläche oder None, wenn es kein Display gibt (das Auto läuft dann ohne Bild)."""
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    # Ohne den Hinweis wartet flip() nicht auf den Bildwechsel (gemessen: über 1000 fps).
    # Mit ihm setzt SDL 576p50 und die Schleife läuft im Takt der Röhre.
    os.environ.setdefault("SDL_RENDER_VSYNC", "1")
    if not window:
        # SDL nimmt sonst den Renderer "opengl" (Desktop-GL). Auf dem Pi 5 unter KMSDRM bleibt
        # das Bild damit schwarz, obwohl alles fehlerfrei läuft. GLES funktioniert.
        os.environ.setdefault("SDL_FRAMEBUFFER_ACCELERATION", "opengles2")
    import pygame
    try:
        pygame.display.init()
        if window:
            surf = pygame.display.set_mode(cfg.mode, pygame.SCALED | pygame.RESIZABLE)
            pygame.display.set_caption("Ferrari - Fernseher")
        else:
            # Nicht SCALED: Damit bliebe SDL im Desktopmodus (1280x720@60) und skalierte.
            surf = pygame.display.set_mode(cfg.mode, pygame.FULLSCREEN)
            pygame.mouse.set_visible(False)
    except pygame.error as e:
        log.warning("Fernseher nicht verfügbar, weiter ohne Bild: %s", e)
        return None
    log.info("Fernseher: %dx%d über %s", *surf.get_size(), pygame.display.get_driver())
    if surf.get_size() != tuple(cfg.mode):
        log.warning("Fernseher hat %dx%d statt tv.mode %dx%d, das Bild sitzt falsch",
                    *surf.get_size(), *cfg.mode)
    return surf
