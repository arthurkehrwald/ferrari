"""Röhrenfernseher (Meilenstein 5, docs/meilenstein5.md).

Tv kennt keine Geräte: Es bekommt Ereignisse aus Drive (handle) und pro Takt einen TvInput
(update) und zeichnet auf eine beliebige Surface (draw). Dienst, tools/dash.py, die Vorschau
und die Tests nutzen es gleich.

Szenen:
- standby  Fernsehprogramm (channel.py, screens.py), darüber der Hinweis "Zündschlüssel drehen"
- drive    Fahranzeige (dashboard.py)
- stall    nach dem Abwürgen (stall.py), danach wieder standby
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import random
from dataclasses import dataclass

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

from ..config import Config
from ..drive import ControlsInStandby, Stalled
from .assets import Assets
from .catalog import CatalogError, load as load_catalog
from .channel import CARD_DONE, CARD_NEXT, SCREENSAVER, STATIC, VIDEO, Channel
from .dashboard import Dashboard, DriveView
from .display import Screen
from .screens import Screens
from .stall import StallScreen

log = logging.getLogger("ferrari.tv")

STANDBY, DRIVE, STALL = "standby", "drive", "stall"


@dataclass(frozen=True)
class TvInput:
    now: float                  # time.monotonic()
    wall: dt.datetime           # Uhrzeit für das Programm
    driving: bool = False
    speed_kmh: float = 0.0
    rpm: float = 0.0
    gear: int = 0
    limiter: bool = False
    stall_warning: bool = False
    fan_stage: int = 0
    steer: float = 0.0

    def drive_view(self) -> DriveView:
        return DriveView(self.speed_kmh, self.rpm, self.gear, self.limiter, self.stall_warning,
                         self.fan_stage, self.steer)


def open_catalog(path):
    try:
        cat = load_catalog(path)
    except CatalogError as e:
        log.warning("Kein Fernsehprogramm, nur Bildschirmschoner. %s", e)
        return None
    for w in cat.warnings:
        log.warning("tv.yaml: %s", w)
    log.info("Fernsehprogramm %s: %d Videos, %d Programmpunkte, %d Tag(e)", path,
             len(cat.videos), len(cat.program), cat.days)
    return cat


class Tv:
    def __init__(self, cfg: Config, catalog=False, open_player=None,
                 rng: random.Random | None = None):
        """catalog=False lädt tv.program aus der Konfiguration, None heißt kein Programm.
        open_player(video, start_s) ersetzt den Videoplayer (Tests)."""
        tv = cfg.tv
        self.cfg = tv
        self.rng = rng or random.Random()
        self.screen = Screen.from_config(tv)
        self.assets = Assets(self.screen, {"mono": tv.font_mono, "serif": tv.font_serif})
        self.dashboard = Dashboard(tv, self.screen, self.assets, cfg.drive.max_rpm,
                                   len(cfg.drive.gear_ratios))
        self.stall = StallScreen(tv, self.screen, self.assets, self.rng)
        self.screens = Screens(tv, self.screen, self.assets, self.rng)
        if catalog is False:
            catalog = open_catalog(tv.program)
        self.channel = Channel(catalog, tv.standby, open_player or self._open_player, self.rng)
        self.scene = STANDBY
        self.view = DriveView()
        self._stall_left = 0.0
        self._hint_left = 0.0
        self._pending_stall: Stalled | None = None

    def prepare(self):
        """Bilder und Texte beim Start vorbereiten (dauert gut eine Sekunde), damit später
        nichts ruckelt."""
        self.dashboard.prepare()
        self.screens.noise()
        self.screens.screensaver.image()

    def _open_player(self, video, start_s):
        from .video import VideoPlayer
        sc = self.screen
        return VideoPlayer(video.file, (sc.vw, sc.vh), (sc.mm_w, sc.mm_h), start_s)

    # --- Eingaben ---------------------------------------------------------------------------

    def handle(self, e):
        """Ereignisse aus Drive."""
        if isinstance(e, Stalled):
            self._pending_stall = e
        elif isinstance(e, ControlsInStandby):
            self._hint_left = self.cfg.hint_s

    def update(self, dt_s: float, inp: TvInput):
        if self._pending_stall is not None:
            e, self._pending_stall = self._pending_stall, None
            self.stall.start(e.count, e.milestone)
            self._stall_left = self.stall.duration
        self._stall_left = max(0.0, self._stall_left - dt_s)
        self._hint_left = max(0.0, self._hint_left - dt_s)
        scene = STALL if self._stall_left > 0 else DRIVE if inp.driving else STANDBY
        if scene != self.scene:
            if self.scene == STANDBY:
                self.channel.pause()
            if scene == STANDBY:
                self.channel.resume(inp.wall)
                self.screens.screensaver.reset()
            self._hint_left = 0.0
            self.scene = scene
        self.view = inp.drive_view()
        if scene == DRIVE:
            self.dashboard.update(dt_s, self.view)
        elif scene == STALL:
            self.stall.update(dt_s)
        else:
            self.channel.update(dt_s, inp.wall)
            if self.channel.phase == SCREENSAVER:
                self.screens.screensaver.update(dt_s)

    # --- Zeichnen ---------------------------------------------------------------------------

    def draw(self, surf, now: float):
        if self.scene == DRIVE:
            self.dashboard.draw(surf, self.view, now)
            return
        if self.scene == STALL:
            self.stall.draw(surf)
            return
        ch = self.channel
        if ch.phase == STATIC:
            self.screens.draw_static(surf)
        elif ch.phase in (CARD_NEXT, CARD_DONE):
            self.screens.draw_card(surf, ch.phase == CARD_DONE, ch.video)
        elif ch.phase == VIDEO:
            self.screens.draw_video(surf, ch.player)
        else:
            self.screens.forget_video()
            self.screens.screensaver.draw(surf)
        if self._hint_left > 0:
            self.screens.draw_hint(surf)

    def status(self) -> str:
        ch = self.channel
        if self.scene != STANDBY:
            return self.scene
        what = ch.video.title if ch.video and ch.phase != SCREENSAVER else ""
        item = ch.item.describe() if ch.item else "kein Programm"
        return f"{ch.phase} {what} ({item})".replace("  ", " ")

    def close(self):
        self.channel.close()
