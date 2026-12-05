import copy

import pytest
import yaml

from ferrari import config


@pytest.fixture
def raw():
    return yaml.safe_load(config.DEFAULT_PATH.read_text())


def parse(raw):
    return config._parse(raw)


def test_default_config_is_valid():
    cfg = config.load()
    assert cfg.pico.buttons["next"] == 1
    assert cfg.pico.outputs["cd_green"] == 0 and cfg.pico.outputs["cd_red"] == 3
    assert cfg.pico.encoders["music_volume"] == (11, 12)
    assert cfg.relay.keep_mask == 1 << cfg.relay.tv


def test_firmware_config_order(raw):
    cfg = parse(raw)
    fw = cfg.pico.firmware_config()
    names = cfg.pico.digital_inputs
    assert len(fw["inputs"]) == len(names)
    assert fw["inputs"][names.index("ignition")] == 10
    assert fw["brightness"] == round(cfg.pico.max_brightness * 255)


def errors(raw):
    with pytest.raises(config.ConfigError) as e:
        parse(raw)
    return e.value.errors


def test_duplicate_pin(raw):
    raw["pico"]["buttons"]["nitro"] = "GP1"
    assert any("schon belegt" in e for e in errors(raw))


def test_adc_pin(raw):
    raw["pico"]["analog"]["pong_left"] = "GP5"
    errs = errors(raw)
    assert any("pico.analog.pong_left" in e and "ADC" in e for e in errs)


def test_invalid_pin(raw):
    raw["pico"]["buttons"]["next"] = "GP25"
    assert any("kein nutzbarer Pin" in e for e in errors(raw))


def test_duplicate_relay(raw):
    raw["relay"]["tv"] = 0
    assert any("Kanal 0 ist schon belegt" in e for e in errors(raw))


def test_missing_and_wrong_type(raw):
    r = copy.deepcopy(raw)
    del r["wheel"]["device"]
    r["audio"]["volume_step"] = "viel"
    errs = errors(r)
    assert "wheel.device: fehlt" in errs
    assert any(e.startswith("audio.volume_step") for e in errs)


def test_unknown_keep_device(raw):
    raw["relay"]["keep_on_timeout"] = ["toaster"]
    assert any("toaster" in e for e in errors(raw))


def test_heartbeat_too_slow(raw):
    raw["relay"]["heartbeat_s"] = 0.8
    assert any(e.startswith("relay.heartbeat_s") for e in errors(raw))


def test_drive_and_wheel_controls():
    cfg = config.load()
    assert cfg.wheel.shift_up == 5 and cfg.wheel.shift_down == 4
    assert cfg.wheel.ignition_button == "dpad_up"
    assert len(cfg.drive.gear_ratios) == 6
    assert cfg.drive.skid.min_kmh == 20
    assert cfg.drive.engine.script.is_absolute()        # relativ zum Repo aufgelöst
    # 1. Gang bis etwa 78 km/h, 6. bis etwa 315 km/h bei 9000 U/min
    assert 75 < cfg.drive.kmh_per_1000rpm(1) * 9 < 81
    assert 310 < cfg.drive.kmh_per_1000rpm(6) * 9 < 320


def test_wheel_control_invalid_and_duplicate(raw):
    r = copy.deepcopy(raw)
    r["wheel"]["ignition_button"] = "hupe"
    assert any(e.startswith("wheel.ignition_button") for e in errors(r))
    r = copy.deepcopy(raw)
    r["wheel"]["shift_down"] = r["wheel"]["shift_up"]
    assert any("schon belegt durch shift_up" in e for e in errors(r))


def test_wheel_controls_optional(raw):
    for k in ("shift_up", "shift_down", "ignition_button"):
        raw["wheel"].pop(k)
    assert parse(raw).wheel.ignition_button is None


def test_gear_ratios_must_fall(raw):
    raw["drive"]["gear_ratios"] = [3.0, 2.0, 2.5]
    assert any(e.startswith("drive.gear_ratios") for e in errors(raw))


def test_vehicle_values_positive(raw):
    raw["drive"]["vehicle"]["mass_kg"] = 0
    assert any(e.startswith("drive.vehicle.mass_kg") for e in errors(raw))


def test_running_rpm_above_stall(raw):
    raw["drive"]["start"]["running_rpm"] = raw["drive"]["stall_rpm"]
    assert any(e.startswith("drive.start.running_rpm") for e in errors(raw))


def test_missing_engine_script_is_not_a_config_error(raw):
    # Fehlt das Skript, fährt das Auto mit dem Ersatzmodell (engine.create_engine)
    raw["drive"]["engine"]["script"] = "gibt/es/nicht.mr"
    assert not parse(raw).drive.engine.script.exists()


def test_sounds_optional(raw):
    raw["sounds"]["party_horn"] = None
    cfg = parse(raw)
    assert cfg.sounds.party_horn is None and cfg.sounds.skid.name == "skid"


def test_rpm_order(raw):
    raw["drive"]["stall_rpm"] = 1000
    assert any(e.startswith("drive.idle_rpm") for e in errors(raw))


def test_fans_config():
    cfg = config.load()
    assert cfg.fans.thresholds_kmh == [15.0, 90.0, 180.0]
    assert cfg.fans.switch == "fans"


def test_fans_thresholds_invalid(raw):
    raw["fans"]["thresholds_kmh"] = [90, 15, 180]
    assert any("fans.thresholds_kmh" in e and "aufsteigend" in e for e in errors(raw))
    raw["fans"]["thresholds_kmh"] = [15, 90]
    assert any("drei positive" in e for e in errors(raw))


def test_fans_hysteresis_too_large(raw):
    raw["fans"]["hysteresis_kmh"] = 80
    assert any("fans.hysteresis_kmh" in e for e in errors(raw))


def test_fans_unknown_switch(raw):
    raw["fans"]["switch"] = "nope"
    assert any("fans.switch" in e for e in errors(raw))


def test_fans_switch_optional(raw):
    raw["fans"]["switch"] = None
    assert parse(raw).fans.switch is None


def test_cd_and_matrix_defaults():
    cfg = config.load()
    assert cfg.cd.read_frames == 75 and cfg.cd.stop_after_read
    assert cfg.matrix.width == 64
    assert cfg.matrix.spi_speed_hz == 1_000_000


def test_cd_leds_required(raw):
    del raw["pico"]["outputs"]["cd_red"]
    assert any("cd_red fehlt" in e for e in errors(raw))


def test_matrix_block_orientation(raw):
    raw["matrix"]["block_orientation"] = 45
    assert any("matrix.block_orientation" in e for e in errors(raw))


def test_matrix_spi_speed(raw):
    raw["matrix"]["spi"]["speed_hz"] = 3_000_000
    assert any("matrix.spi.speed_hz" in e for e in errors(raw))
