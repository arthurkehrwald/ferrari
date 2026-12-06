"""Fernseher offscreen zeichnen (SDL_VIDEODRIVER=dummy): alle Szenen ohne Fehler, Layout
wie in der Referenz."""
import datetime as dt
import os

import pytest

os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
pygame = pytest.importorskip("pygame")

from ferrari import config  # noqa: E402
from ferrari.drive import ControlsInStandby, Stalled  # noqa: E402
from ferrari.tv import DRIVE, STALL, STANDBY, Tv, TvInput  # noqa: E402
from ferrari.tv import layout as L  # noqa: E402

WALL = dt.datetime(2026, 12, 6, 12)


@pytest.fixture(scope="module")
def cfg():
    pygame.display.init()
    c = config.load()
    pygame.display.set_mode(c.tv.mode)
    return c


@pytest.fixture
def tv(cfg):
    t = Tv(cfg, catalog=None)
    yield t
    t.close()


@pytest.fixture
def surf(cfg):
    return pygame.Surface(cfg.tv.mode)


def inp(t=0.0, **kw):
    return TvInput(now=t, wall=WALL + dt.timedelta(seconds=t), **kw)


def lit(surf, rect) -> int:
    """Helle Pixel in einem Rechteck."""
    sub = surf.subsurface(rect.clip(surf.get_rect()))
    return sum(1 for x in range(0, sub.get_width(), 2) for y in range(0, sub.get_height(), 2)
               if sub.get_at((x, y))[0] > 128)


def test_scenes(tv, surf):
    tv.update(0.02, inp())
    assert tv.scene == STANDBY
    tv.update(0.02, inp(0.02, driving=True, speed_kmh=50))
    assert tv.scene == DRIVE and tv.channel.paused
    tv.handle(Stalled(10))
    tv.update(0.02, inp(0.04))
    assert tv.scene == STALL and tv.stall.confetti
    for i in range(int(tv.stall.duration / 0.02) + 2):
        tv.update(0.02, inp(0.06 + i * 0.02))
        tv.draw(surf, 0.06 + i * 0.02)
    assert tv.scene == STANDBY and not tv.channel.paused


@pytest.mark.parametrize("kw", [
    dict(speed_kmh=0, gear=0), dict(speed_kmh=98, gear=4, rpm=3000, fan_stage=2),
    dict(speed_kmh=999, gear=6, rpm=9999, fan_stage=3), dict(speed_kmh=70, stall_warning=True),
    dict(speed_kmh=70, limiter=True, steer=-1), dict(speed_kmh=225), dict(speed_kmh=265),
    dict(speed_kmh=400)])
def test_drive_draws(tv, surf, kw):
    for i in range(10):
        tv.update(0.02, inp(i * 0.02, driving=True, **kw))
    tv.draw(surf, 0.1)


def test_speed_fits_reference_box(tv, surf):
    sc = tv.screen
    img = tv.assets.text("mono", "888", sc.ref_mm(L.SPEED[3]), cap_char="0")
    ink = img.surface.get_bounding_rect()
    assert ink.width / sc.sx / sc.k == pytest.approx(L.SPEED[2], rel=0.05)   # 49,2 mm
    assert ink.height / sc.sy / sc.k == pytest.approx(L.SPEED[3], rel=0.05)  # 23,9 mm


def test_rpm_segments(tv):
    d = tv.dashboard
    assert d.segments_on(0) == 0
    assert d.segments_on(1) == 1
    assert d.segments_on(d.max_rpm) == 14
    assert d.segments_on(d.max_rpm * 2) == 14


def test_warning_hides_values_and_blinks(tv, surf):
    sc = tv.screen
    speed_box = sc.ref_rect(*L.SPEED)
    arrow = sc.ref_rect(*L.ARROW)
    tv.update(0.02, inp(driving=True, speed_kmh=88, gear=6, stall_warning=True))
    tv.draw(surf, 0.0)                       # Blinkphase an
    on = lit(surf, arrow)
    tv.draw(surf, 0.5 / tv.cfg.blink_hz)     # aus
    off = lit(surf, arrow)
    assert on > 50 and off < on / 5
    tv.update(0.02, inp(driving=True, speed_kmh=88, gear=6))
    tv.draw(surf, 0.0)
    assert lit(surf, speed_box) > 50


def test_memento_gradient(tv):
    import numpy as np
    s, y = tv.dashboard.memento_surface()
    a = pygame.surfarray.array_alpha(s)
    rows = a.max(axis=0)
    ink = np.nonzero(rows)[0]
    top, bottom = rows[ink[0]:ink[0] + 5].max(), rows[ink[-1] - 5:ink[-1]].max()
    want_top, want_bottom = tv.cfg.dashboard.memento_alpha
    assert bottom == pytest.approx(want_bottom * 255, abs=15)
    assert top == pytest.approx(want_top * 255, abs=0.15 * 255)   # Text beginnt unter dem Rand


def test_hint_only_in_standby(tv, surf):
    tv.update(0.02, inp())
    tv.handle(ControlsInStandby())
    tv.update(0.02, inp(0.02))
    assert tv._hint_left > 0
    tv.draw(surf, 0.02)
    tv.update(0.02, inp(0.04, driving=True))
    assert tv._hint_left == 0


def test_screensaver_stays_inside(tv, surf):
    ss = tv.screens.screensaver
    for _ in range(3000):
        ss.update(0.05)
        assert -1e-6 <= ss.x <= tv.screen.mm_w - ss.w_mm + 1e-6
        assert -1e-6 <= ss.y <= tv.screen.mm_h - ss.h_mm + 1e-6
    ss.draw(surf)


def test_cards_and_static(tv, surf):
    from pathlib import Path

    from ferrari.tv.catalog import Video
    v = Video(Path("x.mp4"), "Ein ziemlich langer Titel für eine kleine Röhre, ehrlich",
              "Jemand mit Namen")
    tv.screens.draw_card(surf, False, v)
    tv.screens.draw_card(surf, True, Video(Path("y.mp4"), "Kurz"))
    tv.screens.draw_static(surf)


def test_memento_enters_from_right_first_letter_first(tv, cfg):
    from ferrari.tv.dashboard import DriveView
    d = tv.dashboard
    d.update(0.02, DriveView(speed_kmh=100))
    assert d.scroll_mm == 0
    d.update(0.5, DriveView(speed_kmh=300))           # 30 mm hereingelaufen
    s = pygame.Surface(cfg.tv.mode, pygame.SRCALPHA)
    d._draw_memento(s, 1.0)
    w = s.get_width()
    ink = s.get_bounding_rect()
    assert ink.width > 0 and ink.left > w // 2         # nur rechts, links noch leer
    d.update(0.02, DriveView(speed_kmh=200))           # unsichtbar: wieder von vorn
    assert d.scroll_mm == 0


def test_video_frame_held_until_next_video_has_one(tv, surf):
    class P:
        def __init__(self, f):
            self.f = f

        def frame(self):
            return self.f
    img = pygame.Surface((64, 48), depth=8)
    img.set_palette([(i, i, i) for i in range(256)])
    img.fill(200)
    tv.screens.draw_video(surf, P(img))
    c = tv.screen.visible.center
    assert surf.get_at(c)[0] == 200
    tv.screens.draw_video(surf, P(None))            # neues Video, noch kein Bild
    assert surf.get_at(c)[0] == 200
    tv.screens.draw_static(surf)
    tv.screens.draw_video(surf, P(None))            # nach dem Störbild: schwarz
    assert surf.get_at(c)[0] == 0
