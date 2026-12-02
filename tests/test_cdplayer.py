import array
import errno
import queue

import pytest

from ferrari.cdplayer import (ABSENT, BYTES_PER_S, EJECTED, EMPTY, FADE_SAMPLES, LOADING,
                              PLAYING, CdEjected, CdInserted, CdPlayer, CdState, CdTrack,
                              cd_leds, fade_in)
from ferrari.config import CdConfig
from ferrari.devices import Connected, Lost
from ferrari.devices.cdrom import (CDS_AUDIO, CDS_DISC_OK, CDS_DRIVE_NOT_READY,
                                   CDS_TRAY_OPEN, FRAME_BYTES, CdText, Track)

S = 75  # Sektoren pro Sekunde


def sector(lba: int) -> bytes:
    """Erkennbarer Inhalt eines Sektors: lba als 16-Bit-Wert, nie 0."""
    return array.array("h", [(lba % 30000) + 1] * (FRAME_BYTES // 2)).tobytes()


class FakeDrive:
    def __init__(self, tracks=None, kind=CDS_AUDIO, text=None):
        self.tracks_ = tracks or [Track(1, 0, 30 * S), Track(2, 30 * S, 40 * S),
                                  Track(3, 70 * S, 20 * S)]
        self.kind = kind
        self.text = text
        self.statuses = [CDS_DRIVE_NOT_READY, CDS_DISC_OK]  # danach bleibt der letzte
        self.bad: set[int] = set()
        self.gone = False
        self.reads: list[tuple[int, int]] = []
        self.ejects = 0
        self.stops = 0
        self.cdtext_calls = 0
        self.after_eject = CDS_TRAY_OPEN

    def _check(self):
        if self.gone:
            raise OSError(errno.ENODEV, "No such device")

    def wake(self):
        return True

    def status(self):
        self._check()
        return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    def disc_type(self):
        return self.kind

    def tracks(self):
        return list(self.tracks_)

    def read(self, lba, n, out):
        self._check()
        self.reads.append((lba, n))
        if any(lba + k in self.bad for k in range(n)):
            raise OSError(errno.EIO, "Input/output error")
        out[: n * FRAME_BYTES] = b"".join(sector(lba + k) for k in range(n))

    def cdtext(self, tracks):
        self.cdtext_calls += 1
        return self.text

    def stop(self):
        self.stops += 1

    def eject(self):
        self._check()
        self.ejects += 1
        self.statuses = [self.after_eject]

    def insert(self):
        self.statuses = [CDS_DRIVE_NOT_READY, CDS_DISC_OK]

    def close(self):
        pass


def cfg(tmp_path, **kw):
    dev = tmp_path / "sr0"
    dev.touch()
    base = dict(device=str(dev), poll_s=0.0, load_timeout_s=20, read_frames=S,
                read_retries=1, audio_latency=0.1, prev_restart_s=3.0, eject_blink_s=0.0,
                blink_hz=2.0, stop_after_read=True)
    base.update(kw)
    return CdConfig(**base)


@pytest.fixture
def drive():
    return FakeDrive()


def make(tmp_path, drive, **kw):
    events = queue.Queue()
    p = CdPlayer(cfg(tmp_path, **kw), events, None, drive_factory=lambda path: drive,
                 output=False)
    return p, events


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait())
    return out


def steps(p, n=1):
    for _ in range(n):
        p.step()


def play(tmp_path, drive, **kw):
    """Player bis zur Wiedergabe bringen."""
    p, events = make(tmp_path, drive, **kw)
    for _ in range(10):
        p.step()
        if p.state.status == PLAYING:
            break
    assert p.state.status == PLAYING
    return p, events


def pull_s(p, seconds):
    """So viele Sekunden abspielen, wie gelesen sind. Liefert die Bytes."""
    out = b""
    for _ in range(int(seconds * BYTES_PER_S // (FRAME_BYTES * 2))):
        b = p.pull(FRAME_BYTES * 2)
        if b is None:
            break
        out += b
    return out


def test_insert_loads_and_plays_track_1(tmp_path, drive):
    p, events = make(tmp_path, drive)
    p.step()                                    # verbinden, CD wird eingezogen
    assert p.state.status == LOADING
    p.step()                                    # bereit: TOC
    st = p.state
    assert st.status == PLAYING and st.track == 1 and st.tracks == 3
    evs = drain(events)
    assert Connected("cd") in evs and CdInserted(3) in evs and CdTrack(1) in evs
    assert p.pull(100) is None                  # noch nichts gelesen: Stille
    p.step()                                    # erster Block
    assert drive.reads[0] == (0, S)
    data = p.pull(FRAME_BYTES * 2)
    assert data[-FRAME_BYTES:] == sector(1)      # nach dem Einblenden unverändert


def test_reads_whole_disc_then_stops_motor_and_reads_cdtext(tmp_path, drive):
    drive.text = CdText(["Album", "Eins", "Zwei", "Drei"], ["Band", "", "", "Gast"])
    p, events = play(tmp_path, drive)
    steps(p, 200)
    d = p._disc
    assert d.complete and drive.stops == 1 and drive.cdtext_calls == 1
    st = p.state
    assert st.read_frac == 1.0 and st.performer == "Band" and st.title == "Eins"
    assert CdTrack(1, "Band", "Eins") in drain(events)
    steps(p, 5)
    assert drive.stops == 1 and drive.cdtext_calls == 1   # nur einmal


def test_cdtext_waits_until_enough_audio_is_ahead(tmp_path, drive):
    p, _ = play(tmp_path, drive)
    steps(p, 10)
    assert drive.cdtext_calls == 0              # erst 10 s gelesen
    steps(p, 15)
    assert drive.cdtext_calls == 1


def test_next_and_prev(tmp_path, drive):
    p, events = play(tmp_path, drive)
    steps(p, 100)
    drain(events)
    p.next()
    assert p.state.track == 2 and p.state.pos_s == 0
    pull_s(p, 5)
    p.prev()                                    # > 3 s im Track: an den Anfang
    assert p.state.track == 2 and p.state.pos_s == 0
    p.prev()                                    # < 3 s: vorheriger Track
    assert p.state.track == 1
    p.prev()                                    # Track 1: Anfang
    assert p.state.track == 1 and p.state.pos_s == 0
    assert [e.number for e in drain(events) if isinstance(e, CdTrack)] == [2, 1]


def test_next_on_last_track_ejects(tmp_path, drive):
    p, events = play(tmp_path, drive)
    p.next()
    p.next()
    assert p.state.track == 3
    p.next()
    p.step()
    assert drive.ejects == 1 and p.state.status == EJECTED
    assert CdEjected("end") in drain(events)


def test_end_of_disc_ejects(tmp_path, drive):
    p, events = play(tmp_path, drive)
    steps(p, 200)
    p.seek_end()
    assert p.state.track == 3
    while p.pull(FRAME_BYTES * 2) is not None:
        pass
    p.step()
    assert drive.ejects == 1 and CdEjected("end") in drain(events)


def test_jump_to_unread_track_redirects_reader(tmp_path, drive):
    p, _ = play(tmp_path, drive)
    steps(p, 3)
    p.next()
    p.next()                                    # Track 3 ab Sektor 70 s
    p.step()
    assert drive.reads[-1] == (70 * S, S)
    assert p.pull(FRAME_BYTES * 2) is not None


def test_eject_button(tmp_path, drive):
    p, events = play(tmp_path, drive)
    p.eject()
    p.step()
    assert drive.ejects == 1 and p.state.status == EJECTED
    assert CdEjected("button") in drain(events)
    p.step()                                    # Blinkzeit 0: wieder leer
    assert p.state.status == EMPTY


def test_eject_waits_for_empty_drive_before_accepting_disc(tmp_path, drive):
    drive.after_eject = CDS_DISC_OK             # Laufwerk meldet kurz noch "bereit"
    p, _ = play(tmp_path, drive)
    p.eject()
    p.step()
    steps(p, 3)
    assert p.state.status == EMPTY              # nicht gleich wieder geladen
    drive.statuses = [CDS_TRAY_OPEN]
    p.step()
    drive.insert()                              # ausgeworfene CD wieder hineingeschoben
    steps(p, 3)
    assert p.state.status == PLAYING


def test_data_disc_is_ejected(tmp_path):
    drive = FakeDrive(kind=101)
    p, events = make(tmp_path, drive)
    steps(p, 4)
    assert drive.ejects == 1 and CdEjected("unplayable") in drain(events)


def test_load_timeout_ejects(tmp_path, drive):
    drive.statuses = [CDS_DRIVE_NOT_READY]
    p, events = make(tmp_path, drive, load_timeout_s=0.0)
    steps(p, 4)
    assert drive.ejects == 1 and CdEjected("unplayable") in drain(events)


def test_read_errors_become_silence(tmp_path, drive):
    drive.bad = {10, 11}
    p, _ = play(tmp_path, drive)
    p.step()
    d = p._disc
    assert d.errors == 2 and d.complete is False and d.done[0] == 1
    assert d.data[10 * FRAME_BYTES:12 * FRAME_BYTES] == bytes(2 * FRAME_BYTES)
    assert d.data[12 * FRAME_BYTES:13 * FRAME_BYTES] == sector(12)
    assert p.state.errors == 2


def test_unreadable_track_is_skipped(tmp_path, drive):
    drive.bad = set(range(30 * S, 70 * S))      # Track 2 komplett
    p, _ = play(tmp_path, drive)
    steps(p, 200)
    assert p._disc.track_unreadable(1)
    p.next()
    assert p.state.track == 3                   # Track 2 übersprungen
    p.prev()
    p.prev()
    assert p.state.track == 1


def test_unreadable_disc_is_ejected(tmp_path):
    drive = FakeDrive(tracks=[Track(1, 0, 2 * S)])
    drive.bad = set(range(2 * S))
    p, events = play(tmp_path, drive)
    steps(p, 4)
    assert drive.ejects == 1 and CdEjected("unplayable") in drain(events)


def test_drive_unplugged_while_playing(tmp_path, drive):
    p, events = play(tmp_path, drive)
    p.step()
    drive.gone = True
    p.step()
    assert p.state.status == ABSENT
    evs = drain(events)
    assert any(isinstance(e, Lost) for e in evs) and CdEjected("lost") in evs
    drive.gone = False
    drive.insert()
    steps(p, 4)                                 # neu verbunden, CD wird wieder gespielt
    assert p.state.status == PLAYING


def test_unplug_noticed_after_disc_is_in_ram(tmp_path, drive):
    p, _ = play(tmp_path, drive)
    steps(p, 200)
    drive.gone = True
    p.step()
    assert p.state.status == ABSENT


def test_leds():
    blink, hz = 5.0, 2.0
    assert cd_leds(CdState(ABSENT), 0, blink, hz) == (False, False)
    assert cd_leds(CdState(EMPTY), 0, blink, hz) == (True, False)
    assert cd_leds(CdState(LOADING), 0, blink, hz) == (False, True)
    assert cd_leds(CdState(PLAYING), 0, blink, hz) == (False, True)
    ej = CdState(EJECTED, ejected_at=100.0)
    assert cd_leds(ej, 100.1, blink, hz) == (False, True)
    assert cd_leds(ej, 100.3, blink, hz) == (False, False)      # blinkt mit 2 Hz
    assert cd_leds(ej, 100.6, blink, hz) == (False, True)
    assert cd_leds(ej, 105.1, blink, hz) == (True, False)       # danach grün


def test_fade_in():
    block = array.array("h", [10000, -10000] * 600).tobytes()
    out, done = fade_in(block, 0)
    s = array.array("h", out)
    assert s[0] == 0 and 0 < s[200] < s[400] < 10000 and s[401] == -s[400]
    assert done == 600
    out, done = fade_in(block, done)
    assert done >= FADE_SAMPLES and array.array("h", out)[-1] == -10000


def test_state_changes_before_slow_eject(tmp_path, drive):
    p, events = play(tmp_path, drive)
    seen = []
    real = drive.eject

    def slow_eject():
        seen.append(p.state.status)             # Zustand während des Auswurfs
        real()
    drive.eject = slow_eject
    p.eject()
    p.step()
    assert seen == [EJECTED] and p.pull(100) is None
    assert CdEjected("button") in drain(events)


def test_failed_eject_is_retried(tmp_path, drive):
    p, events = play(tmp_path, drive)
    p._quit.wait = lambda t: None               # nicht warten
    calls = []
    real = drive.eject

    def flaky():
        calls.append(1)
        if len(calls) == 1:
            raise OSError(errno.EIO, "Input/output error")
        real()
    drive.eject = flaky
    p.eject()
    p.step()
    assert drive.ejects == 0 and p.state.status == EJECTED
    p.step()
    assert drive.ejects == 1
    assert [e for e in drain(events) if isinstance(e, CdEjected)] == [CdEjected("button")]
