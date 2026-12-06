from ferrari.config import TunnelConfig
from ferrari.tv.tunnel import Tunnel

CFG = TunnelConfig(start_mm=30, count=5, rate=1.0, line_mm=(1.0, 3.0), grey=(0.2, 1.0),
                   steer_mm=10, tilt_deg=8)


def make():
    return Tunnel(CFG, 120, 100)


def test_standing_still_does_not_move():
    t = make()
    before = t.rects()
    for _ in range(50):
        t.update(0.02, 0, 0)
    assert t.rects() == before


def test_speed_scales_movement():
    a, b = make(), make()
    a.update(0.1, 50, 0)
    b.update(0.1, 100, 0)
    assert b.phase == 2 * a.phase
    c = make()
    c.update(1.0, 100, 0)                       # rate: ein Durchlauf pro Sekunde bei 100
    assert c.phase < 1e-9 or c.phase > 1 - 1e-9


def test_rects_between_start_and_edge_inner_first():
    t = make()
    t.update(0.37, 100, 0)
    rs = t.rects()
    assert len(rs) == 5
    assert [r.t for r in rs] == sorted(r.t for r in rs)
    for r in rs:
        inset = r.x
        assert -(3.0 + 1.0) - 1e-6 <= inset <= 30 + 1e-6    # höchstens Linie + Rand draußen
        assert abs(r.x - (120 - r.w - r.x)) < 1e-9      # mittig ohne Lenken
    # außen dicker und heller
    assert rs[-1].line_mm > rs[0].line_mm


def test_new_rect_fades_in():
    t = make()
    r = min(t.rects(), key=lambda r: r.t)
    assert r.t == 0 and r.grey == 0


def test_steering_shifts_inner_more():
    t = make()
    t.update(0.37, 100, 0)
    for _ in range(100):
        t.update(0.02, 0, 1.0)
    rs = t.rects()
    shifts = [r.x - (120 - r.w) / 2 for r in rs]
    assert all(s > 0 for s in shifts[:-1])
    assert shifts == sorted(shifts, reverse=True)
    assert shifts[0] <= 10 + 1e-9


def test_outer_rect_leaves_picture_completely():
    """Erst wenn die Linie (innen am Rand gezeichnet) ganz draußen ist, beginnt es neu."""
    t = make()
    last = None
    for _ in range(2000):
        t.update(0.001, 100, 0)
        r = max(t.rects(), key=lambda r: r.t)
        if last is not None and r.x > last.x + 5:            # neu eingesetzt
            assert last.x + max(t.cfg.line_mm) <= 0 + 1e-6    # links ganz draußen
            assert last.y + max(t.cfg.line_mm) <= 0 + 1e-6    # oben ganz draußen
            return
        last = r
    raise AssertionError("kein Durchlauf")


def test_steer_moves_outer_rects_too():
    t = make()
    for _ in range(50):
        t.update(0.02, 0, 1.0)
    outer = [r for r in t.rects() if 0.5 < r.t < 0.95]
    assert outer and all(r.x - (120 - r.w - r.x) > 0 for r in outer)


def test_tilt_with_steering():
    t = make()
    assert all(r.angle_deg == 0 for r in t.rects())
    for _ in range(50):
        t.update(0.02, 0, 1.0)
    rs = t.rects()
    assert all(r.angle_deg > 0 for r in rs if r.t < 0.99)
    assert rs[0].angle_deg >= rs[-1].angle_deg              # innen stärker
    assert rs[0].angle_deg <= 8 + 1e-9


def test_corners_rotate_counterclockwise():
    from ferrari.tv.tunnel import TunnelRect
    r = TunnelRect(0, 0, 20, 10, 1, 1, 0, 90)
    tl, tr, br, bl = r.corners()
    # 90° gegen den Uhrzeigersinn: die obere Kante zeigt nach links
    assert tl[0] < bl[0] and abs(tl[0] - tr[0]) < 1e-9
    assert r.corners(2)[1] != tr
