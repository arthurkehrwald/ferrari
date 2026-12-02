"""Text für die LED-Matrix: Spalten-Bitmaps und Lauftext (rein rechnerisch, ohne Hardware).

Ein Bild ist ein bytes-Objekt mit einer Spalte pro Byte, Bit 0 ist die oberste Zeile. So
sind auch die Schriften von luma.core aufgebaut (CP437_FONT: 256 Zeichen zu 8 Spalten).
"""
from __future__ import annotations

import unicodedata

SPACE_COLS = 3      # Breite eines Leerzeichens
GAP_COLS = 1        # Abstand zwischen zwei Zeichen
LOOP_GAP = 16       # Abstand zwischen Ende und neuem Anfang beim Lauftext

# Zeichen, die CP437 nicht hat, aber oft im CD-Text stehen
_REPLACE = {"–": "-", "—": "-", "‘": "'", "’": "'", "‚": ",", "“": '"', "”": '"', "„": '"',
            "…": "...", "´": "'", "`": "'"}


def _default_font():
    from luma.core.legacy.font import CP437_FONT
    return CP437_FONT


def to_cp437(text: str) -> bytes:
    """Text in Codepage 437 (Umlaute, ß und viele Akzente gibt es dort). Was fehlt, wird
    ohne Akzent geschrieben, sonst '?'."""
    out = bytearray()
    for ch in text:
        ch = _REPLACE.get(ch, ch)
        for c in ch:
            try:
                out += c.encode("cp437")
            except UnicodeEncodeError:
                base = unicodedata.normalize("NFKD", c).encode("ascii", "ignore")
                out += base or b"?"
    return bytes(out)


def render(text: str, font=None) -> bytes:
    """Spalten des Textes in Proportionalschrift (leere Spalten am Rand jedes Zeichens
    entfernt, ein Spalte Abstand)."""
    font = font or _default_font()
    cols = bytearray()
    for code in to_cp437(text):
        glyph = list(font[code])
        while glyph and glyph[0] == 0:
            glyph.pop(0)
        while glyph and glyph[-1] == 0:
            glyph.pop()
        if not glyph:
            cols += bytes(SPACE_COLS)
            continue
        if cols:
            cols += bytes(GAP_COLS)
        cols += bytes(glyph)
    return bytes(cols)


class Marquee:
    """Steht still, wenn der Text passt (mittig), sonst läuft er von rechts nach links durch,
    mit einer Pause am Anfang jedes Durchlaufs. Ein neuer Text beginnt von vorn."""

    def __init__(self, width: int, speed_px_s: float, pause_s: float, font=None):
        self.width = width
        self.speed = speed_px_s
        self.pause = pause_s
        self.font = font
        self.text: str | None = None
        self._cols = b""
        self._t0 = 0.0

    def frame(self, text: str, now: float) -> bytes:
        if text != self.text:
            self.text = text
            self._cols = render(text, self.font)
            self._t0 = now
        cols = self._cols
        if len(cols) <= self.width:
            left = (self.width - len(cols)) // 2
            return bytes(left) + cols + bytes(self.width - len(cols) - left)
        loop = cols + bytes(LOOP_GAP)
        cycle = self.pause + len(loop) / self.speed
        t = (now - self._t0) % cycle
        offset = 0 if t < self.pause else min(len(loop) - 1, int((t - self.pause) * self.speed))
        return (loop + loop)[offset:offset + self.width]
