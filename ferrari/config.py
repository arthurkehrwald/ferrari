"""Lädt config.yaml in typisierte Dataclasses und prüft sie.

Fehler werden gesammelt und mit Pfad gemeldet, z. B.
    pico.buttons.nitro: GP29 ist kein nutzbarer Pin
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

DEFAULT_PATH = Path(__file__).resolve().parent.parent / "config.yaml"

# Auf dem Pico-Board herausgeführte GPIOs. GP23..25 und GP29 sind intern belegt.
PICO_PINS = set(range(0, 23)) | {26, 27, 28}
PICO_ADC_PINS = {26, 27, 28}
RELAY_CHANNELS = 16


class ConfigError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("Fehler in der Konfiguration:\n  " + "\n  ".join(errors))
        self.errors = errors


@dataclass
class PersistConfig:
    path: Path
    save_delay_s: float


# Ein Bedienelement am Lenkrad: Knopf-Index (int) oder D-Pad-Richtung (str)
DPAD_DIRECTIONS = ("dpad_up", "dpad_right", "dpad_down", "dpad_left")


@dataclass
class WheelConfig:
    device: str
    pedal_deadzone: float
    shift_up: int | str | None = None
    shift_down: int | str | None = None
    # Ersatz für das Zündschloss, solange es nicht verbaut ist (None = aus)
    ignition_button: int | str | None = None


@dataclass
class SkidConfig:
    steer_rate: float   # Lenkgeschwindigkeit (Vollausschlag/s) bei 100 km/h
    accel: float        # m/s² Antrieb
    brake: float        # m/s² Bremse
    min_kmh: float


@dataclass
class DriveConfig:
    idle_rpm: float
    warn_rpm: float
    stall_rpm: float
    max_rpm: float
    launch_rpm: float
    clutch_kmh: float
    rev_up_rpm_s: float
    rev_down_rpm_s: float
    kmh_per_1000rpm: list[float]
    torque_curve: list[tuple[float, float]]
    accel_scale: float
    rolling_resistance: float
    air_drag: float
    engine_brake: float
    max_brake: float
    limiter_cut_s: float
    limiter_hold_s: float
    rpm_smoothing_s: float
    idle_timeout_s: float
    skid: SkidConfig
    nitro_power: float


@dataclass
class LedLine:
    pin: int
    count: int


@dataclass
class PicoConfig:
    device: str
    heartbeat_s: float
    timeout_s: float
    debounce_ms: int
    analog_smoothing: float
    analog_deadband: int
    buttons: dict[str, int]
    switches: dict[str, int]
    encoders: dict[str, tuple[int, int]]
    analog: dict[str, int]
    outputs: dict[str, int]
    led_lines: list[LedLine]
    max_brightness: float

    @property
    def digital_inputs(self) -> list[str]:
        """Reihenfolge der Digitaleingänge im Protokoll (Index = Position)."""
        return list(self.buttons) + list(self.switches)

    def firmware_config(self) -> dict:
        """Das, was per CFG an den Pico geht (nur Pins und Zahlen, keine Namen)."""
        return {
            "inputs": [self.buttons.get(n, self.switches.get(n)) for n in self.digital_inputs],
            "encoders": [list(p) for p in self.encoders.values()],
            "analog": list(self.analog.values()),
            "outputs": list(self.outputs.values()),
            "leds": [[l.pin, l.count] for l in self.led_lines],
            "brightness": round(self.max_brightness * 255),
            "debounce_ms": self.debounce_ms,
            "smoothing": self.analog_smoothing,
            "deadband": self.analog_deadband,
            "timeout_ms": round(self.timeout_s * 1000),
        }


@dataclass
class RelayConfig:
    device: str
    heartbeat_s: float
    timeout_s: float
    fans: list[tuple[int, int, int]]
    tv: int
    keep_on_timeout: list[str]

    def channels_of(self, name: str) -> list[int]:
        if name == "tv":
            return [self.tv]
        if name.startswith("fan") and name[3:].isdigit():
            return list(self.fans[int(name[3:]) - 1])
        raise KeyError(name)

    @property
    def keep_mask(self) -> int:
        mask = 0
        for name in self.keep_on_timeout:
            for ch in self.channels_of(name):
                mask |= 1 << ch
        return mask


@dataclass
class FanConfig:
    thresholds_kmh: list[float]   # ab hier Stufe 1, 2, 3
    hysteresis_kmh: float
    min_stage_s: float
    stagger_s: float
    # Name des Schalters unter pico.switches. Geschlossen = Ventilatoren aus.
    switch: str | None = "fans"


@dataclass
class AudioConfig:
    sinks: dict[str, str]
    volume_step: float
    encoder_steps_per_detent: int
    default_volume: dict[str, float]


@dataclass
class Config:
    persist: PersistConfig
    wheel: WheelConfig
    pico: PicoConfig
    relay: RelayConfig
    audio: AudioConfig
    drive: DriveConfig
    fans: FanConfig
    source: Path | None = field(default=None, compare=False)


# --- Hilfsfunktionen zum Lesen mit Fehlersammlung ---------------------------------------

_MISSING = object()


class _Reader:
    def __init__(self):
        self.errors: list[str] = []

    def err(self, path: str, msg: str):
        self.errors.append(f"{path}: {msg}")

    def get(self, d, key: str, path: str, typ, default=_MISSING):
        p = f"{path}.{key}" if path else key
        if not isinstance(d, dict):
            return None
        if key not in d:
            if default is _MISSING:
                self.err(p, "fehlt")
                return None
            return default
        v = d[key]
        if typ is float and isinstance(v, int) and not isinstance(v, bool):
            v = float(v)
        if typ is not None and not isinstance(v, typ) or isinstance(v, bool) and typ is not bool:
            self.err(p, f"erwartet {getattr(typ, '__name__', typ)}, ist {v!r}")
            return None
        return v

    def num(self, d, key, path, typ=float, lo=None, hi=None, default=_MISSING):
        v = self.get(d, key, path, typ, default)
        if v is None:
            return None
        if lo is not None and v < lo or hi is not None and v > hi:
            self.err(f"{path}.{key}", f"{v} liegt nicht in [{lo}, {hi}]")
        return v

    def pin(self, v, path, adc=False):
        if isinstance(v, str) and v.upper().startswith("GP") and v[2:].isdigit():
            n = int(v[2:])
        elif isinstance(v, int) and not isinstance(v, bool):
            n = v
        else:
            self.err(path, f"{v!r} ist kein Pin (Format: GP0)")
            return None
        if n not in PICO_PINS:
            self.err(path, f"GP{n} ist kein nutzbarer Pin")
        elif adc and n not in PICO_ADC_PINS:
            self.err(path, f"GP{n} hat keinen ADC (nur GP26..GP28)")
        return n

    def wheel_control(self, d, key, path):
        v = self.get(d, key, path, None, default=None)
        p = f"{path}.{key}"
        if v is None:
            return None
        if isinstance(v, bool) or not (isinstance(v, int) and 0 <= v < 32
                                       or v in DPAD_DIRECTIONS):
            self.err(p, f"{v!r} ist kein Lenkradknopf (Index 0..31 oder "
                        + ", ".join(DPAD_DIRECTIONS) + ")")
            return None
        return v

    def pin_map(self, d, key, path, adc=False, pairs=False, default=_MISSING):
        m = self.get(d, key, path, dict, default)
        out = {}
        for name, v in (m or {}).items():
            p = f"{path}.{key}.{name}"
            if pairs:
                if not (isinstance(v, list) and len(v) == 2):
                    self.err(p, "erwartet [A, B]")
                    continue
                out[name] = (self.pin(v[0], p + "[0]"), self.pin(v[1], p + "[1]"))
            else:
                out[name] = self.pin(v, p, adc)
        return out


def _parse(raw: dict) -> Config:
    r = _Reader()
    if not isinstance(raw, dict):
        raise ConfigError(["Datei ist leer oder kein YAML-Mapping"])

    s = r.get(raw, "persist", "", dict) or {}
    persist = PersistConfig(
        path=Path(r.get(s, "path", "persist", str) or "."),
        save_delay_s=r.num(s, "save_delay_s", "persist", lo=0),
    )

    s = r.get(raw, "wheel", "", dict) or {}
    wheel = WheelConfig(
        device=r.get(s, "device", "wheel", str),
        pedal_deadzone=r.num(s, "pedal_deadzone", "wheel", lo=0, hi=0.5),
        shift_up=r.wheel_control(s, "shift_up", "wheel"),
        shift_down=r.wheel_control(s, "shift_down", "wheel"),
        ignition_button=r.wheel_control(s, "ignition_button", "wheel"),
    )
    seen_ctl: dict = {}
    for key in ("shift_up", "shift_down", "ignition_button"):
        v = getattr(wheel, key)
        if v is not None:
            if v in seen_ctl:
                r.err(f"wheel.{key}", f"{v!r} ist schon belegt durch {seen_ctl[v]}")
            seen_ctl[v] = key

    drive = _parse_drive(r, r.get(raw, "drive", "", dict) or {})

    s = r.get(raw, "pico", "", dict) or {}
    leds = r.get(s, "leds", "pico", dict) or {}
    lines = []
    for i, ln in enumerate(r.get(leds, "lines", "pico.leds", list) or []):
        p = f"pico.leds.lines[{i}]"
        if not isinstance(ln, dict):
            r.err(p, "erwartet {pin, count}")
            continue
        lines.append(LedLine(r.pin(ln.get("pin"), p + ".pin"),
                             r.num(ln, "count", p, int, lo=1, hi=1000)))
    pico = PicoConfig(
        device=r.get(s, "device", "pico", str),
        heartbeat_s=r.num(s, "heartbeat_s", "pico", lo=0.01),
        timeout_s=r.num(s, "timeout_s", "pico", lo=0.1),
        debounce_ms=r.num(s, "debounce_ms", "pico", int, lo=0, hi=500),
        analog_smoothing=r.num(s, "analog_smoothing", "pico", lo=0.01, hi=1),
        analog_deadband=r.num(s, "analog_deadband", "pico", int, lo=0, hi=4095),
        buttons=r.pin_map(s, "buttons", "pico", default={}),
        switches=r.pin_map(s, "switches", "pico", default={}),
        encoders=r.pin_map(s, "encoders", "pico", pairs=True, default={}),
        analog=r.pin_map(s, "analog", "pico", adc=True, default={}),
        outputs=r.pin_map(s, "outputs", "pico", default={}),
        led_lines=lines,
        max_brightness=r.num(leds, "max_brightness", "pico.leds", lo=0, hi=1),
    )
    if pico.heartbeat_s and pico.timeout_s and pico.heartbeat_s * 2 > pico.timeout_s:
        r.err("pico.heartbeat_s", "muss höchstens halb so groß sein wie timeout_s")
    # Doppelt belegte Pins und Namen
    used: dict[int, str] = {}
    names: set[str] = set()
    for sect in ("buttons", "switches", "encoders", "analog", "outputs"):
        for name, v in getattr(pico, sect).items():
            if name in names:
                r.err(f"pico.{sect}.{name}", "Name ist schon vergeben")
            names.add(name)
            for n in v if isinstance(v, tuple) else (v,):
                if n is not None:
                    if n in used:
                        r.err(f"pico.{sect}.{name}", f"GP{n} ist schon belegt durch {used[n]}")
                    used[n] = f"{sect}.{name}"
    for i, ln in enumerate(pico.led_lines):
        if ln.pin in used:
            r.err(f"pico.leds.lines[{i}]", f"GP{ln.pin} ist schon belegt durch {used[ln.pin]}")
        used[ln.pin] = f"leds.lines[{i}]"

    s = r.get(raw, "relay", "", dict) or {}
    fans = []
    for i, f in enumerate(r.get(s, "fans", "relay", list) or []):
        if not (isinstance(f, list) and len(f) == 3 and all(isinstance(c, int) for c in f)):
            r.err(f"relay.fans[{i}]", "erwartet drei Kanalnummern")
            continue
        fans.append(tuple(f))
    relay = RelayConfig(
        device=r.get(s, "device", "relay", str),
        heartbeat_s=r.num(s, "heartbeat_s", "relay", lo=0.01),
        timeout_s=r.num(s, "timeout_s", "relay", lo=0.1),
        fans=fans,
        tv=r.num(s, "tv", "relay", int, lo=0, hi=RELAY_CHANNELS - 1),
        keep_on_timeout=r.get(s, "keep_on_timeout", "relay", list, default=[]) or [],
    )
    seen: dict[int, str] = {}
    for name, chans in [(f"fans[{i}]", f) for i, f in enumerate(fans)] + [("tv", (relay.tv,))]:
        for c in chans:
            if c is None:
                continue
            if not 0 <= c < RELAY_CHANNELS:
                r.err(f"relay.{name}", f"Kanal {c} gibt es nicht (0..{RELAY_CHANNELS - 1})")
            elif c in seen:
                r.err(f"relay.{name}", f"Kanal {c} ist schon belegt durch {seen[c]}")
            seen[c] = name
    for name in relay.keep_on_timeout:
        try:
            relay.channels_of(name)
        except (KeyError, IndexError):
            r.err("relay.keep_on_timeout", f"unbekanntes Gerät {name!r} (tv, fan1, ...)")
    if relay.heartbeat_s and relay.heartbeat_s * 2 > 1.0:
        r.err("relay.heartbeat_s", "muss unter 0,5 s liegen (Timeout der Firmware: 1 s)")

    s = r.get(raw, "audio", "", dict) or {}
    sinks = r.get(s, "sinks", "audio", dict) or {}
    vols = r.get(s, "default_volume", "audio", dict) or {}
    for key in ("music", "effects"):
        r.get(sinks, key, "audio.sinks", str)
        r.num(vols, key, "audio.default_volume", lo=0, hi=1)
    audio = AudioConfig(
        sinks=sinks,
        volume_step=r.num(s, "volume_step", "audio", lo=0.001, hi=0.5),
        encoder_steps_per_detent=r.num(s, "encoder_steps_per_detent", "audio", int, lo=1, hi=8),
        default_volume={k: float(v) for k, v in vols.items()
                        if isinstance(v, (int, float)) and not isinstance(v, bool)},
    )

    fans_cfg = _parse_fans(r, r.get(raw, "fans", "", dict) or {})
    if fans_cfg.switch is not None and fans_cfg.switch not in pico.switches:
        r.err("fans.switch", f"{fans_cfg.switch!r} steht nicht unter pico.switches")

    if r.errors:
        raise ConfigError(r.errors)
    return Config(persist=persist, wheel=wheel, pico=pico, relay=relay, audio=audio,
                  drive=drive, fans=fans_cfg)


def _parse_fans(r: _Reader, s: dict) -> FanConfig:
    P = "fans"
    th = r.get(s, "thresholds_kmh", P, list) or []
    if not (len(th) == 3 and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                                 and x > 0 for x in th)):
        r.err(f"{P}.thresholds_kmh", "erwartet drei positive Zahlen (Stufe 1, 2, 3)")
        th = []
    elif any(b <= a for a, b in zip(th, th[1:])):
        r.err(f"{P}.thresholds_kmh", "muss aufsteigend sein")
    f = FanConfig(
        thresholds_kmh=[float(x) for x in th],
        hysteresis_kmh=r.num(s, "hysteresis_kmh", P, lo=0),
        min_stage_s=r.num(s, "min_stage_s", P, lo=0, hi=60),
        stagger_s=r.num(s, "stagger_s", P, lo=0, hi=5),
        switch=r.get(s, "switch", P, None, default=None),
    )
    if f.switch is not None and not isinstance(f.switch, str):
        r.err(f"{P}.switch", f"erwartet einen Schalternamen oder null, ist {f.switch!r}")
    if th and f.hysteresis_kmh is not None:
        if f.hysteresis_kmh >= th[0]:
            r.err(f"{P}.hysteresis_kmh", "muss kleiner als die erste Schwelle sein")
        elif any(b - a <= f.hysteresis_kmh for a, b in zip(th, th[1:])):
            r.err(f"{P}.hysteresis_kmh", "muss kleiner als der Abstand zwischen zwei "
                                         "Schwellen sein")
    return f


def _parse_drive(r: _Reader, s: dict) -> DriveConfig:
    P = "drive"

    def n(key, lo=0.0, hi=None):
        return r.num(s, key, P, lo=lo, hi=hi)

    gears = r.get(s, "kmh_per_1000rpm", P, list) or []
    if not (1 <= len(gears) <= 8 and all(isinstance(g, (int, float)) and not isinstance(g, bool)
                                         and g > 0 for g in gears)):
        r.err(f"{P}.kmh_per_1000rpm", "erwartet 1 bis 8 positive Zahlen")
        gears = []
    elif any(b <= a for a, b in zip(gears, gears[1:])):
        r.err(f"{P}.kmh_per_1000rpm", "muss von Gang zu Gang steigen")

    curve = []
    for i, pt in enumerate(r.get(s, "torque_curve", P, list) or []):
        if not (isinstance(pt, list) and len(pt) == 2
                and all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in pt)):
            r.err(f"{P}.torque_curve[{i}]", "erwartet [Drehzahl, Faktor]")
            continue
        curve.append((float(pt[0]), float(pt[1])))
    if not curve:
        r.err(f"{P}.torque_curve", "braucht mindestens einen Stützpunkt")
    elif any(b[0] <= a[0] for a, b in zip(curve, curve[1:])):
        r.err(f"{P}.torque_curve", "Drehzahlen müssen aufsteigend sein")

    sk = r.get(s, "skid", P, dict) or {}
    d = DriveConfig(
        idle_rpm=n("idle_rpm"), warn_rpm=n("warn_rpm"), stall_rpm=n("stall_rpm"),
        max_rpm=n("max_rpm"), launch_rpm=n("launch_rpm"), clutch_kmh=n("clutch_kmh"),
        rev_up_rpm_s=n("rev_up_rpm_s", lo=1), rev_down_rpm_s=n("rev_down_rpm_s", lo=1),
        kmh_per_1000rpm=[float(g) for g in gears], torque_curve=curve,
        accel_scale=n("accel_scale"), rolling_resistance=n("rolling_resistance"),
        air_drag=n("air_drag"), engine_brake=n("engine_brake"), max_brake=n("max_brake"),
        limiter_cut_s=n("limiter_cut_s", hi=1), limiter_hold_s=n("limiter_hold_s", hi=5),
        rpm_smoothing_s=n("rpm_smoothing_s", hi=1), idle_timeout_s=n("idle_timeout_s", lo=1),
        skid=SkidConfig(
            steer_rate=r.num(sk, "steer_rate", f"{P}.skid", lo=0.01),
            accel=r.num(sk, "accel", f"{P}.skid", lo=0.01),
            brake=r.num(sk, "brake", f"{P}.skid", lo=0.01),
            min_kmh=r.num(sk, "min_kmh", f"{P}.skid", lo=0),
        ),
        nitro_power=n("nitro_power", lo=1),
    )
    if None not in (d.stall_rpm, d.warn_rpm, d.idle_rpm, d.launch_rpm, d.max_rpm):
        if not d.stall_rpm < d.idle_rpm < d.launch_rpm < d.max_rpm:
            r.err(f"{P}.idle_rpm", "Reihenfolge muss stall_rpm < idle_rpm < launch_rpm "
                                   "< max_rpm sein")
        if not d.stall_rpm < d.warn_rpm < d.max_rpm:
            r.err(f"{P}.warn_rpm", "muss zwischen stall_rpm und max_rpm liegen")
    return d


def load(path: Path | str = DEFAULT_PATH) -> Config:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise ConfigError([f"{path}: {e.strerror}"]) from e
    except yaml.YAMLError as e:
        raise ConfigError([f"{path}: {e}"]) from e
    cfg = _parse(raw)
    cfg.source = path
    return cfg
