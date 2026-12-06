"""Videos abspielen: PyAV dekodiert in einem eigenen Thread, die Hauptschleife zeigt das Bild,
das zur Spielzeit passt.

- Dekodiert wird in Software (gemessen am Pi 5: ein SD-Video kostet ein Drittel bis die Hälfte
  eines Kerns), direkt in Graustufen und in der Zielgröße. Ton wird nicht dekodiert.
- Videos aus tools/tv_video.py haben genau die Größe des sichtbaren Bereichs und werden nicht
  skaliert. Andere werden mit erhaltenem Seitenverhältnis eingepasst (mit Warnung).
- Die Spielzeit läuft nur, solange gestartet und Bilder da sind. Fehlt der Nachschub, bleibt
  sie stehen, statt Bilder zu überspringen.
"""
from __future__ import annotations

import logging
import queue
import threading
from fractions import Fraction
from pathlib import Path

log = logging.getLogger("ferrari.tv.video")

BUFFER = 4                  # dekodierte Bilder im Voraus
UNDERRUN_S = 0.1            # so weit darf die Spielzeit dem letzten Bild vorauslaufen
_GREY_PALETTE = [(i, i, i) for i in range(256)]


def fit_size(src_w: int, src_h: int, sar: float, area_px: tuple[int, int],
             area_mm: tuple[float, float]) -> tuple[int, int]:
    """Größe in Pixeln, in der ein Video unverzerrt in den sichtbaren Bereich passt."""
    w, h = area_px
    if (src_w, src_h) == (w, h):
        return w, h
    dar = src_w * (sar or 1.0) / src_h          # Seitenverhältnis der Quelle auf dem Schirm
    area = area_mm[0] / area_mm[1]
    if dar > area:
        return w, max(2, round(h * area / dar))
    return max(2, round(w * dar / area)), h


class VideoPlayer:
    def __init__(self, path: Path, area_px: tuple[int, int], area_mm: tuple[float, float],
                 start_s: float = 0.0):
        self.path = Path(path)
        self.area_px = area_px
        self.area_mm = area_mm
        self.start_s = max(0.0, start_s)
        self.clock = self.start_s
        self.playing = False
        self.error: Exception | None = None
        self.size: tuple[int, int] | None = None
        self._q: queue.Queue = queue.Queue(maxsize=BUFFER)
        self._stop = threading.Event()
        self._done = threading.Event()
        self._end_s: float | None = None
        self._next = None
        self._cur = None            # (t, Array)
        self._surf = None
        self._thread = threading.Thread(target=self._run, name=f"video {self.path.name}",
                                        daemon=True)
        self._thread.start()

    # --- Decoder-Thread ---------------------------------------------------------------------

    def _put(self, item) -> bool:
        while not self._stop.is_set():
            try:
                self._q.put(item, timeout=0.1)
                return True
            except queue.Full:
                pass
        return False

    def _run(self):
        try:
            import av
            with av.open(str(self.path)) as c:
                s = c.streams.video[0]
                s.thread_type = "AUTO"
                cc = s.codec_context
                sar = float(cc.sample_aspect_ratio) if cc.sample_aspect_ratio else 1.0
                self.size = fit_size(cc.width, cc.height, sar, self.area_px, self.area_mm)
                if self.size != (cc.width, cc.height):
                    log.warning("%s: %dx%d wird auf %dx%d skaliert (mit tools/tv_video.py "
                                "umwandeln spart CPU)", self.path.name, cc.width, cc.height,
                                *self.size)
                rate = s.average_rate or s.guessed_rate or Fraction(25)
                step = 1 / float(rate)
                if self.start_s > 0 and s.time_base:
                    c.seek(int(self.start_s / s.time_base), stream=s, backward=True)
                t = None
                for frame in c.decode(s):
                    if self._stop.is_set():
                        return
                    t = frame.time if frame.time is not None else (t or 0.0) + step
                    if t + step / 2 < self.start_s:
                        continue                # vor der gemerkten Stelle (nach dem Springen)
                    w, h = self.size
                    arr = frame.reformat(width=w, height=h, format="gray").to_ndarray()
                    if not self._put((t, arr)):
                        return
                self._end_s = (t + step) if t is not None else self.start_s
        except Exception as e:      # kaputte Datei, fehlender Codec, kein PyAV
            self.error = e
        finally:
            self._done.set()

    # --- Hauptschleife ----------------------------------------------------------------------

    def start(self):
        self.playing = True

    def update(self, dt: float):
        if not self.playing or self.failed:
            return
        self.clock += dt
        while True:
            if self._next is None:
                try:
                    self._next = self._q.get_nowait()
                except queue.Empty:
                    break
            if self._next[0] <= self.clock + 1e-3:
                self._cur, self._next, self._surf = self._next, None, None
            else:
                break
        if self._next is None and not self._done.is_set():
            # Nachschub fehlt: Zeit anhalten, statt zu springen
            ref = self._cur[0] if self._cur else self.start_s
            self.clock = min(self.clock, ref + UNDERRUN_S)

    @property
    def position(self) -> float:
        return self.clock

    @property
    def failed(self) -> bool:
        return self.error is not None

    @property
    def finished(self) -> bool:
        return (self._done.is_set() and self.error is None and self._next is None
                and self._q.empty() and self.clock >= (self._end_s or 0.0))

    def frame(self):
        """Aktuelles Bild als 8-Bit-Surface (Graustufen) oder None."""
        if self._cur is None:
            return None
        if self._surf is None:
            import numpy as np
            import pygame
            arr = np.ascontiguousarray(self._cur[1])
            h, w = arr.shape
            surf = pygame.image.frombuffer(arr, (w, h), "P")
            surf.set_palette(_GREY_PALETTE)
            self._surf = (surf, arr)        # arr muss so lange leben wie die Surface
        return self._surf[0]

    def close(self):
        self._stop.set()
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self._thread.join(timeout=1.0)
