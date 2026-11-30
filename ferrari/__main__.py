"""Einstiegspunkt:  python -m ferrari [--config PFAD] [-v]

Geräte verbinden, Lautstärken über die Drehgeber steuern und speichern, Fahrsimulation
(Standby/Fahrt, Meilenstein 1), Ventilatoren (Meilenstein 2). Ton und Anzeige kommen mit den
nächsten Meilensteinen.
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
from .fans import Fans
from .persist import DEFAULTS, Store
from .sdnotify import notify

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

    drive = Drive(cfg, store)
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
            drive.tick(dt, wheel.state)  # protokolliert selbst
            last = now
            update_fans(fans, relay, pico, drive, cfg, dt)
            if log.isEnabledFor(logging.DEBUG) and now >= next_status:
                next_status = now + STATUS_S
                st = drive.car_state
                if drive.mode == DRIVING and st:
                    log.debug("%3.0f km/h  Gang %s  %4.0f U/min%s%s  Leerlauf %2.0f s  "
                              "Ventilatoren %s",
                              st.speed_kmh, st.gear_label, st.rpm,
                              "  HOCHSCHALTEN" if st.limiter else "",
                              "  RUNTERSCHALTEN" if st.stall_warning else "", drive.idle_s,
                              fans.stages)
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
        for t in threads:
            t.join(timeout=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
