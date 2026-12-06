import dataclasses

import pytest

from ferrari import config
from ferrari import devices as dev
from ferrari.devices.wheel import WheelState, is_pressed
from ferrari.drive import (DRIVING, STANDBY, Drive, EngineStarted, EngineStopped,
                           ControlsInStandby, Shifted, ShiftRefused, Stalled)
from ferrari.persist import Store

DT = 0.02
IDLE = WheelState()
UP, DOWN = 5, 4            # wie in config.yaml
DPAD_UP = WheelState(dpad=0)


@pytest.fixture
def cfg():
    return config.load()


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "state.json", save_delay_s=0)


@pytest.fixture
def drive(cfg, store):
    return Drive(cfg, store)


def types(events):
    return [type(e) for e in events]


def press(drive, index):
    drive.handle(dev.WheelButton(index, True))
    drive.handle(dev.WheelButton(index, False))


def ignition_switch(drive):
    drive.handle(dev.SwitchChanged("ignition", True))
    return drive.tick(DT, IDLE)


def start(drive):
    """Zündschloss und warten, bis der Motor angesprungen ist (vorher wirken die Wippen nicht)."""
    out = ignition_switch(drive)
    for _ in range(50):
        out += drive.tick(DT, IDLE)
    assert drive.car_state is not None and not drive.car_state.starting
    return out


def test_is_pressed():
    assert is_pressed(WheelState(buttons=frozenset({4})), 4)
    assert not is_pressed(WheelState(), 4)
    assert is_pressed(WheelState(dpad=7), "dpad_up")   # Diagonale zählt mit
    assert not is_pressed(WheelState(dpad=2), "dpad_up")
    assert not is_pressed(WheelState(), None)


def test_starts_in_standby(drive):
    assert drive.mode == STANDBY and drive.car_state is None


def test_ignition_switch_toggles(drive):
    assert types(ignition_switch(drive)) == [EngineStarted]
    assert drive.mode == DRIVING and drive.car_state.gear_label == "N"
    drive.handle(dev.SwitchChanged("ignition", False))  # jeder Wechsel zählt
    assert drive.tick(DT, IDLE) == [EngineStopped("ignition")]
    assert drive.mode == STANDBY


def test_dpad_ignition_triggers_once_per_press(drive):
    assert types(drive.tick(DT, DPAD_UP)) == [EngineStarted]
    assert drive.tick(DT, WheelState(dpad=7)) == []     # schräg weitergedrückt
    assert drive.tick(DT, DPAD_UP) == []
    assert drive.tick(DT, IDLE) == []
    assert types(drive.tick(DT, DPAD_UP)) == [EngineStopped]


def test_ignition_button_as_index(cfg, store):
    cfg = dataclasses.replace(cfg, wheel=dataclasses.replace(cfg.wheel, ignition_button=9))
    d = Drive(cfg, store)
    press(d, 9)
    assert types(d.tick(DT, IDLE)) == [EngineStarted]
    assert d.tick(DT, DPAD_UP) == []                    # D-Pad hat keine Funktion mehr


def test_no_ignition_button(cfg, store):
    cfg = dataclasses.replace(cfg, wheel=dataclasses.replace(cfg.wheel, ignition_button=None))
    d = Drive(cfg, store)
    assert d.tick(DT, DPAD_UP) == []
    assert d.mode == STANDBY


def test_paddles_ignored_in_standby(drive):
    press(drive, UP)
    assert drive.tick(DT, IDLE) == []


def test_paddles_ignored_while_cranking(drive):
    ignition_switch(drive)
    press(drive, UP)
    assert drive.tick(DT, IDLE) == []                   # auch kein ShiftRefused


def test_paddles_shift(drive):
    start(drive)
    press(drive, UP)
    press(drive, UP)
    press(drive, DOWN)
    assert drive.tick(DT, IDLE) == [Shifted(1), Shifted(2), Shifted(1)]
    press(drive, DOWN)
    press(drive, DOWN)                                  # unter N geht es nicht
    assert drive.tick(DT, IDLE) == [Shifted(0)]


def test_refused_downshift_is_reported(drive):
    start(drive)
    drive.car.gear = 3
    drive.car.v = drive.car.engine.speed_ms = 150 / 3.6
    press(drive, DOWN)
    assert ShiftRefused(2) in drive.tick(DT, IDLE)
    assert drive.car.gear == 3


def test_idle_timeout(drive, cfg):
    ignition_switch(drive)
    n = round(cfg.drive.idle_timeout_s / DT)
    for _ in range(n - 10):
        assert drive.tick(DT, IDLE) == []
    drive.tick(DT, WheelState(brake=0.2))               # Pedal setzt den Timer zurück
    for _ in range(n - 10):
        assert drive.tick(DT, IDLE) == []
    out = []
    for _ in range(20):
        out += drive.tick(DT, IDLE)
    assert out == [EngineStopped("idle")] and drive.mode == STANDBY


def stall(drive):
    start(drive)
    press(drive, UP)
    press(drive, UP)                                    # 2. Gang im Stand
    out = []
    for _ in range(20):                                 # Kupplung greift nach dem Schalten
        out += drive.tick(DT, IDLE)
    return out


def test_stall_counts_and_goes_to_standby(drive, store):
    store.set("stall_count", 8)
    out = stall(drive)
    assert out[-2:] == [Stalled(9), EngineStopped("stall")]
    assert drive.mode == STANDBY and store.get("stall_count") == 9
    store.flush()
    assert Store(store.path).get("stall_count") == 9    # dauerhaft gespeichert
    out = stall(drive)
    assert Stalled(10) in out and Stalled(10).milestone and not Stalled(9).milestone


def test_restart_after_stall(drive):
    stall(drive)
    ignition_switch(drive)
    st = drive.car_state
    assert not st.stalled and st.gear_label == "N" and st.starting


def test_start_failed_goes_to_standby(drive, cfg):
    drive.car.engine.advance = lambda dt: None          # Motor springt nie an
    ignition_switch(drive)
    out = []
    for _ in range(round(cfg.drive.start.timeout_s / DT) + 5):
        out += drive.tick(DT, IDLE)
    assert out == [EngineStopped("start_failed")] and drive.mode == STANDBY


def test_engine_spins_down_and_pauses_in_standby(drive):
    start(drive)
    assert not drive.car.engine.paused
    ignition_switch(drive)                              # aus
    assert drive.mode == STANDBY
    for _ in range(200):
        drive.tick(DT, IDLE)
    assert drive.car.engine.rpm == 0 and drive.car.engine.paused


def test_pedal_hint_in_standby_is_throttled(drive):
    gas = WheelState(throttle=0.5)
    assert drive.tick(DT, gas) == [ControlsInStandby()]
    assert drive.tick(DT, gas) == []                    # gehalten: kein neuer Hinweis
    drive.tick(DT, IDLE)
    assert drive.tick(DT, gas) == []                    # zu kurz danach
    for _ in range(200):
        drive.tick(DT, IDLE)
    assert drive.tick(DT, gas) == [ControlsInStandby()]


def test_steering_in_standby_gives_hint(drive):
    assert drive.tick(DT, WheelState(steer=0.3)) == []           # erste Stellung = Ruhe
    assert drive.tick(DT, WheelState(steer=0.4)) == []           # kleine Bewegung
    assert drive.tick(DT, WheelState(steer=0.5)) == [ControlsInStandby()]
    for _ in range(200):
        drive.tick(DT, WheelState(steer=0.5))
    assert drive.tick(DT, WheelState(steer=0.6)) == []           # neuer Ruhewert 0,5
    assert drive.tick(DT, WheelState(steer=-0.2)) == [ControlsInStandby()]


def test_no_hint_for_wheel_left_turned_after_driving(drive):
    start(drive)
    drive.tick(DT, WheelState(steer=0.9))
    drive.handle(dev.SwitchChanged("ignition", False))           # aus, Lenkrad eingeschlagen
    assert drive.tick(DT, WheelState(steer=0.9)) == [EngineStopped("ignition")]
    assert drive.tick(DT, WheelState(steer=0.9)) == []


def test_driving_moves_car(drive):
    start(drive)
    press(drive, UP)
    for _ in range(100):
        drive.tick(DT, WheelState(throttle=1.0))
    assert drive.car_state.speed_kmh > 30
