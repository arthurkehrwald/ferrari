"""Steuerlogik in sim.Car gegen das Ersatzmodell (schnell, ohne libenginesim.so).
Dieselben Abläufe mit engine-sim selbst: test_engine.py."""
import dataclasses

import pytest

from ferrari import config
from ferrari.sim import CRANKING, NEUTRAL, OFF, RUNNING, Car
from ferrari.simple_engine import SimpleEngine

DT = 0.02


@pytest.fixture
def cfg():
    return config.load().drive


def make(cfg):
    return Car(cfg, SimpleEngine(cfg))


def run(car, seconds, throttle=0.0, brake=0.0, steer=0.0):
    st = car.state
    for _ in range(round(seconds / DT)):
        st = car.step(DT, throttle, brake, steer)
    return st


def started(cfg):
    car = make(cfg)
    car.start()
    run(car, 1.0)
    assert car.phase == RUNNING
    return car


def at_speed(cfg, kmh, gear):
    """Läuft im Gang bei kmh (Kupplung geschlossen)."""
    car = started(cfg)
    car.engine.speed_ms = car.v = kmh / 3.6
    car.gear = gear
    car.step(DT, 0.3, 0.0)
    return car


def test_off_until_started(cfg):
    car = make(cfg)
    st = run(car, 0.5, throttle=1.0)
    assert car.phase == OFF and st.rpm == 0 and st.speed_kmh == 0
    assert not car.engine.ignition


def test_start_cranks_then_runs_in_neutral(cfg):
    car = make(cfg)
    car.start()
    st = car.step(DT, 0.0, 0.0)
    assert st.starting and car.engine.starter and car.engine.ignition
    assert car.engine.throttle == cfg.start.throttle
    assert not car.shift_up()                           # beim Anlassen kein Gang
    st = run(car, 1.0)
    assert car.phase == RUNNING and not st.starting and not car.engine.starter
    assert st.gear == NEUTRAL and st.rpm > cfg.stall_rpm


def test_starter_runs_at_least_min_crank(cfg):
    cfg = dataclasses.replace(cfg, start=dataclasses.replace(cfg.start, min_crank_s=0.8))
    car = make(cfg)
    car.start()
    run(car, 0.7)
    assert car.phase == CRANKING                        # Motor läuft schon, Anlasser noch
    run(car, 0.2)
    assert car.phase == RUNNING


def test_start_fails_after_timeout(cfg):
    car = make(cfg)
    car.engine.advance = lambda dt: None                # Motor springt nie an
    car.start()
    run(car, cfg.start.timeout_s + 0.1)
    assert car.start_failed and car.phase == OFF and not car.engine.starter


def test_neutral_revs_follow_throttle_without_moving(cfg):
    car = started(cfg)
    st = run(car, 1.0, throttle=0.5)
    assert st.rpm > 3000 and st.speed_kmh == 0
    st = run(car, 3.0)
    assert st.rpm < 1500


def test_launch_in_first_without_stalling(cfg):
    car = started(cfg)
    assert car.shift_up()
    st = run(car, 1.0)                                  # Leerlauf im Gang: Kupplung offen
    assert not st.stalled and st.clutch < 0.5 and st.speed_kmh < 1
    st = run(car, 3.0, throttle=1.0)
    assert not st.stalled and st.speed_kmh > 40 and st.clutch == 1.0


def test_second_gear_from_standstill_stalls(cfg):
    car = started(cfg)
    car.shift_up()
    car.shift_up()
    st = run(car, cfg.shift_time_s + 0.1, throttle=0.3)
    assert st.stalled and car.phase == OFF and not car.engine.ignition


def test_braking_in_gear_warns_then_stalls(cfg):
    car = at_speed(cfg, 120, 4)
    warned = False
    for _ in range(500):
        st = car.step(DT, 0.0, 0.6)
        warned |= st.stall_warning
        if st.stalled:
            break
    assert warned and st.stalled


def test_braking_in_first_does_not_stall(cfg):
    car = at_speed(cfg, 40, 1)
    st = run(car, 5.0, brake=0.6)
    assert st.speed_kmh < 1 and not st.stalled and car.phase == RUNNING


def test_upshift_cuts_throttle_and_opens_clutch(cfg):
    car = at_speed(cfg, 60, 2)
    assert car.shift_up()
    st = car.step(DT, 1.0, 0.0)
    assert car.engine.throttle == 0 and st.clutch == 0 and st.gear == 3
    st = run(car, cfg.shift_time_s, throttle=1.0)
    assert car.engine.throttle == 1.0 and st.clutch == 1.0


def test_downshift_blips_throttle(cfg):
    car = at_speed(cfg, 100, 4)
    assert car.shift_down()
    car.step(DT, 0.0, 0.0)
    assert car.engine.throttle == cfg.shift_blip and car.engine.clutch == 0
    run(car, cfg.shift_time_s)
    assert car.engine.throttle == 0 and car.engine.clutch == 1.0


def test_downshift_over_max_rpm_refused(cfg):
    car = at_speed(cfg, 150, 3)
    assert not car.shift_down()
    assert car.gear == 3


def test_shift_range_limited(cfg):
    car = started(cfg)
    assert not car.shift_down()
    for _ in range(10):
        car.shift_up()
        car.shift_left = 0
    assert car.gear == len(cfg.gear_ratios)


def test_limiter_warning_held(cfg):
    car = started(cfg)
    car.shift_up()
    st = run(car, 5.0, throttle=1.0)                    # 1. Gang ausdrehen
    assert st.limiter and st.rpm >= cfg.max_rpm
    st = run(car, cfg.limiter_hold_s / 2, brake=1.0)
    assert st.limiter                                   # bleibt kurz stehen
    st = run(car, cfg.limiter_hold_s)
    assert not st.limiter


def test_no_upshift_prompt_in_top_gear_or_neutral(cfg):
    top = len(cfg.gear_ratios)
    car = at_speed(cfg, cfg.kmh_per_1000rpm(top) * cfg.max_rpm / 1000 + 2, top)
    st = run(car, 1.0, throttle=1.0)
    assert st.rpm >= cfg.max_rpm and not st.limiter
    car = started(cfg)
    st = run(car, 2.0, throttle=1.0)                    # Hochdrehen in N
    assert st.rpm >= cfg.max_rpm and not st.limiter


def test_stop_spins_down_brakes_and_pauses(cfg):
    car = at_speed(cfg, 50, 2)
    car.stop()
    assert car.phase == OFF and car.gear == NEUTRAL and car.engine.brake == 1.0
    st = run(car, 10.0)
    assert st.rpm == 0 and st.speed_kmh == 0 and car.engine.paused
    car.start()
    assert not car.engine.paused


def test_skid_on_hard_braking_and_fast_steering(cfg):
    car = at_speed(cfg, 120, 4)
    assert car.state.skid == 0
    st = run(car, 0.2, brake=1.0)
    assert st.skid > 0
    car = at_speed(cfg, 120, 4)
    st = car.step(DT, 0.3, 0.0, -1.0)
    st = car.step(DT, 0.3, 0.0, 1.0)                    # Vollausschlag in 20 ms
    assert st.skid == 1.0
    st = run(car, 0.3, throttle=0.3, steer=1.0)
    assert st.skid == 0                                 # klingt ab


def test_drift_holds_until_straightening(cfg):
    car = at_speed(cfg, 120, 4)
    car.step(DT, 0.5, 0.0, 0.0)
    car.step(DT, 0.5, 0.0, 0.8)                         # abrupt eingelenkt
    st = run(car, 2.0, throttle=0.5, steer=0.8)         # gehalten
    assert st.skid == 1.0
    st = run(car, 1.0, throttle=0.5, steer=0.7)         # etwas zurück: driftet weiter
    assert st.skid == 1.0
    st = run(car, 0.5, throttle=0.5, steer=0.3)         # eingeschwenkt
    assert st.skid == 0


def test_slow_steering_does_not_drift(cfg):
    car = at_speed(cfg, 120, 4)
    for i in range(50):                                 # 1 s bis 0.8
        st = car.step(DT, 0.5, 0.0, 0.8 * i / 49)
        assert st.skid == 0
    st = run(car, 1.0, throttle=0.5, steer=0.8)
    assert st.skid == 0


def test_drift_ends_when_slow(cfg):
    car = at_speed(cfg, 60, 3)
    car.step(DT, 0.0, 0.0, 0.0)
    car.step(DT, 0.0, 0.0, -1.0)
    assert car.state.skid == 1.0
    st = run(car, 10.0, brake=0.3, steer=-1.0)
    assert st.speed_kmh < cfg.skid.min_kmh and st.skid == 0


def test_distance(cfg):
    car = at_speed(cfg, 72, 3)
    d0 = car.state.distance_m
    st = run(car, 1.0, throttle=0.4)
    assert 15 < st.distance_m - d0 < 25
