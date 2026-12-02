"""Das ganze Auto ohne Takt und Bildschirm: Geräte, Simulation, Ton, CD, Anzeigen.

Der Dienst (__main__.py) und die Testanzeige (tools/dash.py) nutzen dieselbe App. Wer sie
betreibt, holt Ereignisse ab (`pending_events`), gibt sie an `handle()` und ruft einmal pro
Durchlauf `tick(dt)` auf. Ab Meilenstein 5 macht das die pygame-Schleife.
"""
from __future__ import annotations

import logging
import queue
import time

from . import devices as ev
from .audio import Mixer
from .cdplayer import CdPlayer, cd_leds
from .config import CD_LED_OUTPUTS, Config
from .devices.matrix import Matrix
from .devices.pico import Pico
from .devices.relay import Relay
from .devices.wheel import Wheel
from .drive import DRIVING, Drive
from .engine import create_engine
from .fans import Fans
from .marquee import Marquee
from .persist import DEFAULTS, Store
from .scanner import Scanner
from .sounds import Sounds, init_mixer

log = logging.getLogger("ferrari")

VOLUME_ENCODERS = {"music_volume": "music", "effects_volume": "effects"}


def matrix_text(st) -> str | None:
    """Was die Matrix zeigt: Interpret und Titel, sonst "Track n", ohne Musik None
    (dann das Lauflicht)."""
    if not st.playing:
        return None
    if st.title and st.performer:
        return f"{st.performer} - {st.title}"
    if st.title or st.performer:
        return st.title or st.performer
    return f"Track {st.track}"


class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.store = Store(cfg.persist.path, cfg.persist.save_delay_s,
                           dict(DEFAULTS, volume=dict(cfg.audio.default_volume)))
        self.mixer = Mixer(cfg.audio.sinks)
        for ch in ("music", "effects"):
            self.mixer.set_volume(ch, self.store.get("volume", ch))
        effects = cfg.audio.sinks["effects"]
        self.engine = create_engine(cfg.drive, effects)
        self.sounds = Sounds(cfg.sounds, init_mixer(effects))
        self.drive = Drive(cfg, self.store, self.engine)
        self.fans = Fans(cfg.fans, len(cfg.relay.fans))
        self.events: queue.Queue = queue.Queue()
        self.wheel = Wheel(cfg.wheel, self.events)
        self.pico = Pico(cfg.pico, self.events)
        self.relay = Relay(cfg.relay, self.events)
        self.cd = CdPlayer(cfg.cd, self.events, cfg.audio.sinks["music"])
        self.matrix = Matrix(cfg.matrix)
        self.marquee = Marquee(cfg.matrix.width, cfg.matrix.scroll_px_s,
                               cfg.matrix.scroll_pause_s)
        self.scanner = Scanner(cfg.matrix.width, cfg.matrix.scanner)
        self.matrix_frame = bytes(cfg.matrix.width)
        self._threads = [self.wheel, self.pico, self.relay, self.cd, self.matrix]
        self._encoder_rest: dict[str, int] = {}
        self._leds: dict[str, bool] = {}

    def start(self):
        for t in self._threads:
            t.start()

    # --- Eingaben -----------------------------------------------------------------------

    def pending_events(self, timeout: float = 0.0):
        """Alle wartenden Ereignisse. Mit timeout wird bis dahin auf weitere gewartet
        (Takt der Schleife ohne pygame)."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                yield self.events.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return

    def handle(self, e):
        self.drive.handle(e)
        if isinstance(e, ev.EncoderTurned) and e.name in VOLUME_ENCODERS:
            self._volume(VOLUME_ENCODERS[e.name], e.steps)
        elif isinstance(e, ev.ButtonPressed) and e.name in ("next", "prev", "eject"):
            log.info("%s", e)
            getattr(self.cd, e.name)()
        elif isinstance(e, (ev.AnalogChanged, ev.WheelButton)):
            log.debug("%s", e)  # bei offenen Eingängen sehr viele
        else:
            log.info("%s", e)

    def _volume(self, ch: str, steps: int):
        """Rohschritte zu Raststufen, Rest für die nächste Bewegung merken."""
        per = self.cfg.audio.encoder_steps_per_detent
        name = f"{ch}_volume"
        n = self._encoder_rest.get(name, 0) + steps
        detents = int(n / per)
        self._encoder_rest[name] = n - detents * per
        if detents:
            vol = round(max(0.0, min(1.0, self.store.get("volume", ch)
                                     + detents * self.cfg.audio.volume_step)), 3)
            self.store.set("volume", ch, vol)
            self.mixer.set_volume(ch, vol)
            log.info("Lautstärke %s: %.0f %%", ch, vol * 100)

    # --- Takt ---------------------------------------------------------------------------

    def tick(self, dt: float):
        for e in self.drive.tick(dt, self.wheel.state):  # protokolliert selbst
            self.sounds.handle(e)
        self.sounds.update(dt, self.drive.car_state)
        self.update_fans(dt)
        now = time.monotonic()
        st = self.cd.state
        green, red = cd_leds(st, now, self.cfg.cd.eject_blink_s, self.cfg.cd.blink_hz)
        self._set_led(CD_LED_OUTPUTS[0], green)
        self._set_led(CD_LED_OUTPUTS[1], red)
        text = matrix_text(st)
        self.matrix_frame = (self.marquee.frame(text, now) if text is not None
                             else self.scanner.frame(now))
        self.matrix.show(self.matrix_frame)
        self.store.tick()

    def _set_led(self, name: str, on: bool):
        if self._leds.get(name) != on:
            self._leds[name] = on
            self.pico.set_output(name, on)   # stellt den Zustand nach Neuverbinden selbst her

    @property
    def leds(self) -> dict[str, bool]:
        return dict(self._leds)

    def fans_enabled(self) -> bool:
        """Schalter "Ventilatoren An/Aus": geschlossen = aus. Offen, nicht verdrahtet oder
        Pico nicht verbunden = an."""
        if self.cfg.fans.switch is None or not self.pico.configured:
            return True   # pico.state hält nach einem Verbindungsverlust den alten Stand
        return not self.pico.state.get(self.cfg.fans.switch, False)

    def update_fans(self, dt: float):
        st = self.drive.car_state
        stages = self.fans.update(dt, st.speed_kmh if st else None, self.fans_enabled())
        for i, s in enumerate(stages):
            self.relay.set_fan(i, s)   # sendet nur bei einer Änderung der Maske

    def status_line(self) -> str:
        """Statuszeile für das Debug-Log (-v)."""
        drive, st = self.drive, self.drive.car_state
        eng = drive.car.engine
        load = ""
        if hasattr(eng, "stats"):
            s = eng.stats()
            phys = "pausiert" if eng.paused else f"{s['physics_load'] * 100:3.0f} %"
            load = f"  Physik {phys}  Aussetzer {eng.audio.dropouts}"
        cd = self.cd.state
        music = (f"  CD Track {cd.track}/{cd.tracks} {cd.read_frac * 100:3.0f} % gelesen"
                 if cd.playing else f"  CD {cd.status}")
        if drive.mode == DRIVING and st:
            return (f"{st.speed_kmh:3.0f} km/h  Gang {st.gear_label}  {st.rpm:4.0f} U/min"
                    f"{'  ANLASSEN' if st.starting else ''}"
                    f"{'  HOCHSCHALTEN' if st.limiter else ''}"
                    f"{'  RUNTERSCHALTEN' if st.stall_warning else ''}"
                    f"  Leerlauf {drive.idle_s:2.0f} s  Ventilatoren {self.fans.stages}"
                    f"{load}{music}")
        return f"Standby  {drive.car.rpm:4.0f} U/min{load}{music}"

    # --- Beenden ------------------------------------------------------------------------

    def close(self):
        # Ventilatoren gleich aus, nicht erst nach dem Firmware-Timeout (1 s). Der Fernseher
        # bleibt an.
        for i in range(len(self.cfg.relay.fans)):
            self.relay.set_fan(i, 0)
        self.store.flush()
        for t in self._threads:
            t.stop()
        self.sounds.close()
        self.engine.close()
        self.cd.close()
        self.matrix.close()
        for t in self._threads:
            t.join(timeout=1)
