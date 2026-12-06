"""Einstiegspunkt:  python -m ferrari [--config PFAD] [-v] [--window | --no-tv]

Takt, Signale und Watchdog. Das Auto selbst steckt in app.App: Geräte, Lautstärken,
Fahrsimulation (M1), Ventilatoren (M2), Motorsound und Samples (M3), CD-Spieler und
LED-Matrix (M4), Fernseher (M5).

Mit Fernseher gibt flip() den Takt vor: Es wartet auf den Bildwechsel der Röhre (VSync, 50 Hz).
Ohne Fernseher oder ohne VSync wartet die Schleife selbst auf 50 Hz.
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
    tv = ap.add_mutually_exclusive_group()
    tv.add_argument("--window", action="store_true",
                    help="Fernseher als Fenster (Entwicklung am PC)")
    tv.add_argument("--no-tv", action="store_true", help="ohne Fernseher")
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

    display = None
    if not args.no_tv:
        from .tv.display import open_display
        display = open_display(cfg.tv, window=args.window)

    app = App(cfg, display)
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
    next_status = last + STATUS_S
    frames = 0
    try:
        while running:
            for e in app.pending_events():
                app.handle(e)
            if display is not None:
                running = pump_pygame(app, args.window) and running
            now = time.monotonic()
            app.tick(min(now - last, MAX_DT))
            last = now
            if display is not None:
                import pygame
                app.draw()
                pygame.display.flip()       # wartet mit VSync auf den Bildwechsel
            frames += 1
            if now >= next_status:
                app.fps = frames / (now - next_status + STATUS_S)
                frames = 0
                next_status = now + STATUS_S
                if log.isEnabledFor(logging.DEBUG):
                    log.debug("%s", app.status_line())
            notify("WATCHDOG=1")
            # Ohne VSync (oder ohne Fernseher) selbst auf 50 Hz warten
            spare = now + TICK_S - time.monotonic()
            if spare > TICK_S * 0.25:
                time.sleep(spare)
    finally:
        notify("STOPPING=1")
        log.info("beende")
        app.close()
    return 0


def pump_pygame(app: App, window: bool) -> bool:
    """pygame-Ereignisse: Tastatur am Pi, Fenster schließen. False = beenden."""
    import pygame
    for e in pygame.event.get():
        if e.type == pygame.QUIT and window:
            return False
        if e.type == pygame.KEYDOWN and e.unicode:
            app.key(e.unicode)
    return True


if __name__ == "__main__":
    sys.exit(main())
