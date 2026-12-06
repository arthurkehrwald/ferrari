"""Ablauf im Standby: welches Video, Titelkarten, Störbild, Sendepause, Fortsetzen.

    Störbild -> "Es folgt" -> Video -> "Das war" -> Störbild -> "Es folgt" -> ...

Pro Video lassen sich die Karten (es_folgt, das_war) und das Störbild davor (rauschen)
abschalten. Darum wird das nächste Video schon vor dem Störbild gewählt. Beim Wechsel des
Programmpunkts, nach Fehlern und nach dem Fahren kommt das Störbild immer.

- Tag-Liste: alle passenden Videos gemischt, danach neu gemischt (nicht dasselbe zweimal
  hintereinander). ID-Liste: in der Reihenfolge, als Schleife.
- Ein neuer Programmpunkt beginnt sofort (Störbild), auch mitten im Video.
- pause()/resume() beim Fahren: Das Video läuft danach an derselben Stelle weiter, wenn der
  Programmpunkt noch derselbe ist.
- Zustand pro Programmpunkt (Mischreihenfolge, Video, Position) bleibt, bis ein anderer beginnt.

Videos spielt ein Player, den open_player(video, start_s) liefert (video.VideoPlayer oder in
Tests ein Fake). Er braucht: start(), update(dt), position, finished, failed, close().
"""
from __future__ import annotations

import datetime as dt
import logging
import random

from ..config import StandbyTvConfig
from . import schedule
from .catalog import Catalog, ProgramItem, Video

log = logging.getLogger("ferrari.tv")

STATIC = "static"
CARD_NEXT = "card_next"     # "Es folgt"
VIDEO = "video"
CARD_DONE = "card_done"     # "Das war"
SCREENSAVER = "screensaver"

CHECK_S = 1.0               # so oft wird das Programm geprüft
EPS = 1e-6                  # Rundungsfehler beim Herunterzählen
RETRY_S = 60.0              # kein Video abspielbar: so lange Bildschirmschoner, dann neuer Versuch


class Slot:
    """Zustand eines Programmpunkts: Reihenfolge der Videos."""

    def __init__(self, item: ProgramItem | None, videos: list[Video], rng: random.Random):
        self.item = item
        self.videos = videos
        self.rng = rng
        self.shuffle = item is not None and item.tags is not None
        self._bag: list[Video] = []
        self._i = -1
        self.last: Video | None = None

    def next(self) -> Video | None:
        if not self.videos:
            return None
        if self.shuffle:
            if not self._bag:
                self._bag = list(self.videos)
                self.rng.shuffle(self._bag)
                if len(self._bag) > 1 and self._bag[0] == self.last:
                    self._bag[0], self._bag[-1] = self._bag[-1], self._bag[0]
            v = self._bag.pop(0)
        else:
            self._i = (self._i + 1) % len(self.videos)
            v = self.videos[self._i]
        self.last = v
        return v


class Channel:
    def __init__(self, catalog: Catalog | None, cfg: StandbyTvConfig, open_player,
                 rng: random.Random | None = None):
        self.catalog = catalog
        self.cfg = cfg
        self.open_player = open_player
        self.rng = rng or random.Random()
        self.phase = STATIC
        self.phase_s = 0.0          # Zeit in der aktuellen Phase
        self._left = 0.0            # Restzeit von Störbild und Karten
        self._then = None           # was nach dem Störbild kommt
        self._pending: Video | None = None   # schon gewähltes nächstes Video (then="begin")
        self.item: ProgramItem | None = None
        self.slot: Slot | None = None
        self.video: Video | None = None
        self.player = None
        self.position = 0.0         # gemerkte Stelle beim Pausieren
        self.paused = False
        self._resume_phase: str | None = None
        self._started = False
        self._check = 0.0
        self._failures = 0

    # --- Programm ---------------------------------------------------------------------------

    def _scheduled(self, wall: dt.datetime) -> ProgramItem | None:
        if self.catalog is None:
            return None
        cur = schedule.current(self.catalog.program, self.catalog.days, wall)
        return cur[0] if cur else None

    def _switch(self, item: ProgramItem | None):
        self._close_player()
        self.video = None
        self._pending = None
        self.item = item
        videos = self.catalog.videos_for(item) if item is not None and self.catalog else []
        self.slot = Slot(item, videos, self.rng)
        self._failures = 0
        log.info("Programm: %s", item.describe() if item else "keins (Bildschirmschoner)")
        if item is None or item.pause:
            self._static(SCREENSAVER)
        else:
            self._static("next")

    # --- Phasen -----------------------------------------------------------------------------

    def _set(self, phase: str, left: float = 0.0):
        self.phase = phase
        self.phase_s = 0.0
        self._left = left

    def _static(self, then):
        self._then = then
        self._set(STATIC, self.cfg.static_s)

    def _pick(self) -> Video | None:
        v = self.slot.next() if self.slot else None
        if v is None:
            self._set(SCREENSAVER, RETRY_S if self.slot and self.slot.videos else 0.0)
        return v

    def _next_video(self):
        v = self._pick()
        if v is not None:
            self._begin(v)

    def _begin(self, v: Video):
        """Video v beginnen: mit Karte "Es folgt" oder gleich."""
        self.video = v
        self.position = 0.0
        self.player = self.open_player(v, 0.0)        # puffert schon während der Karte
        if v.es_folgt:
            self._set(CARD_NEXT, self.cfg.card_s)
        else:
            self._set(VIDEO)
            self.player.start()

    def _advance(self):
        """Nach einem Video (und seiner Karte): nächstes wählen, Störbild nur wenn gewünscht."""
        v = self._pick()
        if v is None:
            return
        if v.rauschen:
            self._pending = v
            self._static("begin")
        else:
            self._begin(v)

    def _after_static(self):
        then, self._then = self._then, None
        if then == "next":
            self._next_video()
        elif then == "begin":
            v, self._pending = self._pending, None
            if v is not None:
                self._begin(v)
            else:
                self._next_video()
        elif then == "resume_video":
            self.player = self.open_player(self.video, self.position)
            self.player.start()
            self._set(VIDEO)
        elif then == CARD_NEXT:
            self.player = self.open_player(self.video, 0.0)
            self._set(CARD_NEXT, self.cfg.card_s)
        elif then == CARD_DONE:
            self._set(CARD_DONE, self.cfg.card_s)
        else:
            self._set(SCREENSAVER)

    def _failed(self):
        log.warning("Video %s nicht abspielbar: %s", self.video.file if self.video else "?",
                    getattr(self.player, "error", None))
        self._close_player()
        self._failures += 1
        if self.slot and self._failures >= max(1, len(self.slot.videos)):
            log.warning("Kein Video dieses Programmpunkts abspielbar, Bildschirmschoner")
            self._set(SCREENSAVER, RETRY_S)
        else:
            self._static("next")

    def _close_player(self):
        if self.player is not None:
            self.player.close()
            self.player = None

    # --- Takt -------------------------------------------------------------------------------

    def update(self, dt_s: float, wall: dt.datetime):
        if self.paused:
            return
        self._check -= dt_s
        if not self._started or self._check <= 0:
            self._check = CHECK_S
            item = self._scheduled(wall)
            if not self._started or item != self.item:
                self._started = True
                self._switch(item)
        self.phase_s += dt_s
        if self.phase == STATIC:
            self._left -= dt_s
            if self._left <= EPS:
                self._after_static()
        elif self.phase == CARD_NEXT:
            if self.player is not None and self.player.failed:
                self._failed()
                return
            self._left -= dt_s
            if self._left <= EPS:
                self._set(VIDEO)
                self.player.start()
        elif self.phase == VIDEO:
            self.player.update(dt_s)
            self.position = self.player.position
            if self.player.failed:
                self._failed()
            elif self.player.finished:
                self._failures = 0
                self._close_player()
                if self.video is not None and self.video.das_war:
                    self._set(CARD_DONE, self.cfg.card_s)
                else:
                    self._advance()
        elif self.phase == CARD_DONE:
            self._left -= dt_s
            if self._left <= EPS:
                self._advance()
        elif self.phase == SCREENSAVER and self._left > 0:
            self._left -= dt_s          # Wiederholung nach Fehlern
            if self._left <= EPS:
                self._failures = 0
                self._static("next")

    # --- Fahren -----------------------------------------------------------------------------

    def pause(self):
        """Beim Wechsel in den Fahrtmodus: Decoder beenden, Stelle merken."""
        if self.paused:
            return
        self.paused = True
        self._resume_phase = self._then if self.phase == STATIC else self.phase
        if self.player is not None:
            if self.phase == VIDEO:
                self.position = self.player.position
            self._close_player()

    def resume(self, wall: dt.datetime | None = None):
        """Zurück im Standby: Störbild, dann weiter wie vorher, wenn der Programmpunkt noch
        derselbe ist."""
        if not self.paused:
            return
        self.paused = False
        if not self._started:
            return
        if wall is not None and self._scheduled(wall) != self.item:
            self._switch(self._scheduled(wall))
            return
        ph = self._resume_phase
        self._check = CHECK_S
        if ph == VIDEO and self.video is not None:
            self._static("resume_video")
        elif ph in (CARD_NEXT, CARD_DONE) and self.video is not None:
            self._static(ph)
        elif ph in ("next", "begin", "resume_video", SCREENSAVER):
            self._static(ph)
        else:
            self._static("next" if self.slot and self.slot.videos else SCREENSAVER)

    def close(self):
        self._close_player()
