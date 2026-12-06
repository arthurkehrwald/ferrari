"""Vorschau des Fernsehers ohne Pi und ohne Geräte.

    python -m ferrari.tv.preview --speed 98 --gear 4 --rpm 3000 --fans 2 -o a.png
    python -m ferrari.tv.preview --scene standby --now 23:59 -o b.png
    python -m ferrari.tv.preview                 # Fenster, mit Tasten steuern (siehe HELP)

PNGs werden auf das Seitenverhältnis des Glases entzerrt (die Pixel von 720x576 sind auf der
Röhre nicht quadratisch), sehen also aus wie auf dem Fernseher.
"""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sys
import time

HELP = ("↑/↓ Gas/Bremse  ←/→ Lenken  0-6 Gang  u Begrenzer  d Untertourig  f Lüfterstufe  "
        "s Abwürgen (S: 10. Mal)  i Fahrt/Standby  h Hinweis  t +1 h  Esc Ende")


def parse_now(s: str | None) -> dt.datetime:
    now = dt.datetime.now()
    if not s:
        return now
    if "T" in s or "-" in s:
        return dt.datetime.fromisoformat(s)
    h, m, sec = (int(x) for x in (s.split(":") + ["0"])[:3])
    return now.replace(hour=h, minute=m, second=sec, microsecond=0)


def save_png(surf, screen, path: str):
    import pygame
    w = round(surf.get_width() / screen.xstretch)
    pygame.image.save(pygame.transform.smoothscale(surf, (w, surf.get_height())), path)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m ferrari.tv.preview")
    ap.add_argument("--config", default=None)
    ap.add_argument("--program", help="tv.yaml statt tv.program aus der Konfiguration")
    ap.add_argument("--scene", choices=["drive", "standby", "stall"], default="drive")
    ap.add_argument("--speed", type=float, default=0)
    ap.add_argument("--rpm", type=float, default=950)
    ap.add_argument("--gear", type=int, default=0)
    ap.add_argument("--fans", type=int, default=0)
    ap.add_argument("--steer", type=float, default=0)
    ap.add_argument("--warn", choices=["up", "down"])
    ap.add_argument("--count", type=int, default=7, help="Abwürg-Zähler für --scene stall")
    ap.add_argument("--now", help="Uhrzeit (HH:MM oder ISO) für das Programm")
    ap.add_argument("--time", type=float, default=1.0,
                    help="so viele Sekunden vor dem Bild simulieren (Tunnel, Konfetti, Ablauf)")
    ap.add_argument("-o", "--out", help="PNG schreiben statt Fenster")
    args = ap.parse_args(argv)

    if args.out:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    import pygame

    from .. import config as config_mod
    from . import Tv, TvInput
    from .display import open_display

    cfg = config_mod.load(args.config or config_mod.DEFAULT_PATH)
    if args.program:
        cfg.tv.program = config_mod.Path(args.program)
    pygame.display.init()
    if args.out:
        surf = pygame.display.set_mode(cfg.tv.mode)
    else:
        surf = open_display(cfg.tv, window=True)
        if surf is None:
            return 1
    wall = parse_now(args.now)
    tv = Tv(cfg)
    driving = args.scene == "drive"
    inp = dict(driving=driving, speed_kmh=args.speed, rpm=args.rpm, gear=args.gear,
               fan_stage=args.fans, steer=args.steer, limiter=args.warn == "up",
               stall_warning=args.warn == "down")

    def view(t):
        return TvInput(now=t, wall=wall + dt.timedelta(seconds=t - t0), **inp)

    t0 = time.monotonic()
    if args.scene == "stall":
        from ..drive import Stalled
        tv.handle(Stalled(args.count))
    if args.out:
        # Feste Schritte, damit die Ausgabe nicht von der Rechenzeit abhängt
        step = 1 / 50
        n = max(1, round(args.time / step))
        for i in range(n):
            tv.update(step, view(t0 + i * step))
            time.sleep(0.002)               # dem Video-Decoder Zeit lassen
        tv.draw(surf, t0 + n * step)
        save_png(surf, tv.screen, args.out)
        tv.close()
        print(args.out)
        return 0

    print(HELP)
    clock = pygame.time.Clock()
    last = time.monotonic()
    try:
        while True:
            for e in pygame.event.get():
                if e.type == pygame.QUIT or e.type == pygame.KEYDOWN and e.key == pygame.K_ESCAPE:
                    return 0
                if e.type != pygame.KEYDOWN:
                    continue
                k = e.unicode
                if k.isdigit():
                    inp["gear"] = int(k)
                elif k == "u":
                    inp["limiter"] = not inp["limiter"]
                elif k == "d":
                    inp["stall_warning"] = not inp["stall_warning"]
                elif k == "f":
                    inp["fan_stage"] = (inp["fan_stage"] + 1) % 4
                elif k in ("s", "S"):
                    from ..drive import Stalled
                    tv.handle(Stalled(10 if k == "S" else 7))
                    inp["driving"] = False
                elif k == "i":
                    inp["driving"] = not inp["driving"]
                elif k == "h":
                    from ..drive import ControlsInStandby
                    tv.handle(ControlsInStandby())
                elif k == "t":
                    wall += dt.timedelta(hours=1)
            keys = pygame.key.get_pressed()
            now = time.monotonic()
            d = min(0.1, now - last)
            last = now
            if keys[pygame.K_UP]:
                inp["speed_kmh"] = min(330, inp["speed_kmh"] + 60 * d)
            elif keys[pygame.K_DOWN]:
                inp["speed_kmh"] = max(0, inp["speed_kmh"] - 120 * d)
            inp["steer"] = (-1 if keys[pygame.K_LEFT] else 0) + (1 if keys[pygame.K_RIGHT] else 0)
            inp["rpm"] = 1000 + (inp["speed_kmh"] * 40) % 8000
            tv.update(d, view(now))
            tv.draw(surf, now)
            pygame.display.flip()
            clock.tick(50)
    finally:
        tv.close()


if __name__ == "__main__":
    sys.exit(main())
