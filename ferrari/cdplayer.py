"""CD-Spieler (Meilenstein 4): liest die CD komplett in den RAM und spielt sie über pw-play
auf dem Sink ferrari-music.

Zwei Threads:
- **Laufwerk** (`CdPlayer.run`): verbindet sich neu, wenn das Laufwerk fehlt, sendet den
  Aufweckbefehl, erkennt eingelegte CDs, liest TOC, Audio und CD-Text, wirft aus. Nur dieser
  Thread spricht mit dem Laufwerk.
- **Ausgabe** (`_Output`): holt Audio aus dem RAM (`pull`) und schreibt es in pw-play. Der
  kleine Puffer von pw-play gibt den Takt vor.

Nächster/vorheriger Track ändern nur die Abspielposition und kehren sofort zurück. Auswerfen
geht als Befehl an den Laufwerks-Thread. Den Zustand liest man über `state` (Schnappschuss).

Regeln aus plan.md: Beim Einlegen startet die Wiedergabe, am Ende wird ausgeworfen, und es
soll nie eine CD im Laufwerk stecken, die nicht gespielt wird. Unbrauchbare Scheiben werden
deshalb sofort ausgeworfen.
"""
from __future__ import annotations

import array
import bisect
import errno
import logging
import os
import queue
import subprocess
import threading
import time
from dataclasses import dataclass

from .config import CdConfig
from .devices import Connected, Lost
from .devices.cdrom import (CDS_AUDIO, CDS_DISC_OK, CDS_DRIVE_NOT_READY, CDS_MIXED,
                            FRAME_BYTES, FRAMES_PER_S, GONE_ERRNOS, CdDrive, CdText, Track)

log = logging.getLogger("ferrari.cd")

# Zustände
ABSENT = "absent"       # kein Laufwerk
EMPTY = "empty"         # keine CD
LOADING = "loading"     # CD wird eingezogen, Laufwerk läuft an, TOC wird gelesen
PLAYING = "playing"
EJECTED = "ejected"     # gerade ausgeworfen, CD soll entnommen werden

BYTES_PER_S = FRAME_BYTES * FRAMES_PER_S
RETRY_S = 1.0
OUT_BLOCK = FRAME_BYTES * 2         # 26,7 ms pro Schreibvorgang an pw-play
FADE_SAMPLES = 441                  # 10 ms Einblenden nach Sprüngen
CDTEXT_AHEAD_S = 20                 # CD-Text erst lesen, wenn so viel Audio vorausgelesen ist
END_SEEK_S = 10                     # Testtaste: so weit vor das Ende der CD springen
FALLBACK_DEVICE = "/dev/sr0"        # wenn die udev-Regel (/dev/ferrari-cd) fehlt


@dataclass(frozen=True)
class CdInserted:
    tracks: int


@dataclass(frozen=True)
class CdTrack:
    number: int
    performer: str = ""
    title: str = ""


@dataclass(frozen=True)
class CdEjected:
    reason: str  # "button", "end", "unplayable", "lost"


@dataclass(frozen=True)
class CdState:
    status: str
    track: int = 0              # Nummer auf der CD, 0 = keine
    tracks: int = 0
    pos_s: float = 0.0          # im Track
    length_s: float = 0.0       # des Tracks
    read_frac: float = 0.0      # Anteil der CD im RAM
    errors: int = 0             # unlesbare Sektoren (werden Stille)
    performer: str = ""
    title: str = ""
    has_text: bool = False      # CD-Text gelesen und vorhanden
    ejected_at: float = 0.0     # monotonic

    @property
    def playing(self) -> bool:
        return self.status == PLAYING

    @property
    def has_disc(self) -> bool:
        return self.status in (LOADING, PLAYING)


def cd_leds(state: CdState, now: float, blink_s: float, blink_hz: float) -> tuple[bool, bool]:
    """(grün, rot): grün ohne CD, rot mit CD, nach dem Auswerfen blinkt rot für blink_s."""
    if state.status == ABSENT:
        return False, False
    if state.status in (LOADING, PLAYING):
        return False, True
    if state.status == EJECTED and now - state.ejected_at < blink_s:
        return False, int((now - state.ejected_at) * blink_hz * 2) % 2 == 0
    return True, False


def fade_in(block: bytes, done: int) -> tuple[bytes, int]:
    """Blendet Stereo-s16 ein. done = schon eingeblendete Samples. Liefert (Block, done)."""
    if done >= FADE_SAMPLES:
        return block, done
    s = array.array("h", block)
    frames = len(s) // 2
    for i in range(min(frames, FADE_SAMPLES - done)):
        g = (done + i) / FADE_SAMPLES
        s[2 * i] = int(s[2 * i] * g)
        s[2 * i + 1] = int(s[2 * i + 1] * g)
    return s.tobytes(), done + frames


class Disc:
    """Eine eingelegte CD im RAM: Tracks, Audio, welche Blöcke schon gelesen sind."""

    def __init__(self, tracks: list[Track], chunk_frames: int):
        self.tracks = tracks
        self.first = tracks[0].start
        self.end = tracks[-1].end
        self.frames = self.end - self.first
        self.chunk = chunk_frames
        self.data = bytearray(self.frames * FRAME_BYTES)    # Nullen = Stille
        self.n_chunks = -(-self.frames // chunk_frames)
        self.done = bytearray(self.n_chunks)
        self.done_count = 0
        self.bad = bytearray(self.frames)                   # 1 = unlesbarer Sektor
        self.errors = 0
        self.text: CdText | None = None
        self.text_read = False
        self.stopped = False                                # Motor nach dem Einlesen aus
        self._starts = [t.start - self.first for t in tracks]

    # Positionen sind Byte-Offsets in data, immer auf Sektorgrenzen beim Springen
    def track_index(self, pos: int) -> int:
        return max(0, bisect.bisect_right(self._starts, pos // FRAME_BYTES) - 1)

    def track_start(self, i: int) -> int:
        return self._starts[i] * FRAME_BYTES

    def track_end(self, i: int) -> int:
        return (self._starts[i] + self.tracks[i].length) * FRAME_BYTES

    def chunk_of(self, pos: int) -> int:
        return min(self.n_chunks - 1, pos // FRAME_BYTES // self.chunk)

    def chunk_range(self, c: int) -> tuple[int, int]:
        """(erster Sektor relativ zur CD, Anzahl)"""
        f0 = c * self.chunk
        return f0, min(self.chunk, self.frames - f0)

    def available(self, pos: int, n: int) -> bool:
        a, b = self.chunk_of(pos), self.chunk_of(pos + n - 1)
        return all(self.done[a:b + 1])

    def next_chunk(self, pos: int) -> int | None:
        """Nächster ungelesener Block ab der Abspielposition, danach von vorn."""
        start = self.chunk_of(pos)
        i = self.done.find(0, start)
        if i < 0:
            i = self.done.find(0, 0, start)
        return None if i < 0 else i

    def ahead_s(self, pos: int) -> float:
        """Wie viel ab pos lückenlos gelesen ist."""
        c = self.chunk_of(pos)
        i = self.done.find(0, c)
        end = self.frames if i < 0 else i * self.chunk
        return max(0, end * FRAME_BYTES - pos) / BYTES_PER_S

    def mark_done(self, c: int):
        if not self.done[c]:
            self.done[c] = 1
            self.done_count += 1

    @property
    def complete(self) -> bool:
        return self.done_count == self.n_chunks

    def track_unreadable(self, i: int) -> bool:
        a = self._starts[i]
        b = a + self.tracks[i].length
        return all(self.done[self.chunk_of(a * FRAME_BYTES):self.chunk_of((b - 1) * FRAME_BYTES) + 1]) \
            and self.bad.count(1, a, b) == b - a


class CdPlayer(threading.Thread):
    def __init__(self, cfg: CdConfig, events: queue.Queue, sink: str | None,
                 drive_factory=CdDrive, output: bool = True):
        super().__init__(name="cd", daemon=True)
        self.cfg = cfg
        self.events = events
        self.sink = sink
        self._open_drive = drive_factory
        self._lock = threading.RLock()
        self._quit = threading.Event()
        self._commands: queue.Queue = queue.Queue()
        self._drive = None
        self._status = ABSENT
        self._disc: Disc | None = None
        self._pos = 0                   # Abspielposition (Byte-Offset in disc.data)
        self._fade_done = FADE_SAMPLES  # < FADE_SAMPLES: wird gerade eingeblendet
        self._track_i = -1              # zuletzt gemeldeter Track
        self._at_end = False
        self._ejected_at = 0.0
        self._load_since = 0.0
        self._armed = True              # erst nach "leer" wird eine neue CD angenommen
        self._eject_pending: str | None = None
        self._warned = False
        self._path = cfg.device
        self._output = _Output(self, sink, cfg.audio_latency) if output else None

    # --- Schnittstelle für die Hauptschleife (threadsicher, kehrt sofort zurück) --------

    @property
    def state(self) -> CdState:
        with self._lock:
            d = self._disc
            if d is None or self._status != PLAYING:
                return CdState(self._status, ejected_at=self._ejected_at)
            i = d.track_index(self._pos)
            t = d.tracks[i]
            perf, title = d.text.track(t.number) if d.text else ("", "")
            return CdState(
                PLAYING, track=t.number, tracks=len(d.tracks),
                pos_s=(self._pos - d.track_start(i)) / BYTES_PER_S,
                length_s=t.length / FRAMES_PER_S, read_frac=d.done_count / d.n_chunks,
                errors=d.errors, performer=perf, title=title, has_text=d.text is not None,
                ejected_at=self._ejected_at)

    def next(self):
        with self._lock:
            d = self._disc
            if d is None or self._status != PLAYING:
                return
            i = self._playable_from(d.track_index(self._pos) + 1)
            if i is None:
                self._request_eject("end")
            else:
                self._jump(d.track_start(i))

    def prev(self):
        with self._lock:
            d = self._disc
            if d is None or self._status != PLAYING:
                return
            i = d.track_index(self._pos)
            if self._pos - d.track_start(i) < self.cfg.prev_restart_s * BYTES_PER_S:
                for j in range(i - 1, -1, -1):
                    if not d.track_unreadable(j):
                        i = j
                        break
            self._jump(d.track_start(i))

    def eject(self):
        self._commands.put("eject")

    def seek_end(self):
        """Testfunktion: END_SEEK_S vor das Ende der CD."""
        with self._lock:
            d = self._disc
            if d is not None and self._status == PLAYING:
                self._jump(max(0, len(d.data) - END_SEEK_S * BYTES_PER_S))

    def start(self):
        super().start()
        if self._output:
            self._output.start()

    def stop(self):
        self._quit.set()
        self._commands.put("quit")
        if self._output:
            self._output.stop()

    def close(self):
        self.stop()
        if self.is_alive():
            self.join(timeout=2)

    # --- Abspielposition (immer unter self._lock) ----------------------------------------

    def _jump(self, pos: int):
        self._pos = pos
        self._at_end = False
        self._fade_done = 0
        self._update_track()

    def _playable_from(self, i: int) -> int | None:
        d = self._disc
        while i < len(d.tracks):
            if not d.track_unreadable(i):
                return i
            i += 1
        return None

    def _update_track(self):
        d = self._disc
        i = d.track_index(self._pos)
        if i != self._track_i:
            self._track_i = i
            perf, title = d.text.track(d.tracks[i].number) if d.text else ("", "")
            self.events.put(CdTrack(d.tracks[i].number, perf, title))

    def pull(self, n: int) -> bytes | None:
        """n Byte Audio ab der Abspielposition, oder None, wenn sie noch nicht gelesen sind
        (dann Stille schreiben) oder die CD zu Ende ist."""
        with self._lock:
            d = self._disc
            if d is None or self._status != PLAYING or self._at_end:
                return None
            i = d.track_index(self._pos)
            if d.track_unreadable(i):
                j = self._playable_from(i + 1)
                if j is None:
                    self._at_end = True
                    return None
                self._jump(d.track_start(j))
            if self._pos >= len(d.data):
                self._at_end = True
                return None
            n = min(n, len(d.data) - self._pos)
            if not d.available(self._pos, n):
                return None
            block = bytes(d.data[self._pos:self._pos + n])
            self._pos += n
            if self._fade_done < FADE_SAMPLES:
                block, self._fade_done = fade_in(block, self._fade_done)
            self._update_track()
            if self._pos >= len(d.data):
                self._at_end = True
            return block

    def _request_eject(self, reason: str):
        self._commands.put(("eject", reason))

    # --- Laufwerks-Thread ----------------------------------------------------------------

    def run(self):
        while not self._quit.is_set():
            self.step()
        if self._drive is not None:
            self._drive.close()

    def step(self):
        """Ein Durchlauf des Laufwerks-Threads (einzeln aufrufbar für Tests)."""
        if self._drive is None:
            if not self._connect(self._warned):
                self._warned = True
                self._quit.wait(RETRY_S)
                return
            self._warned = False
        try:
            self._step()
        except OSError as e:
            if e.errno in GONE_ERRNOS or not os.path.exists(self._path):
                self._lost(f"{e.strerror or e}")
            elif e.errno == errno.ENOMEDIUM:
                self._disc_gone()
            else:
                log.warning("Laufwerk: %s", e)
                self._quit.wait(0.5)

    def _connect(self, warned: bool) -> bool:
        # Ohne udev-Regel (frisches System) das erste Laufwerk nehmen
        path = self.cfg.device
        if not os.path.exists(path) and os.path.exists(FALLBACK_DEVICE):
            path = FALLBACK_DEVICE
        try:
            drive = self._open_drive(path)
        except OSError as e:
            if not warned:
                log.warning("%s nicht verfügbar (%s), versuche es weiter", self.cfg.device,
                            e.strerror or e)
            return False
        try:
            if not drive.wake():
                log.warning("Laufwerk lehnt den Aufweckbefehl ab (kein SuperDrive?)")
        except OSError as e:
            log.warning("Aufweckbefehl fehlgeschlagen: %s", e)
        self._drive = drive
        self._path = path
        self._armed = True
        self._set_status(EMPTY)
        log.info("Laufwerk verbunden (%s)", path)
        self.events.put(Connected("cd"))
        return True

    def _lost(self, reason: str):
        was_disc = self._status in (LOADING, PLAYING)
        if self._drive is not None:
            self._drive.close()
        self._drive = None
        with self._lock:
            self._disc = None
        self._set_status(ABSENT)
        log.warning("Laufwerk getrennt: %s", reason)
        self.events.put(Lost("cd", reason))
        if was_disc:
            self.events.put(CdEjected("lost"))

    def _disc_gone(self):
        """Die CD ist beim Lesen verschwunden (sollte bei einem Schlitzlaufwerk nicht
        vorkommen)."""
        log.warning("CD beim Lesen verschwunden")
        with self._lock:
            had = self._status in (LOADING, PLAYING)
            self._disc = None
            self._status = EMPTY
        if had:
            self.events.put(CdEjected("lost"))

    def _set_status(self, status: str):
        with self._lock:
            self._status = status

    def _step(self):
        """Ein Durchlauf: Befehle, dann je nach Zustand warten, laden oder einen Block lesen."""
        timeout = 0.0 if self._status == PLAYING and self._reading() else self.cfg.poll_s
        try:
            cmd = self._commands.get(timeout=timeout)
        except queue.Empty:
            cmd = None
        if cmd == "quit":
            return
        if cmd is not None:
            reason = cmd[1] if isinstance(cmd, tuple) else "button"
            if self._status in (LOADING, PLAYING) or self._drive.status() in (
                    CDS_DISC_OK, CDS_DRIVE_NOT_READY):
                self._eject_pending = reason
        if self._eject_pending:
            self._do_eject()
            return

        if self._status == PLAYING:
            with self._lock:
                at_end = self._at_end
            if at_end:
                self._eject_pending = "end"
                self._do_eject()
            elif self._reading():
                self._read_step()
            else:
                self._drive.status()        # bemerkt ein abgestecktes Laufwerk
            return

        st = self._drive.status()
        if self._status == EJECTED:
            if st not in (CDS_DISC_OK, CDS_DRIVE_NOT_READY):
                self._armed = True
            if time.monotonic() - self._ejected_at >= self.cfg.eject_blink_s:
                self._set_status(EMPTY)
        if self._status in (EMPTY, EJECTED):
            if st not in (CDS_DISC_OK, CDS_DRIVE_NOT_READY):
                self._armed = True
            elif self._armed:
                self._set_status(LOADING)
                self._load_since = time.monotonic()
                log.info("CD erkannt")
        if self._status == LOADING:
            self._load(st)

    def _load(self, st: int):
        if time.monotonic() - self._load_since > self.cfg.load_timeout_s:
            log.warning("CD nach %.0f s nicht lesbar", self.cfg.load_timeout_s)
            self._eject_pending = "unplayable"
            return
        if st != CDS_DISC_OK:
            if st not in (CDS_DRIVE_NOT_READY,):
                # Doch keine CD (z.B. nur kurz angestoßen)
                self._set_status(EMPTY)
            return
        kind = self._drive.disc_type()
        if kind not in (CDS_AUDIO, CDS_MIXED):
            log.warning("Keine Audio-CD (Art %d), wird ausgeworfen", kind)
            self._eject_pending = "unplayable"
            return
        try:
            tracks = self._drive.tracks()
        except OSError as e:
            log.debug("TOC noch nicht lesbar: %s", e)
            return
        if not tracks:
            log.warning("CD ohne Audiotracks, wird ausgeworfen")
            self._eject_pending = "unplayable"
            return
        disc = Disc(tracks, self.cfg.read_frames)
        with self._lock:
            self._disc = disc
            self._pos = 0
            self._at_end = False
            self._fade_done = 0
            self._track_i = -1
            self._status = PLAYING
            self._update_track()
        log.info("CD mit %d Tracks, %.1f min, Wiedergabe startet nach %.1f s",
                 len(tracks), disc.frames / FRAMES_PER_S / 60,
                 time.monotonic() - self._load_since)
        self.events.put(CdInserted(len(tracks)))

    def _reading(self) -> bool:
        d = self._disc
        return d is not None and (not d.complete or not d.text_read
                                  or not d.stopped and self.cfg.stop_after_read)

    def _read_step(self):
        d = self._disc
        with self._lock:
            pos = self._pos
        if not d.text_read and (d.complete or d.ahead_s(pos) >= CDTEXT_AHEAD_S):
            self._read_text(d)
            return
        c = d.next_chunk(pos)
        if c is None:
            if self.cfg.stop_after_read and not d.stopped:
                d.stopped = True
                self._drive.stop()
                log.info("CD komplett im RAM (%d unlesbare Sektoren), Motor aus", d.errors)
            return
        self._read_chunk(d, c)
        if all(d.track_unreadable(i) for i in range(len(d.tracks))):
            log.warning("CD komplett unlesbar, wird ausgeworfen")
            self._eject_pending = "unplayable"

    def _read_chunk(self, d: Disc, c: int):
        f0, n = d.chunk_range(c)
        lba = d.first + f0
        view = memoryview(d.data)[f0 * FRAME_BYTES:(f0 + n) * FRAME_BYTES]
        for _ in range(1 + self.cfg.read_retries):
            try:
                self._drive.read(lba, n, view)
                d.mark_done(c)
                return
            except OSError as e:
                if e.errno in GONE_ERRNOS or e.errno == errno.ENOMEDIUM:
                    raise
                if self._quit.is_set():
                    return
        # Ist die CD noch da? Sonst nicht Sektor für Sektor Fehler sammeln
        if self._drive.status() != CDS_DISC_OK:
            raise OSError(errno.ENOMEDIUM, "keine CD")
        # Sektor für Sektor, was dann noch fehlt, bleibt Stille
        bad = 0
        for k in range(n):
            ok = False
            for _ in range(2):
                try:
                    self._drive.read(lba + k, 1, view[k * FRAME_BYTES:(k + 1) * FRAME_BYTES])
                    ok = True
                    break
                except OSError as e:
                    if e.errno in GONE_ERRNOS or e.errno == errno.ENOMEDIUM:
                        raise
            if not ok:
                d.bad[f0 + k] = 1
                bad += 1
        d.errors += bad
        d.mark_done(c)
        if bad:
            log.warning("%d unlesbare Sektoren ab %d (Stille)", bad, lba)

    def _read_text(self, d: Disc):
        d.text_read = True
        try:
            t0 = time.monotonic()
            text = self._drive.cdtext(d.tracks[-1].number)
        except OSError as e:
            log.warning("CD-Text nicht lesbar: %s", e)
            return
        log.info("CD-Text %s (%.1f s)", "gelesen" if text else "nicht vorhanden",
                 time.monotonic() - t0)
        if text:
            with self._lock:
                d.text = text
                self._track_i = -1          # Track mit Namen neu melden
                self._update_track()

    def _do_eject(self):
        """Erst Zustand und Musik umstellen, dann auswerfen: Der Auswurf blockiert bis zu
        5 s (das Laufwerk bremst die CD erst ab), so lange soll die LED schon blinken."""
        reason = self._eject_pending
        with self._lock:
            had_disc = self._disc is not None or self._status == LOADING
            self._disc = None
            self._status = EJECTED
            self._ejected_at = time.monotonic()
            self._armed = False
        if had_disc:
            self.events.put(CdEjected(reason))
        try:
            t0 = time.monotonic()
            self._drive.eject()
        except OSError as e:
            if e.errno in GONE_ERRNOS:
                raise
            log.error("Auswerfen fehlgeschlagen (%s), neuer Versuch", e)
            self._quit.wait(RETRY_S)
            return
        self._eject_pending = None
        with self._lock:
            self._ejected_at = time.monotonic()     # Blinken ab dem Moment, wo sie draußen ist
        log.info("CD ausgeworfen (%s, %.1f s)", reason, time.monotonic() - t0)


class _Output(threading.Thread):
    """Schreibt Audio aus dem RAM in pw-play. pw-play läuft nur, solange gespielt wird.

    Der Puffer von pw-play und der kleine Pipe-Puffer geben den Takt vor (blockierendes
    Schreiben). Ist der Abschnitt noch nicht gelesen, kommt Stille, damit pw-play nicht
    leerläuft und knackt."""

    def __init__(self, player: CdPlayer, sink: str | None, latency: float):
        super().__init__(name="cd-audio", daemon=True)
        self.player = player
        self.sink = sink
        self.latency = latency
        self._halt = threading.Event()
        self._proc: subprocess.Popen | None = None
        self.restarts = 0

    def _open(self):
        cmd = ["pw-play", "--raw", "--format=s16", "--rate=44100", "--channels=2",
               f"--latency={int(self.latency * 44100)}", "--media-role=Music"]
        if self.sink:
            cmd.append(f"--target={self.sink}")
        cmd.append("-")
        try:
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    bufsize=0)
        except OSError as e:
            log.error("pw-play nicht startbar: %s", e)
            return None
        try:
            import fcntl
            fcntl.fcntl(proc.stdin, getattr(fcntl, "F_SETPIPE_SZ", 1031), 4096)
        except OSError:
            pass
        return proc

    def _kill(self):
        if self._proc is None:
            return
        try:
            self._proc.stdin.close()
        except OSError:
            pass
        self._proc.terminate()
        try:
            self._proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        self._proc = None

    def run(self):
        silence = bytes(OUT_BLOCK)
        retry_at = 0.0
        while not self._halt.is_set():
            if not self.player.state.playing:
                self._kill()
                self._halt.wait(0.05)
                continue
            if self._proc is None:
                if time.monotonic() < retry_at:
                    self._halt.wait(0.05)
                    continue
                retry_at = time.monotonic() + RETRY_S
                self._proc = self._open()
                if self._proc is None:
                    continue
            block = self.player.pull(OUT_BLOCK) or silence
            try:
                self._proc.stdin.write(block)
            except (BrokenPipeError, ValueError, OSError):
                log.warning("pw-play (Musik) beendet, neuer Versuch in 1 s")
                self._kill()
                self.restarts += 1

    def stop(self):
        self._halt.set()
        if self.is_alive():
            self.join(timeout=1)
        self._kill()
