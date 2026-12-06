"""Schriften, Texte und Bilder für den Fernseher, passend gerastert und zwischengespeichert.

- Texte werden über die Höhe der Großbuchstaben bzw. Ziffern (in mm) bemessen, wie man sie in
  der Referenzgrafik abliest, und waagerecht um screen.xstretch gestreckt.
- SVGs rastert rsvg-convert in genau der gebrauchten Pixelgröße (pygame kann SVGs nur in
  Originalgröße laden). PNGs werden geladen und skaliert.
- Fehlt eine Datei oder rsvg-convert, gibt es eine Warnung und einen Platzhalter.
"""
from __future__ import annotations

import io
import logging
import subprocess
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import pygame

from .display import Screen

log = logging.getLogger("ferrari.tv")

TEXT_CACHE = 600


def grey(v: float) -> tuple[int, int, int]:
    c = max(0, min(255, round(v * 255)))
    return (c, c, c)


@dataclass
class TextImage:
    surface: pygame.Surface
    cap_top: int        # Zeile, in der die Großbuchstaben beginnen
    cap_h: int          # ihre Höhe in px

    @property
    def baseline(self) -> int:
        return self.cap_top + self.cap_h

    def blit_cap(self, dst: pygame.Surface, x: float, cap_top_px: float, center: bool = False):
        """Zeichnen mit der Oberkante der Großbuchstaben bei cap_top_px."""
        if center:
            x -= self.surface.get_width() / 2
        dst.blit(self.surface, (round(x), round(cap_top_px - self.cap_top)))


class _Font:
    """Eine Schriftdatei. Größen werden über die Höhe eines Referenzzeichens bestimmt."""

    PROBE = 200

    def __init__(self, path: Path | None):
        self.path = path
        self._sizes: dict[int, pygame.font.Font] = {}
        self._ratio: dict[str, tuple[float, float]] = {}

    def font(self, size: int) -> pygame.font.Font:
        f = self._sizes.get(size)
        if f is None:
            try:
                f = pygame.font.Font(str(self.path) if self.path else None, size)
            except (OSError, FileNotFoundError) as e:
                log.warning("Schrift %s fehlt (%s), nehme die Standardschrift", self.path, e)
                self.path = None
                f = pygame.font.Font(None, size)
            self._sizes[size] = f
        return f

    def measure(self, size: int, ch: str) -> tuple[int, int]:
        """Oberkante und Höhe der Tinte von ch bei dieser Größe."""
        s = self.font(size).render(ch, True, (255, 255, 255))
        r = s.get_bounding_rect()
        return r.top, r.height

    def size_for(self, cap_px: float, ch: str) -> int:
        """Schriftgröße, bei der ch cap_px hoch ist."""
        if ch not in self._ratio:
            top, h = self.measure(self.PROBE, ch)
            self._ratio[ch] = (h / self.PROBE, top / self.PROBE)
        return max(4, round(cap_px / self._ratio[ch][0]))


class Assets:
    def __init__(self, screen: Screen, fonts: dict[str, Path | None]):
        if not pygame.font.get_init():
            pygame.font.init()
        self.screen = screen
        self.fonts = {k: _Font(p) for k, p in fonts.items()}
        self._text: OrderedDict = OrderedDict()
        self._images: dict = {}

    # --- Text -------------------------------------------------------------------------------

    def text(self, font: str, text: str, cap_mm: float, value: float = 1.0,
             cap_char: str = "H") -> TextImage:
        """Text in Weiß bzw. Grau (value 0..1) mit transparentem Hintergrund. Die Höhe von
        cap_char ist cap_mm auf dem Glas."""
        key = (font, text, round(cap_mm, 3), round(value, 3), cap_char)
        img = self._text.get(key)
        if img is not None:
            self._text.move_to_end(key)
            return img
        f = self.fonts[font]
        cap_px = cap_mm * self.screen.sy
        size = f.size_for(cap_px, cap_char)
        top, h = f.measure(size, cap_char)
        surf = f.font(size).render(text, True, grey(value))
        st = self.screen.xstretch
        if abs(st - 1) > 0.005 and surf.get_width() > 0:
            surf = pygame.transform.smoothscale(
                surf, (max(1, round(surf.get_width() * st)), surf.get_height()))
        img = TextImage(surf, top, h)
        self._text[key] = img
        if len(self._text) > TEXT_CACHE:
            self._text.popitem(last=False)
        return img

    def fit_text(self, font: str, text: str, cap_mm: float, max_w_mm: float,
                 value: float = 1.0) -> TextImage:
        """Wie text(), aber notfalls kleiner, damit er höchstens max_w_mm breit ist."""
        img = self.text(font, text, cap_mm, value)
        w = img.surface.get_width() / self.screen.sx
        if w > max_w_mm:
            img = self.text(font, text, cap_mm * max_w_mm / w * 0.98, value)
        return img

    def text_width_mm(self, font: str, text: str, cap_mm: float) -> float:
        return self.text(font, text, cap_mm).surface.get_width() / self.screen.sx

    # --- Bilder -----------------------------------------------------------------------------

    def image(self, path: Path | None, w_px: int, h_px: int) -> pygame.Surface:
        """Bild in genau dieser Pixelgröße (SVG gerastert, PNG skaliert)."""
        w_px, h_px = max(1, int(w_px)), max(1, int(h_px))
        key = (path, w_px, h_px)
        img = self._images.get(key)
        if img is None:
            img = self._load(path, w_px, h_px)
            self._images[key] = img
        return img

    def natural_size(self, path: Path | None) -> tuple[int, int]:
        """Eigene Größe eines Bildes in Pixeln (SVG bei 96 dpi), für das Seitenverhältnis."""
        try:
            if path is None:
                raise FileNotFoundError("kein Pfad")
            if Path(path).suffix.lower() == ".svg":
                png = subprocess.run(["rsvg-convert", str(path)], check=True,
                                     capture_output=True, timeout=20).stdout
                return pygame.image.load(io.BytesIO(png), "x.png").get_size()
            return pygame.image.load(str(path)).get_size()
        except (OSError, pygame.error, subprocess.SubprocessError):
            return (4, 3)

    def image_rect(self, path: Path | None, rect: pygame.Rect) -> pygame.Surface:
        return self.image(path, rect.width, rect.height)

    def _load(self, path, w, h) -> pygame.Surface:
        try:
            if path is None:
                raise FileNotFoundError("kein Pfad")
            if Path(path).suffix.lower() == ".svg":
                png = subprocess.run(
                    ["rsvg-convert", "-w", str(w), "-h", str(h), str(path)],
                    check=True, capture_output=True, timeout=20).stdout
                surf = pygame.image.load(io.BytesIO(png), "x.png")
            else:
                surf = pygame.image.load(str(path))
            if surf.get_bitsize() not in (24, 32):     # smoothscale kann nur 24/32 Bit
                tmp = pygame.Surface(surf.get_size(), pygame.SRCALPHA)
                tmp.blit(surf, (0, 0))
                surf = tmp
            if surf.get_size() != (w, h):
                surf = pygame.transform.smoothscale(surf, (w, h))
            if pygame.display.get_surface():
                surf = surf.convert_alpha()
            return surf
        except (OSError, pygame.error, subprocess.SubprocessError) as e:
            log.warning("Bild %s nicht ladbar (%s), Platzhalter", path, e)
            return self._placeholder(path, w, h)

    def _placeholder(self, path, w, h) -> pygame.Surface:
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.rect(surf, grey(0.6), surf.get_rect(), max(2, w // 30))
        f = pygame.font.Font(None, max(10, h // 5))
        t = f.render(Path(path).name if path else "?", True, grey(0.6))
        surf.blit(t, t.get_rect(center=surf.get_rect().center))
        return surf
