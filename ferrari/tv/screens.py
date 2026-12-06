"""Bilder des Standby: Störbild, "Es folgt" / "Das war", Video, Bildschirmschoner, Hinweis."""
from __future__ import annotations

import random

import pygame

from ..config import TvConfig
from .assets import Assets, grey
from .catalog import Video
from .display import Screen

BLACK = (0, 0, 0)
NOISE_FRAMES = 8
NOISE_SIZE = (180, 144)     # Rauschen in grober Auflösung, ohne Glättung hochskaliert
CARD_MARGIN_MM = 8
SMALL_CAP_MM = 6.5          # "Es folgt", "von"
BIG_CAP_MM = 11.0           # Displayname, Ersteller
LINE_GAP = 0.55             # Zeilenabstand als Anteil der Buchstabenhöhe


def wrap(words: list[str], fits) -> list[str]:
    """Wörter zu Zeilen, die fits(zeile) erfüllen. Zu lange Einzelwörter bleiben stehen."""
    lines: list[str] = []
    for w in words:
        if lines and fits(lines[-1] + " " + w):
            lines[-1] += " " + w
        else:
            lines.append(w)
    return lines


class Screensaver:
    """Bild prallt mit konstanter Geschwindigkeit diagonal an den Rändern ab (DVD-Spieler)."""

    def __init__(self, cfg: TvConfig, screen: Screen, assets: Assets, rng: random.Random):
        self.cfg = cfg.standby
        self.screen = screen
        self.assets = assets
        self.rng = rng
        self._img: pygame.Surface | None = None
        self.w_mm = self.h_mm = 0.0
        self.x = self.y = 0.0
        self.vx = self.vy = 0.0
        self.reset()

    def image(self) -> pygame.Surface:
        if self._img is None:
            sc, h = self.screen, self.cfg.screensaver_height_mm
            if self.cfg.screensaver_image is not None:
                nw, nh = self.assets.natural_size(self.cfg.screensaver_image)
                w = h * nw / nh
                self._img = self.assets.image(self.cfg.screensaver_image, sc.w(w), sc.h(h))
            else:
                self._img = self.assets.text("mono", "SENDEPAUSE", h * 0.45).surface
            self.w_mm = self._img.get_width() / sc.sx
            self.h_mm = self._img.get_height() / sc.sy
        return self._img

    def reset(self):
        self.image()
        sc, v = self.screen, self.cfg.screensaver_speed_mm_s / 2 ** 0.5
        self.x = self.rng.uniform(0, max(0.0, sc.mm_w - self.w_mm))
        self.y = self.rng.uniform(0, max(0.0, sc.mm_h - self.h_mm))
        self.vx, self.vy = self.rng.choice((-v, v)), self.rng.choice((-v, v))

    def update(self, dt: float):
        sc = self.screen
        self.x += self.vx * dt
        self.y += self.vy * dt
        max_x, max_y = max(0.0, sc.mm_w - self.w_mm), max(0.0, sc.mm_h - self.h_mm)
        if self.x < 0 or self.x > max_x:
            self.vx = -self.vx
            self.x = min(max(self.x, 0.0), max_x)
        if self.y < 0 or self.y > max_y:
            self.vy = -self.vy
            self.y = min(max(self.y, 0.0), max_y)

    def draw(self, surf: pygame.Surface):
        surf.fill(BLACK)
        surf.blit(self.image(), (round(self.screen.x(self.x)), round(self.screen.y(self.y))))


class Screens:
    def __init__(self, cfg: TvConfig, screen: Screen, assets: Assets, rng: random.Random):
        self.cfg = cfg
        self.screen = screen
        self.assets = assets
        self.rng = rng
        self.screensaver = Screensaver(cfg, screen, assets, rng)
        self._noise: list[pygame.Surface] = []
        self._cards: dict = {}
        # Letztes Videobild: bleibt stehen, bis das nächste Video sein erstes Bild hat
        # (nahtloser Wechsel ohne Karte und Störbild)
        self._held_src: pygame.Surface | None = None
        self._held: pygame.Surface | None = None

    # --- Störbild ---------------------------------------------------------------------------

    def noise(self) -> list[pygame.Surface]:
        if not self._noise:
            import numpy as np
            rs = np.random.default_rng(1)
            pal = [(i, i, i) for i in range(256)]
            for _ in range(NOISE_FRAMES):
                arr = rs.integers(0, 256, NOISE_SIZE, dtype=np.uint8)   # (w, h)
                small = pygame.Surface(NOISE_SIZE, depth=8)
                small.set_palette(pal)
                pygame.surfarray.blit_array(small, arr)
                big = pygame.transform.scale(small, self.screen.size)
                self._noise.append(big)
        return self._noise

    def forget_video(self):
        """Gehaltenes Videobild verwerfen (nach Karte, Störbild, Bildschirmschoner)."""
        self._held = self._held_src = None

    def draw_static(self, surf: pygame.Surface):
        self.forget_video()
        surf.blit(self.rng.choice(self.noise()), (0, 0))

    # --- Titelkarten ------------------------------------------------------------------------

    def card(self, done: bool, video: Video) -> pygame.Surface:
        key = (done, video.title, video.author)
        s = self._cards.get(key)
        if s is None:
            if len(self._cards) > 20:
                self._cards.clear()
            s = self._cards[key] = self._render_card(done, video)
        return s

    def _render_card(self, done: bool, video: Video) -> pygame.Surface:
        sc, a = self.screen, self.assets
        max_w = sc.mm_w - 2 * CARD_MARGIN_MM
        big = BIG_CAP_MM
        while True:
            def fits(text, cap=big):
                return a.text_width_mm("mono", text, cap) <= max_w
            title = wrap(video.title.split(), fits)
            author = wrap(video.author.split(), fits) if video.author else []
            if len(title) <= 3 and len(author) <= 2 and all(map(fits, title + author)) \
                    or big < SMALL_CAP_MM * 1.1:
                break
            big *= 0.85
        lines = [("Das war" if done else "Es folgt", SMALL_CAP_MM)]
        lines += [(t, big) for t in title]
        if author:
            lines += [("von", SMALL_CAP_MM)] + [(t, big) for t in author]
        total = sum(c for _, c in lines) + sum(c * LINE_GAP * 2 for _, c in lines[1:]) / 2
        surf = pygame.Surface(sc.size)
        y = (sc.mm_h - total) / 2
        cx = sc.x(sc.mm_w / 2)
        for i, (text, cap) in enumerate(lines):
            if i:
                y += cap * LINE_GAP
            img = a.fit_text("mono", text, cap, max_w)
            img.blit_cap(surf, cx, sc.y(y), center=True)
            y += cap
        return surf

    def draw_card(self, surf: pygame.Surface, done: bool, video: Video | None):
        self.forget_video()
        if video is None:
            surf.fill(BLACK)
        else:
            surf.blit(self.card(done, video), (0, 0))

    # --- Video ------------------------------------------------------------------------------

    def draw_video(self, surf: pygame.Surface, player):
        surf.fill(BLACK)
        frame = player.frame() if player is not None else None
        if frame is not None:
            if frame is not self._held_src:
                # Kopie, denn das Bild gehört dem Player und verschwindet mit ihm
                self._held_src, self._held = frame, frame.copy()
        else:
            frame = self._held
        if frame is not None:
            surf.blit(frame, frame.get_rect(center=self.screen.visible.center))

    # --- Hinweis ----------------------------------------------------------------------------

    def draw_hint(self, surf: pygame.Surface):
        sc = self.screen
        img = self.assets.fit_text("mono", self.cfg.hint_text, 9.0, sc.mm_w - 16)
        pad_x, pad_y = sc.w(5), sc.h(5)
        box = img.surface.get_rect(center=(sc.x(sc.mm_w / 2), sc.y(sc.mm_h / 2)))
        box.height = img.cap_h
        box.center = (round(sc.x(sc.mm_w / 2)), round(sc.y(sc.mm_h / 2)))
        frame = box.inflate(2 * pad_x, 2 * pad_y)
        surf.fill(BLACK, frame)
        lw_x, lw_y = max(2, sc.w(1.2)), max(2, sc.h(1.2))
        c = grey(1)
        surf.fill(c, (frame.x, frame.y, frame.w, lw_y))
        surf.fill(c, (frame.x, frame.bottom - lw_y, frame.w, lw_y))
        surf.fill(c, (frame.x, frame.y, lw_x, frame.h))
        surf.fill(c, (frame.right - lw_x, frame.y, lw_x, frame.h))
        img.blit_cap(surf, box.centerx, box.top, center=True)
