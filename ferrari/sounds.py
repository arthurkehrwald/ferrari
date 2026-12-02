"""Samples zusätzlich zum Motorsound (Meilenstein 3): Reifenquietschen und Partytröte.

Anlassen, Abstellen und Abwürgen kommen aus engine-sim selbst. Hier nur, was engine-sim
nicht kann. Ausgabe über pygame.mixer auf den Sink ferrari-effects (PULSE_SINK, über
pipewire-pulse). Fehlt pygame, der Sink oder eine Datei, wird gewarnt und der Ton fällt
weg; das Programm läuft weiter.
"""
from __future__ import annotations

import logging
import os
import random

from .config import SoundConfig
from .drive import Stalled
from .sim import CarState

log = logging.getLogger("ferrari.sounds")

SKID_RAMP_S = 0.05      # Lautstärkeänderung des Quietschens von 0 auf 1, gegen Knacken


def init_mixer(sink: str | None):
    """pygame.mixer auf den gewünschten Sink. Liefert das Modul oder None."""
    if sink:
        os.environ["PULSE_SINK"] = sink
    # SDL wählt sonst evtl. ALSA oder den PipeWire-Treiber, die PULSE_SINK nicht beachten
    os.environ.setdefault("SDL_AUDIODRIVER", "pulseaudio")
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    try:
        import pygame.mixer as mixer
        mixer.pre_init(44100, -16, 2, 512)
        mixer.init()
        mixer.set_num_channels(8)
        return mixer
    except Exception as e:     # ImportError, pygame.error (kein Audiogerät)
        log.warning("Samples ohne Ton, pygame.mixer nicht verfügbar: %s", e)
        return None


def sample_files(path) -> list:
    """Ein Ordner liefert alle *.wav darin (sortiert), eine Datei sich selbst."""
    if path is None:
        return []
    return sorted(path.glob("*.wav")) if path.is_dir() else [path]


class Sounds:
    """Quietschen: zufällige Samples ohne Pause nacheinander (Channel.queue), nie dasselbe
    zweimal hintereinander. Läuft auf einem reservierten Kanal, damit die Lautstärke schon
    vor dem Start stimmt."""

    def __init__(self, cfg: SoundConfig, mixer, rng: random.Random | None = None):
        self.cfg = cfg
        self.mixer = mixer
        self.rng = rng or random.Random()
        self.skids = [s for s in map(self._load, sample_files(cfg.skid)) if s]
        if mixer is not None and cfg.skid is not None and not self.skids:
            log.warning("Keine Quietsch-Samples unter %s", cfg.skid)
        self.horn = self._load(cfg.party_horn)
        if self.horn:
            self.horn.set_volume(cfg.party_horn_volume)
        self.skid_channel = None
        if self.skids:
            mixer.set_reserved(1)
            self.skid_channel = mixer.Channel(0)
        self.skid_level = 0.0       # aktuelle Lautstärke 0..1 vor skid_volume
        self.last_skid = None       # zuletzt gestartetes bzw. angestelltes Sample

    def _load(self, path):
        if self.mixer is None or path is None:
            return None
        try:
            return self.mixer.Sound(str(path))
        except Exception as e:
            log.warning("Sample %s nicht ladbar: %s", path, e)
            return None

    def handle(self, event) -> None:
        """Ereignisse von Drive.tick()."""
        if isinstance(event, Stalled) and event.milestone and self.horn:
            self.horn.play()

    def _next_skid(self):
        choices = [s for s in self.skids if s is not self.last_skid] or self.skids
        self.last_skid = self.rng.choice(choices)
        return self.last_skid

    def update(self, dt: float, st: CarState | None) -> None:
        """Einmal pro Tick. st ist im Standby None."""
        ch = self.skid_channel
        if ch is None:
            return
        target = st.skid if st else 0.0
        step = dt / SKID_RAMP_S
        if target > self.skid_level:
            self.skid_level = min(target, self.skid_level + step)
        else:
            self.skid_level = max(target, self.skid_level - step)
        if self.skid_level > 0:
            ch.set_volume(self.skid_level * self.cfg.skid_volume)
            if not ch.get_busy():
                ch.play(self._next_skid())
            if ch.get_queue() is None:
                ch.queue(self._next_skid())     # schließt nahtlos an
        elif ch.get_busy():
            ch.stop()                           # verwirft auch das angestellte Sample

    def close(self) -> None:
        if self.mixer is not None:
            self.mixer.quit()
