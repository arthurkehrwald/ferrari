import datetime as dt
import random
from pathlib import Path

import pytest

from ferrari.config import StandbyTvConfig
from ferrari.tv.catalog import Catalog, ProgramItem, Video
from ferrari.tv.channel import (CARD_DONE, CARD_NEXT, SCREENSAVER, STATIC, VIDEO, Channel,
                                Slot)

CFG = StandbyTvConfig(static_s=0.5, card_s=2.0, screensaver_image=None,
                      screensaver_height_mm=20, screensaver_speed_mm_s=10)
DT = 0.1
T0 = dt.datetime(2026, 12, 6, 12, 0, 0)


class FakePlayer:
    """Video mit fester Länge, spielt nur nach start()."""

    def __init__(self, video, start_s, log):
        self.video, self.start_s, self.clock = video, start_s, start_s
        self.playing = self.closed = False
        self.error = "kaputt" if "broken" in video.file.name else None
        self.length = 3.0
        log.append(self)

    def start(self):
        self.playing = True

    def update(self, dt_s):
        if self.playing:
            self.clock += dt_s

    position = property(lambda self: self.clock)
    failed = property(lambda self: self.error is not None)
    finished = property(lambda self: self.clock >= self.length - 1e-9)

    def close(self):
        self.closed = True


def video(name, tags=("t",), vid=None, **flags):
    return Video(Path(f"/v/{name}.mp4"), name.upper(), None, tags, vid or name, **flags)


VIDS = [video("a"), video("b"), video("c")]


def catalog(program, videos=VIDS):
    return Catalog(videos, program, 1)


def at_noon(tags=None, ids=None):
    return ProgramItem(0, 6 * 3600, None, tags, ids)


class Run:
    def __init__(self, cat, seed=1):
        self.players = []
        self.ch = Channel(cat, CFG, lambda v, s: FakePlayer(v, s, self.players),
                          random.Random(seed))
        self.wall = T0
        self.trace = []

    def step(self, n=1):
        for _ in range(n):
            self.ch.update(DT, self.wall)
            self.wall += dt.timedelta(seconds=DT)
            st = (self.ch.phase, self.ch.video.title if self.ch.video else None)
            if not self.trace or self.trace[-1] != st:
                self.trace.append(st)

    def until(self, phase, video=None, limit=500):
        for _ in range(limit):
            self.step()
            if self.ch.phase == phase and (video is None or self.ch.video.title == video):
                return
        raise AssertionError(f"{phase} nicht erreicht: {self.trace}")


def test_sequence_with_cards_and_static():
    r = Run(catalog([at_noon(ids=("a", "b"))]))
    r.step(160)
    assert r.trace[:9] == [
        (STATIC, None), (CARD_NEXT, "A"), (VIDEO, "A"), (CARD_DONE, "A"),
        (STATIC, "A"), (CARD_NEXT, "B"), (VIDEO, "B"), (CARD_DONE, "B"), (STATIC, "B")]


def test_timing():
    r = Run(catalog([at_noon(ids=("a",))]))
    r.step(5)                               # 0,5 s Störbild
    assert r.ch.phase == CARD_NEXT
    r.step(20)                              # 2 s Karte
    assert r.ch.phase == VIDEO
    r.step(30)                              # 3 s Video
    assert r.ch.phase == CARD_DONE


def test_player_prebuffers_during_card_and_closes_after():
    r = Run(catalog([at_noon(ids=("a",))]))
    r.until(CARD_NEXT)
    p = r.players[0]
    assert not p.playing
    r.until(VIDEO)
    assert p.playing
    r.until(CARD_DONE)
    assert p.closed and r.ch.player is None


def test_id_list_loops_in_order():
    r = Run(catalog([at_noon(ids=("c", "a"))]))
    r.step(400)
    order = [v for ph, v in r.trace if ph == VIDEO]
    assert order[:5] == ["C", "A", "C", "A", "C"]


@pytest.mark.parametrize("seed", range(20))
def test_shuffle_plays_all_and_never_repeats_at_boundary(seed):
    slot = Slot(at_noon(tags=("t",)), VIDS, random.Random(seed))
    seq = [slot.next().title for _ in range(30)]
    for i in range(0, 30, 3):
        assert sorted(seq[i:i + 3]) == ["A", "B", "C"]
    assert all(a != b for a, b in zip(seq, seq[1:]))


def test_pause_item_shows_screensaver():
    r = Run(catalog([ProgramItem(0, 0, pause=True)]))
    r.step(10)
    assert r.ch.phase == SCREENSAVER and r.players == []


def test_no_catalog_shows_screensaver():
    r = Run(None)
    r.step(10)
    assert r.ch.phase == SCREENSAVER


def test_resume_continues_video_at_position():
    r = Run(catalog([at_noon(ids=("a", "b"))]))
    r.until(VIDEO, "A")
    r.step(12)                              # 1,2 s gespielt
    first = r.players[-1]
    r.ch.pause()
    assert first.closed
    r.wall += dt.timedelta(minutes=10)      # Fahrt, Programm läuft weiter
    r.ch.resume(r.wall)
    assert r.ch.phase == STATIC
    r.until(VIDEO, "A")
    p = r.players[-1]
    assert p is not first and p.start_s == pytest.approx(1.2) and p.playing
    assert (CARD_NEXT, "A") not in r.trace[r.trace.index((VIDEO, "A")) + 1:]


def test_paused_channel_does_not_advance():
    r = Run(catalog([at_noon(ids=("a",))]))
    r.until(VIDEO)
    r.ch.pause()
    phase = r.ch.phase
    r.step(100)
    assert r.ch.phase == phase


def test_resume_repeats_card():
    r = Run(catalog([at_noon(ids=("a", "b"))]))
    r.until(CARD_DONE, "A")
    r.ch.pause()
    r.ch.resume(r.wall)
    r.until(CARD_DONE, "A")
    r.until(CARD_NEXT, "B")


def test_new_item_starts_immediately_during_video():
    prog = [ProgramItem(0, 6 * 3600, ids=("a",)), ProgramItem(1, 12 * 3600 + 5, ids=("b",))]
    r = Run(catalog(prog))
    r.wall = T0                             # 12:00:00, Punkt 0
    r.until(VIDEO, "A")
    r.wall = T0 + dt.timedelta(seconds=5)   # Punkt 1 beginnt
    r.step(12)
    assert r.ch.item.index == 1
    assert r.players[0].closed
    r.until(VIDEO, "B")


def test_new_item_while_driving():
    prog = [ProgramItem(0, 6 * 3600, ids=("a",)), ProgramItem(1, 13 * 3600, pause=True)]
    r = Run(catalog(prog))
    r.until(VIDEO, "A")
    r.ch.pause()
    r.wall = T0 + dt.timedelta(hours=2)
    r.ch.resume(r.wall)
    r.step(10)
    assert r.ch.item.index == 1 and r.ch.phase == SCREENSAVER


def test_broken_video_is_skipped():
    vids = [video("a"), video("broken"), video("c")]
    r = Run(catalog([at_noon(ids=("broken", "c"))], vids))
    r.until(VIDEO, "C")
    assert (VIDEO, "BROKEN") not in r.trace


def test_all_broken_falls_back_to_screensaver():
    vids = [video("broken")]
    r = Run(catalog([at_noon(ids=("broken",))], vids))
    r.step(50)
    assert r.ch.phase == SCREENSAVER


def test_cards_and_static_can_be_switched_off_per_video():
    vids = [video("a", es_folgt=False), video("b", das_war=False, rauschen=False),
            video("c", rauschen=False, es_folgt=False, das_war=False)]
    r = Run(catalog([at_noon(ids=["a", "b", "c", "a"])], vids))
    r.until(VIDEO, "A")
    r.until(VIDEO, "C")
    r.until(VIDEO, "A")
    phases = [t for t in r.trace]
    assert phases[:2] == [(STATIC, None), (VIDEO, "A")]          # A ohne "Es folgt"
    i = phases.index((VIDEO, "A"))
    # A: "Das war", B ohne Störbild mit "Es folgt", ohne "Das war", C nahtlos, A mit Störbild
    assert phases[i:] == [(VIDEO, "A"), (CARD_DONE, "A"), (CARD_NEXT, "B"), (VIDEO, "B"),
                          (VIDEO, "C"), (STATIC, "C"), (VIDEO, "A")]


def test_pause_during_static_keeps_chosen_video():
    vids = [video("a", es_folgt=False), video("b")]
    r = Run(catalog([at_noon(ids=["a", "b"])], vids))
    r.until(CARD_DONE, "A")
    r.until(STATIC)
    r.ch.pause()
    r.ch.resume(r.wall)
    r.until(CARD_NEXT)
    assert r.ch.video.title == "B"
