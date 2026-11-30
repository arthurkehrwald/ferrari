from ferrari.config import FanConfig
from ferrari.fans import Fans

DT = 0.02
CFG = FanConfig(thresholds_kmh=[15, 90, 180], hysteresis_kmh=10, min_stage_s=3.0,
                stagger_s=0.4)


def run(fans, seconds, speed, enabled=True):
    out = fans.stages
    for _ in range(round(seconds / DT)):
        out = fans.update(DT, speed, enabled)
    return out


def test_off_in_standby_and_at_rest():
    f = Fans(CFG, 1)
    assert run(f, 1, None) == [0]
    assert run(f, 1, 0.0) == [0]


def test_stages_rise_with_speed():
    f = Fans(CFG, 1)
    assert run(f, 0.1, 20) == [1]
    assert run(f, 4, 100) == [2]
    assert run(f, 4, 200) == [3]


def test_jump_skips_stages():
    f = Fans(CFG, 1)
    assert run(f, DT, 250) == [3]


def test_hysteresis():
    f = Fans(CFG, 1)
    run(f, 4, 95)
    assert f.stages == [2]
    # Pendeln knapp unter der Schwelle: bleibt
    for v in (85, 95, 82, 91, 81) * 10:
        run(f, 1, v)
        assert f.stages == [2]
    assert run(f, 4, 79) == [1]
    # Wieder hoch erst ab der Schwelle selbst
    assert run(f, 4, 89) == [1]
    assert run(f, 4, 90) == [2]


def test_min_stage_delays_changes():
    f = Fans(CFG, 1)
    run(f, DT, 20)
    assert f.stages == [1]
    assert run(f, 2.9, 100) == [1]
    assert run(f, 0.12, 100) == [2]     # Wechsel bei 3,0 s
    # Auch zurück erst nach der Mindestdauer
    assert run(f, 2.8, 0) == [2]
    assert run(f, 0.2, 0) == [0]


def test_standby_and_switch_turn_off_immediately():
    f = Fans(CFG, 1)
    run(f, DT, 200)
    assert run(f, DT, None) == [0]
    run(f, DT, 200)
    assert f.stages == [3]          # nach Abschalten ohne Wartezeit wieder an
    assert run(f, DT, 200, enabled=False) == [0]
    assert run(f, DT, 200, enabled=True) == [3]


def test_restart_recomputes_level():
    f = Fans(CFG, 1)
    run(f, 4, 200)
    run(f, DT, None)
    assert f.target == 0
    assert run(f, DT, 20) == [1]


def test_stagger_between_fans():
    f = Fans(CFG, 3)
    assert f.update(DT, 100, True) == [2, 0, 0]
    assert run(f, 0.36, 100) == [2, 0, 0]
    assert run(f, 0.06, 100) == [2, 2, 0]
    assert run(f, 0.42, 100) == [2, 2, 2]
    run(f, 1, 100)
    # Auch beim Abschalten nacheinander, aber ohne Mindestdauer
    assert f.update(DT, None, True) == [0, 2, 2]
    assert run(f, 0.36, None) == [0, 2, 2]
    assert run(f, 1, None) == [0, 0, 0]


def test_single_fan_not_delayed_by_stagger():
    f = Fans(CFG, 1)
    f.update(DT, 200, True)
    assert f.update(DT, None, True) == [0]


def test_no_stagger():
    f = Fans(FanConfig([15, 90, 180], 10, 3.0, 0.0), 4)
    assert f.update(DT, 100, True) == [2, 2, 2, 2]
