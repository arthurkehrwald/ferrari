"""Einstiegspunkt:  python -m ferrari [--config PFAD] [-v]

Geräte verbinden, Lautstärken über die Drehgeber steuern und speichern, Fahrsimulation
(Standby/Fahrt, Meilenstein 1), Ventilatoren (Meilenstein 2), Motorsound aus engine-sim und
Samples (Meilenstein 3). Die Anzeige kommt mit den nächsten Meilensteinen.
"""
from __future__ import annotations

import argparse
import logging
import queue
import signal
import sys
import time

from . import config as config_mod
from . import devices as ev
from .audio import Mixer
from .devices.pico import Pico
from .devices.relay import Relay
from .devices.wheel import Wheel
from .drive import DRIVING, Drive
from .engine import create_engine
from .fans import Fans
from .persist import DEFAULTS, Store
from .sdnotify import notify
from .sounds import Sounds, init_mixer

log = logging.getLogger("ferrari")

TICK_S = 1 / 50
MAX_DT = 0.1        # nach einem Hänger springt das Auto nicht
STATUS_S = 1.0      # Statuszeile im Debug-Log


def fans_enabled(cfg, pico) -> bool:
    """Schalter "Ventilatoren An/Aus": geschlossen = aus. Offen, nicht verdrahtet oder Pico
    nicht verbunden = an."""
    if cfg.fans.switch is None or not pico.configured:
        return True   # pico.state hält nach einem Verbindungsverlust den alten Stand
    return not pico.state.get(cfg.fans.switch, False)


def update_fans(fans, relay, pico, drive, cfg, dt):
    st = drive.car_state
    stages = fans.update(dt, st.speed_kmh if st else None, fans_enabled(cfg, pico))
    for i, s in enumerate(stages):
        relay.set_fan(i, s)   # sendet nur bei einer Änderung der Maske


def status_line(drive, fans) -> str:
    """Statuszeile für das Debug-Log (-v) und tools/dash.py."""
    st = drive.car_state
    eng = drive.car.engine
    load = ""
    if hasattr(eng, "stats"):
        s = eng.stats()
        phys = "pausiert" if eng.paused else f"{s['physics_load'] * 100:3.0f} %"
        load = f"  Physik {phys}  Aussetzer {eng.audio.dropouts}"
    if drive.mode == DRIVING and st:
        return (f"{st.speed_kmh:3.0f} km/h  Gang {st.gear_label}  {st.rpm:4.0f} U/min"
                f"{'  ANLASSEN' if st.starting else ''}"
                f"{'  HOCHSCHALTEN' if st.limiter else ''}"
                f"{'  RUNTERSCHALTEN' if st.stall_warning else ''}"
                f"  Leerlauf {drive.idle_s:2.0f} s  Ventilatoren {fans.stages}{load}")
    return f"Standby  {drive.car.rpm:4.0f} U/min{load}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ferrari")
    ap.add_argument("--config", default=config_mod.DEFAULT_PATH)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        # systemd/journald setzt selbst einen Zeitstempel
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        cfg = config_mod.load(args.config)
    except config_mod.ConfigError as e:
        log.error("%s", e)
        return 2

    defaults = dict(DEFAULTS, volume=dict(cfg.audio.default_volume))
    store = Store(cfg.persist.path, cfg.persist.save_delay_s, defaults)
    mixer = Mixer(cfg.audio.sinks)
    for ch in ("music", "effects"):
        mixer.set_volume(ch, store.get("volume", ch))

    engine = create_engine(cfg.drive, cfg.audio.sinks["effects"])
    sounds = Sounds(cfg.sounds, init_mixer(cfg.audio.sinks["effects"]))
    drive = Drive(cfg, store, engine)
    fans = Fans(cfg.fans, len(cfg.relay.fans))
    events: queue.Queue = queue.Queue()
    wheel = Wheel(cfg.wheel, events)
    pico = Pico(cfg.pico, events)
    relay = Relay(cfg.relay, events)
    threads = [wheel, pico, relay]
    for t in threads:
        t.start()

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    encoder_rest: dict[str, int] = {}
    volume_of = {"music_volume": "music", "effects_volume": "effects"}

    notify("READY=1")
    log.info("läuft (Konfiguration %s)", cfg.source)
    last = time.monotonic()
    next_status = last
    try:
        while running:
            deadline = time.monotonic() + TICK_S
            while True:
                try:
                    e = events.get(timeout=max(0.0, deadline - time.monotonic()))
                except queue.Empty:
                    break
                drive.handle(e)
                if isinstance(e, ev.EncoderTurned) and e.name in volume_of:
                    # Rohschritte zu Raststufen, Rest für die nächste Bewegung merken
                    n = encoder_rest.get(e.name, 0) + e.steps
                    detents = int(n / cfg.audio.encoder_steps_per_detent)
                    encoder_rest[e.name] = n - detents * cfg.audio.encoder_steps_per_detent
                    if detents:
                        ch = volume_of[e.name]
                        vol = round(max(0.0, min(1.0, store.get("volume", ch)
                                                 + detents * cfg.audio.volume_step)), 3)
                        store.set("volume", ch, vol)
                        mixer.set_volume(ch, vol)
                        log.info("Lautstärke %s: %.0f %%", ch, vol * 100)
                elif isinstance(e, (ev.AnalogChanged, ev.WheelButton)):
                    log.debug("%s", e)  # bei offenen Eingängen sehr viele
                else:
                    log.info("%s", e)
            now = time.monotonic()
            dt = min(now - last, MAX_DT)
            for e in drive.tick(dt, wheel.state):  # protokolliert selbst
                sounds.handle(e)
            sounds.update(dt, drive.car_state)
            last = now
            update_fans(fans, relay, pico, drive, cfg, dt)
            if log.isEnabledFor(logging.DEBUG) and now >= next_status:
                next_status = now + STATUS_S
                log.debug("%s", status_line(drive, fans))
            store.tick()
            notify("WATCHDOG=1")
    finally:
        notify("STOPPING=1")
        log.info("beende")
        # Ventilatoren gleich aus, nicht erst nach dem Firmware-Timeout (1 s). Der Fernseher
        # bleibt an.
        for i in range(len(cfg.relay.fans)):
            relay.set_fan(i, 0)
        store.flush()
        for t in threads:
            t.stop()
        sounds.close()
        engine.close()
        for t in threads:
            t.join(timeout=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
