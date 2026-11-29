import dataclasses

import pytest

from ferrari import config
from ferrari.sim import NEUTRAL, Car, coast_time, full_throttle_run

DT = 0.02


@pytest.fixture
def cfg():
    return config.load().drive


def run(car, seconds, throttle=0.0, brake=0.0, steer=0.0):
    st = car.state
    for _ in range(round(seconds / DT)):
        st = car.step(DT, throttle, brake, steer)
    return st


def at_speed(cfg, kmh, gear):
    car = Car(cfg)
    car.v = kmh / 3.6
    car.gear = gear
    car.rpm = car.rpm_out = car._rpm_at(gear, car.v) if gear else cfg.idle_rpm
    return car


def test_starts_idle_in_neutral(cfg):
    st = Car(cfg).state
    assert st.gear == NEUTRAL and st.gear_label == "N"
    assert st.rpm == cfg.idle_rpm and st.speed_kmh == 0
    assert not st.stall_warning and not st.stalled


def test_neutral_revs_follow_throttle_without_moving(cfg):
    car = Car(cfg)
    st = run(car, 1.0, throttle=0.5)
    target = cfg.idle_rpm + 0.5 * (cfg.max_rpm - cfg.idle_rpm)
    assert st.rpm == pytest.approx(target, rel=0.05)
    assert st.speed_kmh == 0
    st = run(car, 2.0)
    assert st.rpm == pytest.approx(cfg.idle_rpm, rel=0.02)


def test_neutral_limiter_stutters(cfg):
    car = Car(cfg)
    rpms, cuts = [], 0
    for _ in range(100):
        st = car.step(DT, 1.0, 0.0)
        rpms.append(car.rpm)
        cuts += st.power_cut
    assert max(rpms) <= cfg.max_rpm
    assert cuts > 0 and st.limiter
    assert min(rpms[60:]) < cfg.max_rpm - 100   # fällt kurz ab, dreht wieder hoch


def test_launch_in_first_gear_does_not_stall(cfg):
    car = Car(cfg)
    assert car.shift_up()
    st = run(car, 0.5)                          # ohne Gas: schleifende Kupplung hält Leerlauf
    assert not st.stalled and car.rpm >= cfg.idle_rpm
    st = run(car, 1.0, throttle=0.3)
    assert not st.stalled and not st.stall_warning and st.speed_kmh > 5


def test_first_gear_cannot_stall_when_braking(cfg):
    car = at_speed(cfg, 50, 1)
    st = run(car, 5, brake=1.0)
    assert st.speed_kmh == 0 and not st.stalled and not st.stall_warning


def test_second_gear_from_standstill_stalls(cfg):
    car = Car(cfg)
    car.shift_up()
    car.shift_up()
    st = car.step(DT, 1.0, 0.0)
    assert st.stalled and st.rpm == 0


def test_braking_in_high_gear_warns_then_stalls(cfg):
    car = at_speed(cfg, 60, 4)
    warned = False
    for _ in range(500):
        st = car.step(DT, 0.0, 0.5)
        warned |= st.stall_warning
        if st.stalled:
            break
    assert warned and st.stalled
    assert not st.stall_warning                 # nach dem Abwürgen keine Warnung mehr


def test_first_gear_tops_out_at_limiter(cfg):
    car = Car(cfg)
    car.shift_up()
    st = run(car, 6, throttle=1.0)
    top = cfg.max_rpm * cfg.kmh_per_1000rpm[0] / 1000
    assert st.speed_kmh == pytest.approx(top, abs=1)
    assert st.limiter
    assert car.rpm <= cfg.max_rpm + 1


def test_limiter_cuts_power(cfg):
    car = at_speed(cfg, 70, 1)
    cut = False
    for _ in range(50):
        cut |= car.step(DT, 1.0, 0.0).power_cut
    assert cut


def test_full_throttle_targets(cfg):
    marks, top, shifts = full_throttle_run(cfg)
    assert 2.5 <= marks[100] <= 4.5
    assert marks[280] < 40
    assert 300 <= top <= 330
    assert [g for _, g, _ in shifts] == [2, 3, 4, 5, 6]


def test_coasting_is_slow_braking_is_fast(cfg):
    neutral = coast_time(cfg, 100, 50)
    in_gear = coast_time(cfg, 100, 50, gear=4)
    assert neutral > 15
    assert in_gear < neutral                    # Motorbremse
    car = at_speed(cfg, 100, NEUTRAL)
    st = run(car, 3.5, brake=1.0)
    assert st.speed_kmh == 0


def test_gear_range(cfg):
    car = Car(cfg)
    assert not car.shift_down()
    for g in range(1, 7):
        car.v = 30 * g / 3.6                    # passende Geschwindigkeit, sonst verweigert
        assert car.shift_up() and car.gear == g
    assert not car.shift_up() and car.gear == 6


def test_overrev_downshift_refused(cfg):
    car = at_speed(cfg, 150, 3)
    assert not car.shift_down() and car.gear == 3
    car = at_speed(cfg, 150, NEUTRAL)
    assert not car.shift_up() and car.gear == NEUTRAL
    car = at_speed(cfg, 150, 3)
    car.gear = 1
    assert car.shift_down() and car.gear == NEUTRAL   # N geht immer


def test_shift_smooths_rpm(cfg):
    car = at_speed(cfg, 100, 3)
    before = car.state.rpm
    car.shift_up()
    st = car.step(DT, 0.0, 0.0)
    assert car._rpm_at(4, car.v) < st.rpm < before


def test_skid_on_hard_braking_and_fast_steering(cfg):
    car = at_speed(cfg, 100, NEUTRAL)
    assert car.step(DT, 0.0, 1.0).skid > 0
    car = at_speed(cfg, 100, NEUTRAL)
    assert car.step(DT, 0.0, 0.3).skid == 0     # sanftes Bremsen quietscht nicht
    car = at_speed(cfg, 120, NEUTRAL)
    car.step(DT, 0.0, 0.0, steer=0.0)
    assert car.step(DT, 0.0, 0.0, steer=0.3).skid > 0
    car = at_speed(cfg, 10, NEUTRAL)            # zu langsam
    car.step(DT, 0.0, 0.0, steer=0.0)
    assert car.step(DT, 0.0, 0.0, steer=0.3).skid == 0


def test_skid_on_launch_and_fades(cfg):
    car = Car(cfg)
    car.shift_up()
    st = run(car, 0.5, throttle=1.0)
    assert st.skid > 0
    car = at_speed(cfg, 100, 4)
    assert run(car, 0.5, throttle=1.0).skid == 0


def test_nitro_boosts(cfg):
    cfg = dataclasses.replace(cfg, nitro_power=1.5)
    a, b = at_speed(cfg, 100, 3), at_speed(cfg, 100, 3)
    a.step(DT, 1.0, 0.0)
    b.step(DT, 1.0, 0.0, nitro=True)
    assert b.v > a.v


def test_stalled_engine_is_dead(cfg):
    car = Car(cfg)
    car.shift_up()
    car.shift_up()
    car.step(DT, 0.0, 0.0)
    assert car.state.stalled
    assert not car.shift_up() and not car.shift_down()
    st = run(car, 1, throttle=1.0)
    assert st.rpm == 0 and st.speed_kmh == 0
    car.reset()
    assert not car.state.stalled and car.state.rpm == cfg.idle_rpm


def test_distance(cfg):
    car = at_speed(cfg, 36, NEUTRAL)            # 10 m/s
    st = car.step(1.0, 0.0, 0.0)
    assert 9 < st.distance_m < 10
