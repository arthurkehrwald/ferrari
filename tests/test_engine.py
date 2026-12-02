"""Steuerlogik mit dem echten engine-sim (offline über es_simulate, ohne Ton).

Übersprungen, wenn libenginesim.so nicht gebaut ist (tools/build_engine.sh). Dauert einige
Sekunden, weil engine-sim die Physik mit 8000 Schritten pro Sekunde rechnet.
"""
import pytest

from ferrari import config
from ferrari.engine import EngineSimEngine, build_script
from ferrari.sim import RUNNING, Car

engine_sim = pytest.importorskip("engine_sim")
try:
    engine_sim._find_library()
except FileNotFoundError:
    pytest.skip("libenginesim.so nicht gebaut", allow_module_level=True)

DT = 0.02


@pytest.fixture(scope="module")
def cfg():
    return config.load().drive


@pytest.fixture
def car(cfg):
    eng = EngineSimEngine(cfg, realtime=False)
    yield Car(cfg, eng)
    eng.close()


def run(car, seconds, throttle=0.0, brake=0.0):
    st = car.state
    for _ in range(round(seconds / DT)):
        st = car.step(DT, throttle, brake)
    return st


def start(car, cfg):
    car.start()
    run(car, cfg.start.timeout_s)
    assert car.phase == RUNNING, "Motor ist nicht angesprungen"


def test_script_uses_config(cfg):
    s = build_script(cfg)
    assert f"{cfg.engine.node}()" in s and s.count(".add_gear(") == len(cfg.gear_ratios)


def test_starts_and_idles(car, cfg):
    start(car, cfg)
    st = run(car, 2.0)
    assert cfg.idle_rpm * 0.9 < st.rpm < cfg.idle_rpm * 1.2
    assert st.speed_kmh < 0.01


def test_launch_first_gear_and_limiter(car, cfg):
    start(car, cfg)
    car.shift_up()
    st = run(car, 2.0, throttle=1.0)
    assert not st.stalled and st.speed_kmh > 30
    st = run(car, 4.0, throttle=1.0)
    assert st.limiter and 70 < st.speed_kmh < 85


def test_second_gear_from_standstill_stalls(car, cfg):
    start(car, cfg)
    car.shift_up()
    car.shift_up()
    st = run(car, 1.0, throttle=0.2)
    assert st.stalled and not car.engine.ignition


def test_stop_spins_down_and_brakes(car, cfg):
    start(car, cfg)
    car.shift_up()
    run(car, 2.0, throttle=1.0)
    car.stop()
    st = run(car, 6.0)
    assert st.rpm < 1 and st.speed_kmh < 0.1
