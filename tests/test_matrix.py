from ferrari.app import matrix_text
from ferrari.cdplayer import EMPTY, PLAYING, CdState
from ferrari.config import ScannerConfig
from ferrari.devices.matrix import to_rows
from ferrari.marquee import LOOP_GAP, Marquee, render, to_cp437
from ferrari.scanner import Scanner, _band

W = 64


def test_cp437_umlauts_and_replacements():
    assert to_cp437("Grün Straße") == "Grün Straße".encode("cp437")
    assert to_cp437("Angèle") == "Angèle".encode("cp437")
    assert to_cp437("A – B") == b"A - B"
    assert to_cp437("Ő") == b"O"          # nicht in CP437: ohne Akzent
    assert to_cp437("日") == b"?"


def test_render_is_proportional():
    i, w = render("i"), render("W")
    assert 0 < len(i) < len(w)
    assert len(render("ii")) == 2 * len(i) + 1     # eine Spalte Abstand
    assert render(" ") == bytes(3)


def test_short_text_is_centered_and_static():
    m = Marquee(W, 20, 1.5)
    f1 = m.frame("Track 3", 0.0)
    assert len(f1) == W and f1 == m.frame("Track 3", 10.0)
    cols = render("Track 3")
    left = f1.index(cols[0])
    assert abs(left - (W - len(cols) - left)) <= 1


def test_long_text_pauses_then_scrolls_and_restarts_on_new_text():
    m = Marquee(W, 20, 1.5)
    text = "Dua Lipa, Angèle - Fever"
    cols = render(text)
    assert len(cols) > W
    assert m.frame(text, 0.0) == cols[:W]
    assert m.frame(text, 1.4) == cols[:W]          # Pause am Anfang
    assert m.frame(text, 2.0) == cols[10:10 + W]   # 0,5 s * 20 px/s
    loop = 1.5 + (len(cols) + LOOP_GAP) / 20
    assert m.frame(text, loop + 0.1) == cols[:W]   # nächster Durchlauf beginnt mit Pause
    assert m.frame("Track 1", 3.0) != cols[:W]
    assert m.frame(text, 50.0) == cols[:W]         # neuer Text beginnt von vorn


def scanner(**kw):
    c = dict(width_px=4, tail_px=16, speed_px_s=50, end_pause_s=0.1)
    c.update(kw)
    return Scanner(W, ScannerConfig(**c))


def run(s, until, t=0.0, dt=0.02):
    """Wie die Hauptschleife mit 50 Hz. Liefert (letztes Bild, Zeit)."""
    f = s.frame(t)
    while t < until - 1e-9:
        t += dt
        f = s.frame(t)
    return f, t


def test_scanner_head_and_tail():
    s = scanner()
    f, _ = run(s, 0.6)                              # Kopf bei 30 px nach rechts
    head = [x for x, c in enumerate(f) if c == 0xFF]
    assert head == list(range(30, 34))
    assert f[29] == _band(6) and f[20] in (_band(4), _band(2))
    assert f[40] == 0                               # vor dem Kopf nichts
    assert f[5] == 0                                # Schweif ist abgeklungen


def test_scanner_bounces_and_tail_follows():
    s = scanner(end_pause_s=0.0)
    t = 0.0
    s.frame(t)
    seen_right = False
    while t < 2.5:
        t += 0.02
        f = s.frame(t)
        if f[W - 1] == 0xFF:
            seen_right = True
    assert seen_right and s.dir == 1               # hin und zurück: 2 x 60 px bei 50 px/s
    f, _ = run(s, t + 0.2, t)
    head = [x for x, c in enumerate(f) if c == 0xFF]
    assert head and f[head[0] - 1] != 0            # Schweif hinter dem Kopf (links)


def test_scanner_tail_rows_shrink():
    s = scanner()
    f, _ = run(s, 0.6)
    heights = [bin(c).count("1") for c in f[14:34]]
    lit = [h for h in heights if h]
    assert lit == sorted(lit) and lit[0] == 2 and lit[-1] == 8   # nach hinten niedriger
    assert 0 in heights[:heights.index(lit[0]) + 4]               # Ende lückenhaft


def test_to_rows():
    frame = bytearray(W)
    frame[0] = 0x01                                 # oben links
    frame[9] = 0x80                                 # unten, Spalte 9
    rows = to_rows(bytes(frame), W)
    assert len(rows) == 64
    assert rows[0] == 0x80 and rows[7 * 8 + 1] == 0x40


def test_matrix_text():
    assert matrix_text(CdState(EMPTY)) is None
    assert matrix_text(CdState(PLAYING, track=3)) == "Track 3"
    assert matrix_text(CdState(PLAYING, track=3, performer="Papooz",
                               title="Theatrical State of Mind")) \
        == "Papooz - Theatrical State of Mind"
    assert matrix_text(CdState(PLAYING, track=1, title="Moon")) == "Moon"
