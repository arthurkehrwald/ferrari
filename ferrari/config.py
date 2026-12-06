"""Lädt config.yaml in typisierte Dataclasses und prüft sie.

Fehler werden gesammelt und mit Pfad gemeldet, z. B.
    pico.buttons.nitro: GP29 ist kein nutzbarer Pin
"""
from __future__ import annotations

import math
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
    drift_release: float  # Drift endet unter diesem Anteil des größten Lenkeinschlags


@dataclass
class EngineConfig:
    """Motor aus engine-sim (Meilenstein 3)."""
    script: Path            # Motorskript (.mr), relativ zum Repo
    node: str               # öffentlicher Knoten im Skript, der den Motor liefert
    fluid_steps: int        # Kostenregler der Physik, 0 = Standard des Skripts
    frequency_scale: float  # Faktor auf die Physikrate des Skripts
    target_latency: float   # s, Puffer zwischen Physik und Synthese
    audio_latency: float    # s, Puffer von pw-play
    volume: float           # Pegel des Motors relativ zu den Samples


@dataclass
class VehicleConfig:
    mass_kg: float
    drag_coefficient: float
    frontal_area_m2: float
    diff_ratio: float
    tire_radius_m: float
    rolling_resistance_n: float
    max_clutch_torque_nm: float


@dataclass
class StartConfig:
    throttle: float         # Gas beim Anlassen
    running_rpm: float      # ab hier gilt der Motor als angesprungen
    min_crank_s: float      # so lange läuft der Anlasser mindestens (Klang)
    timeout_s: float        # danach gilt der Start als fehlgeschlagen


@dataclass
class DriveConfig:
    engine: EngineConfig
    vehicle: VehicleConfig
    gear_ratios: list[float]
    max_brake: float          # m/s² bei voll getretener Bremse
    start: StartConfig
    idle_rpm: float           # Kupplungsautomatik: greift ab etwa dem 1,1-Fachen
    launch_kmh: float         # bis hier schleift die Kupplung im 1. Gang
    shift_time_s: float       # Kupplung offen beim Schalten
    shift_blip: float         # Zwischengas beim Runterschalten (0..1)
    warn_rpm: float
    stall_rpm: float
    max_rpm: float            # "HOCHSCHALTEN!", Grenze für das Runterschalten
    limiter_hold_s: float
    idle_timeout_s: float
    skid: SkidConfig
    hint_steer: float = 0.15  # Lenkänderung, die im Standby den Hinweis auslöst (M5)

    def kmh_per_1000rpm(self, gear: int) -> float:
        """Geschwindigkeit bei 1000 U/min im Gang 1..n."""
        v = self.vehicle
        wheel_rpm = 1000 / (self.gear_ratios[gear - 1] * v.diff_ratio)
        return wheel_rpm / 60 * 2 * math.pi * v.tire_radius_m * 3.6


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
class SoundConfig:
    """Samples zusätzlich zum Motor (Meilenstein 3). Pfade relativ zum Repo, skid darf
    ein Ordner sein."""
    skid: Path | None
    skid_volume: float
    party_horn: Path | None
    party_horn_volume: float


CD_LED_OUTPUTS = ("cd_green", "cd_red")


@dataclass
class CdConfig:
    """CD-Spieler (Meilenstein 4)."""
    device: str
    poll_s: float             # so oft wird nach einer neuen CD gefragt
    load_timeout_s: float     # Einziehen + Anlaufen + TOC, danach unbrauchbar
    read_frames: int          # Sektoren pro Lesevorgang (75 = 1 s Audio)
    read_retries: int
    audio_latency: float      # s, Puffer von pw-play
    prev_restart_s: float     # "Vorheriger Track" springt erst an den Anfang des Tracks
    eject_blink_s: float      # so lange blinkt Rot nach dem Auswerfen
    blink_hz: float
    stop_after_read: bool     # Motor anhalten, sobald die CD im RAM ist


@dataclass
class ScannerConfig:
    """Lauflicht der Matrix ohne Musik (wie KITT aus Knight Rider)."""
    width_px: int
    tail_px: int
    speed_px_s: float
    end_pause_s: float


@dataclass
class MatrixConfig:
    """LED-Matrix 64x8 aus verketteten MAX7219 (Meilenstein 4)."""
    spi_port: int
    spi_device: int
    spi_speed_hz: int         # SPI-Takt, luma erlaubt nur bestimmte Werte
    cascaded: int             # Anzahl MAX7219 (8x8-Blöcke)
    rotate: int               # 0..3, Drehung um je 90°
    block_orientation: int    # 0, 90, -90, 180: Ausrichtung der 8x8-Blöcke
    reverse_order: bool       # Reihenfolge der Blöcke umkehren
    brightness: float         # 0..1
    scroll_px_s: float
    scroll_pause_s: float
    scanner: ScannerConfig

    @property
    def width(self) -> int:
        return self.cascaded * 8


@dataclass
class TunnelConfig:
    start_mm: float           # Abstand vom Rand, an dem die Rechtecke erscheinen
    count: int
    rate: float               # Durchläufe pro Sekunde bei 100 km/h
    line_mm: tuple[float, float]  # Linienstärke innen .. außen
    grey: tuple[float, float]     # Helligkeit innen .. außen
    steer_mm: float           # Verschiebung des innersten Rechtecks bei vollem Einschlag
    tilt_deg: float = 0.0     # Neigung des innersten Rechtecks bei vollem Einschlag


@dataclass
class DashboardConfig:
    rpm_segments: int
    gear_dim: float           # Helligkeit der nicht eingelegten Gänge
    fan_images: list[Path]    # Stufe 0..3
    rpm_on: Path
    rpm_off: Path
    arrow: Path               # Pfeil nach unten, nach oben wird er gedreht
    tunnel: TunnelConfig
    high_speed_image: Path
    normal_out_kmh: tuple[float, float]   # normale Anzeige ausblenden von .. bis
    high_speed_kmh: tuple[float, float]   # Hochgeschwindigkeits-Anzeige einblenden von .. bis
    memento_text: str
    memento_kmh: tuple[float, float]
    memento_speed_mm_s: float
    memento_alpha: tuple[float, float]    # Deckkraft oben .. unten


@dataclass
class StandbyTvConfig:
    static_s: float           # Störbild
    card_s: float             # "Es folgt" / "Das war"
    screensaver_image: Path | None   # None: Text als Platzhalter
    screensaver_height_mm: float
    screensaver_speed_mm_s: float


@dataclass
class TvConfig:
    """Röhrenfernseher (Meilenstein 5)."""
    mode: tuple[int, int]                     # HDMI-Modus in Pixeln
    visible_px: tuple[int, int, int, int]     # x, y, b, h: sichtbarer Bereich
    visible_mm: tuple[float, float]           # seine Größe auf dem Glas
    blink_hz: float
    program: Path                             # tv.yaml (Videos und Programm)
    font_mono: Path
    font_serif: Path
    dashboard: DashboardConfig
    stall_show_s: float
    confetti_s: float
    hint_text: str
    hint_s: float
    standby: StandbyTvConfig


@dataclass
class Config:
    persist: PersistConfig
    wheel: WheelConfig
    pico: PicoConfig
    relay: RelayConfig
    audio: AudioConfig
    drive: DriveConfig
    fans: FanConfig
    sounds: SoundConfig
    cd: CdConfig
    matrix: MatrixConfig
    tv: TvConfig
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

    s = r.get(raw, "sounds", "", dict) or {}

    def sample(key):
        v = r.get(s, key, "sounds", None, default=None)
        if v is not None and not isinstance(v, str):
            r.err(f"sounds.{key}", f"erwartet einen Dateipfad oder null, ist {v!r}")
            return None
        return _repo_path(v)

    sounds = SoundConfig(
        skid=sample("skid"),
        skid_volume=r.num(s, "skid_volume", "sounds", lo=0, hi=1),
        party_horn=sample("party_horn"),
        party_horn_volume=r.num(s, "party_horn_volume", "sounds", lo=0, hi=1),
    )

    cd = _parse_cd(r, r.get(raw, "cd", "", dict) or {})
    for name in CD_LED_OUTPUTS:
        if name not in pico.outputs:
            r.err("pico.outputs", f"{name} fehlt (Status-LED des CD-Laufwerks)")
    matrix = _parse_matrix(r, r.get(raw, "matrix", "", dict) or {})
    tv = _parse_tv(r, r.get(raw, "tv", "", dict) or {})

    if r.errors:
        raise ConfigError(r.errors)
    return Config(persist=persist, wheel=wheel, pico=pico, relay=relay, audio=audio,
                  drive=drive, fans=fans_cfg, sounds=sounds, cd=cd, matrix=matrix, tv=tv)


def _parse_cd(r: _Reader, s: dict) -> CdConfig:
    P = "cd"
    return CdConfig(
        device=r.get(s, "device", P, str),
        poll_s=r.num(s, "poll_s", P, lo=0.05, hi=5),
        load_timeout_s=r.num(s, "load_timeout_s", P, lo=1, hi=120),
        read_frames=r.num(s, "read_frames", P, int, lo=1, hi=75),
        read_retries=r.num(s, "read_retries", P, int, lo=0, hi=10),
        audio_latency=r.num(s, "audio_latency", P, lo=0.01, hi=1),
        prev_restart_s=r.num(s, "prev_restart_s", P, lo=0, hi=30),
        eject_blink_s=r.num(s, "eject_blink_s", P, lo=0, hi=60),
        blink_hz=r.num(s, "blink_hz", P, lo=0.1, hi=20),
        stop_after_read=r.get(s, "stop_after_read", P, bool, default=True),
    )


# Takte, die luma.core.interface.serial.spi annimmt (bis 10 MHz, mehr kann der MAX7219 nicht)
SPI_SPEEDS = (500_000, 1_000_000, 2_000_000, 4_000_000, 8_000_000)


def _parse_matrix(r: _Reader, s: dict) -> MatrixConfig:
    P = "matrix"
    spi = r.get(s, "spi", P, dict) or {}
    sc = r.get(s, "scanner", P, dict) or {}
    ps = f"{P}.scanner"
    m = MatrixConfig(
        spi_port=r.num(spi, "port", f"{P}.spi", int, lo=0, hi=6),
        spi_device=r.num(spi, "device", f"{P}.spi", int, lo=0, hi=3),
        spi_speed_hz=r.num(spi, "speed_hz", f"{P}.spi", int, default=1_000_000),
        cascaded=r.num(s, "cascaded", P, int, lo=1, hi=32),
        rotate=r.num(s, "rotate", P, int, lo=0, hi=3),
        block_orientation=r.num(s, "block_orientation", P, int),
        reverse_order=r.get(s, "reverse_order", P, bool, default=False),
        brightness=r.num(s, "brightness", P, lo=0, hi=1),
        scroll_px_s=r.num(s, "scroll_px_s", P, lo=1, hi=500),
        scroll_pause_s=r.num(s, "scroll_pause_s", P, lo=0, hi=30),
        scanner=ScannerConfig(
            width_px=r.num(sc, "width_px", ps, int, lo=1, hi=32),
            tail_px=r.num(sc, "tail_px", ps, int, lo=0, hi=64),
            speed_px_s=r.num(sc, "speed_px_s", ps, lo=1, hi=1000),
            end_pause_s=r.num(sc, "end_pause_s", ps, lo=0, hi=5),
        ),
    )
    if m.spi_speed_hz is not None and m.spi_speed_hz not in SPI_SPEEDS:
        r.err(f"{P}.spi.speed_hz", "erlaubt sind " + ", ".join(map(str, SPI_SPEEDS)))
    if m.block_orientation is not None and m.block_orientation not in (0, 90, -90, 180):
        r.err(f"{P}.block_orientation", "erlaubt sind 0, 90, -90, 180")
    return m


def _numbers(r: _Reader, d, key, path, n, typ=float, lo=None, hi=None, default=_MISSING):
    """Liste aus genau n Zahlen, z. B. [720, 576]."""
    v = r.get(d, key, path, list, default)
    p = f"{path}.{key}"
    if v is None:
        return None
    ok = len(v) == n and all(isinstance(x, (int, float)) and not isinstance(x, bool)
                             and (typ is float or isinstance(x, int)) for x in v)
    if not ok:
        r.err(p, f"erwartet {n} {'ganze ' if typ is int else ''}Zahlen, ist {v!r}")
        return None
    if any(lo is not None and x < lo or hi is not None and x > hi for x in v):
        r.err(p, f"{v} liegt nicht in [{lo}, {hi}]")
    return tuple(typ(x) for x in v)


def _rising(r: _Reader, v, path):
    if v is not None and not v[0] < v[1]:
        r.err(path, "erster Wert muss kleiner als der zweite sein")


def _parse_tv(r: _Reader, s: dict) -> TvConfig:
    P = "tv"

    def path(d, key, p, default=_MISSING):
        v = r.get(d, key, p, None, default)
        if v is None:
            return None
        if not isinstance(v, str):
            r.err(f"{p}.{key}", f"erwartet einen Dateipfad, ist {v!r}")
            return None
        return _repo_path(v)

    mode = _numbers(r, s, "mode", P, 2, int, lo=64, hi=4096)
    vis = _numbers(r, s, "visible_px", P, 4, int, lo=0, hi=4096)
    if mode and vis and (vis[2] < 64 or vis[3] < 64 or vis[0] + vis[2] > mode[0]
                         or vis[1] + vis[3] > mode[1]):
        r.err(f"{P}.visible_px", f"{list(vis)} passt nicht in den Modus {list(mode)}")
    fonts = r.get(s, "fonts", P, dict) or {}

    d = r.get(s, "dashboard", P, dict) or {}
    pd = f"{P}.dashboard"
    img = r.get(d, "images", pd, dict) or {}
    pi = f"{pd}.images"
    fans = r.get(img, "fans", pi, list) or []
    if len(fans) != 4 or not all(isinstance(f, str) for f in fans):
        r.err(f"{pi}.fans", "erwartet vier Dateipfade (Stufe 0 bis 3)")
        fans = []
    t = r.get(d, "tunnel", pd, dict) or {}
    pt = f"{pd}.tunnel"
    tunnel = TunnelConfig(
        start_mm=r.num(t, "start_mm", pt, lo=1, hi=100),
        count=r.num(t, "count", pt, int, lo=1, hi=20),
        rate=r.num(t, "rate", pt, lo=0, hi=20),
        line_mm=_numbers(r, t, "line_mm", pt, 2, lo=0.2, hi=10),
        grey=_numbers(r, t, "grey", pt, 2, lo=0, hi=1),
        steer_mm=r.num(t, "steer_mm", pt, lo=0, hi=60),
        tilt_deg=r.num(t, "tilt_deg", pt, lo=-45, hi=45, default=0.0),
    )
    hs = r.get(d, "high_speed", pd, dict) or {}
    mm = r.get(d, "memento_mori", pd, dict) or {}
    pm = f"{pd}.memento_mori"
    dash = DashboardConfig(
        rpm_segments=r.num(d, "rpm_segments", pd, int, lo=1, hi=40),
        gear_dim=r.num(d, "gear_dim", pd, lo=0, hi=1),
        fan_images=[_repo_path(f) for f in fans],
        rpm_on=path(img, "rpm_on", pi),
        rpm_off=path(img, "rpm_off", pi),
        arrow=path(img, "arrow", pi),
        tunnel=tunnel,
        high_speed_image=path(hs, "image", f"{pd}.high_speed"),
        normal_out_kmh=_numbers(r, hs, "normal_out_kmh", f"{pd}.high_speed", 2, lo=0, hi=1000),
        high_speed_kmh=_numbers(r, hs, "fade_in_kmh", f"{pd}.high_speed", 2, lo=0, hi=1000),
        memento_text=r.get(mm, "text", pm, str),
        memento_kmh=_numbers(r, mm, "fade_kmh", pm, 2, lo=0, hi=1000),
        memento_speed_mm_s=r.num(mm, "speed_mm_s", pm, lo=0, hi=1000),
        memento_alpha=_numbers(r, mm, "alpha", pm, 2, lo=0, hi=1),
    )
    _rising(r, dash.normal_out_kmh, f"{pd}.high_speed.normal_out_kmh")
    _rising(r, dash.high_speed_kmh, f"{pd}.high_speed.fade_in_kmh")
    _rising(r, dash.memento_kmh, f"{pm}.fade_kmh")

    st = r.get(s, "stall", P, dict) or {}
    hint = r.get(s, "hint", P, dict) or {}
    sb = r.get(s, "standby", P, dict) or {}
    ps = f"{P}.standby"
    ss = r.get(sb, "screensaver", ps, dict) or {}
    pss = f"{ps}.screensaver"
    return TvConfig(
        mode=mode,
        visible_px=vis,
        visible_mm=_numbers(r, s, "visible_mm", P, 2, lo=10, hi=2000),
        blink_hz=r.num(s, "blink_hz", P, lo=0.2, hi=20),
        program=Path(r.get(s, "program", P, str) or "."),
        font_mono=path(fonts, "mono", f"{P}.fonts"),
        font_serif=path(fonts, "serif", f"{P}.fonts"),
        dashboard=dash,
        stall_show_s=r.num(st, "show_s", f"{P}.stall", lo=0, hi=60),
        confetti_s=r.num(st, "confetti_s", f"{P}.stall", lo=0, hi=60),
        hint_text=r.get(hint, "text", f"{P}.hint", str),
        hint_s=r.num(hint, "show_s", f"{P}.hint", lo=0, hi=60),
        standby=StandbyTvConfig(
            static_s=r.num(sb, "static_s", ps, lo=0, hi=10),
            card_s=r.num(sb, "card_s", ps, lo=0, hi=30),
            screensaver_image=path(ss, "image", pss, default=None),
            screensaver_height_mm=r.num(ss, "height_mm", pss, lo=1, hi=200),
            screensaver_speed_mm_s=r.num(ss, "speed_mm_s", pss, lo=0, hi=500),
        ),
    )


def _repo_path(p: str | None) -> Path | None:
    """Pfad relativ zum Repo. Fehlende Dateien sind kein Konfigurationsfehler: Der Ton
    fällt dann weg, das Programm startet trotzdem."""
    if p is None:
        return None
    path = Path(p)
    return path if path.is_absolute() else DEFAULT_PATH.parent / path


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

    def n(d, key, path, lo=0.0, hi=None, typ=float):
        return r.num(d, key, path, typ, lo=lo, hi=hi)

    e = r.get(s, "engine", P, dict) or {}
    pe = f"{P}.engine"
    script = r.get(e, "script", pe, str)
    script_path = _repo_path(script) or Path(".")
    engine = EngineConfig(
        script=script_path,
        node=r.get(e, "node", pe, str),
        fluid_steps=n(e, "fluid_steps", pe, 0, 16, int),
        frequency_scale=n(e, "frequency_scale", pe, 0.3, 2),
        target_latency=n(e, "target_latency", pe, 0.01, 0.5),
        audio_latency=n(e, "audio_latency", pe, 0.005, 0.5),
        volume=n(e, "volume", pe, 0, 4),
    )

    v = r.get(s, "vehicle", P, dict) or {}
    pv = f"{P}.vehicle"
    vehicle = VehicleConfig(**{k: n(v, k, pv, 1e-6) for k in (
        "mass_kg", "drag_coefficient", "frontal_area_m2", "diff_ratio", "tire_radius_m",
        "rolling_resistance_n", "max_clutch_torque_nm")})

    gears = r.get(s, "gear_ratios", P, list) or []
    if not (1 <= len(gears) <= 8 and all(isinstance(g, (int, float)) and not isinstance(g, bool)
                                         and g > 0 for g in gears)):
        r.err(f"{P}.gear_ratios", "erwartet 1 bis 8 positive Zahlen")
        gears = []
    elif any(b >= a for a, b in zip(gears, gears[1:])):
        r.err(f"{P}.gear_ratios", "muss von Gang zu Gang fallen")

    st = r.get(s, "start", P, dict) or {}
    ps = f"{P}.start"
    sk = r.get(s, "skid", P, dict) or {}
    d = DriveConfig(
        engine=engine, vehicle=vehicle, gear_ratios=[float(g) for g in gears],
        max_brake=n(s, "max_brake", P, 0.1),
        start=StartConfig(
            throttle=n(st, "throttle", ps, 0, 1), running_rpm=n(st, "running_rpm", ps, 1),
            min_crank_s=n(st, "min_crank_s", ps, 0, 5), timeout_s=n(st, "timeout_s", ps, 0.5, 20)),
        idle_rpm=n(s, "idle_rpm", P, 1), launch_kmh=n(s, "launch_kmh", P),
        shift_time_s=n(s, "shift_time_s", P, 0, 1), shift_blip=n(s, "shift_blip", P, 0, 1),
        warn_rpm=n(s, "warn_rpm", P), stall_rpm=n(s, "stall_rpm", P), max_rpm=n(s, "max_rpm", P),
        limiter_hold_s=n(s, "limiter_hold_s", P, hi=5),
        idle_timeout_s=n(s, "idle_timeout_s", P, lo=1),
        skid=SkidConfig(
            steer_rate=r.num(sk, "steer_rate", f"{P}.skid", lo=0.01),
            accel=r.num(sk, "accel", f"{P}.skid", lo=0.01),
            brake=r.num(sk, "brake", f"{P}.skid", lo=0.01),
            min_kmh=r.num(sk, "min_kmh", f"{P}.skid", lo=0),
            drift_release=r.num(sk, "drift_release", f"{P}.skid", lo=0, hi=1),
        ),
        hint_steer=r.num(s, "hint_steer", P, lo=0.01, hi=2, default=0.15),
    )
    if None not in (d.stall_rpm, d.warn_rpm, d.idle_rpm, d.max_rpm):
        if not d.stall_rpm < d.idle_rpm < d.max_rpm:
            r.err(f"{P}.idle_rpm", "Reihenfolge muss stall_rpm < idle_rpm < max_rpm sein")
        if not d.stall_rpm < d.warn_rpm < d.max_rpm:
            r.err(f"{P}.warn_rpm", "muss zwischen stall_rpm und max_rpm liegen")
    if None not in (d.start.running_rpm, d.stall_rpm) and d.start.running_rpm <= d.stall_rpm:
        r.err(f"{ps}.running_rpm", "muss über stall_rpm liegen")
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
