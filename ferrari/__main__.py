"""Einstiegspunkt:  python -m ferrari [--config PFAD] [-v]

Takt, Signale und Watchdog. Das Auto selbst steckt in app.App: Geräte, Lautstärken,
Fahrsimulation (M1), Ventilatoren (M2), Motorsound und Samples (M3), CD-Spieler und
LED-Matrix (M4). Der Fernseher kommt mit Meilenstein 5.
"""
from __future__ import annotations

import argparse
import logging
import signal
import sys
import time

from . import config as config_mod
from .app import App
from .sdnotify import notify

log = logging.getLogger("ferrari")

TICK_S = 1 / 50
MAX_DT = 0.1        # nach einem Hänger springt das Auto nicht
STATUS_S = 1.0      # Statuszeile im Debug-Log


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

    app = App(cfg)
    app.start()

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    notify("READY=1")
    log.info("läuft (Konfiguration %s)", cfg.source)
    last = time.monotonic()
    next_status = last
    try:
        while running:
            for e in app.pending_events(timeout=max(0.0, last + TICK_S - time.monotonic())):
                app.handle(e)
            now = time.monotonic()
            app.tick(min(now - last, MAX_DT))
            last = now
            if log.isEnabledFor(logging.DEBUG) and now >= next_status:
                next_status = now + STATUS_S
                log.debug("%s", app.status_line())
            notify("WATCHDOG=1")
    finally:
        notify("STOPPING=1")
        log.info("beende")
        app.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
