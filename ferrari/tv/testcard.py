"""Testbild zum Einmessen des Fernsehers. Der Dienst muss gestoppt sein:

    systemctl --user stop ferrari
    ssh -t ferrari@ferrari.local 'cd ferrari && .venv/bin/python -m ferrari.tv.testcard'

1. Mit Tab die Kante wählen (links, oben, rechts, unten) und mit den Pfeiltasten verschieben,
   bis der weiße Rahmen genau am Rand des sichtbaren Bildes sitzt ([ / ] ändert die Schrittweite).
2. Mit dem Lineal ein Kästchen des Rasters messen und mit w/W bzw. h/H die Breite bzw. Höhe
   des sichtbaren Bereichs in mm so ändern, dass die Kästchen 10 mm groß sind. Dann ist auch
   der Kreis rund.
3. Enter: Werte für config.yaml ausgeben. q: beenden ohne Ausgabe.

Bedient wird über das Terminal (SSH) oder eine Tastatur am Pi.
"""
from __future__ import annotations

import argparse
import os
import select
import sys
import termios
import tty

EDGES = ("links", "oben", "rechts", "unten")
GRID_MM = 10


class TermKeys:
    """Tasten aus dem Terminal ohne Enter (cbreak), Pfeiltasten als 'up', 'down', ..."""

    ARROWS = {"A": "up", "B": "down", "C": "right", "D": "left"}

    def __init__(self):
        self.fd = sys.stdin.fileno() if sys.stdin.isatty() else None
        self.old = None
        if self.fd is not None:
            self.old = termios.tcgetattr(self.fd)
            tty.setcbreak(self.fd)

    def read(self) -> list[str]:
        if self.fd is None:
            return []
        keys = []
        while select.select([self.fd], [], [], 0)[0]:
            data = os.read(self.fd, 64).decode(errors="ignore")
            i = 0
            while i < len(data):
                if data[i] == "\x1b" and data[i + 1:i + 2] == "[" and i + 2 < len(data):
                    keys.append(self.ARROWS.get(data[i + 2], ""))
                    i += 3
                else:
                    keys.append(data[i])
                    i += 1
        return keys

    def close(self):
        if self.old is not None:
            termios.tcsetattr(self.fd, termios.TCSADRAIN, self.old)


def draw(surf, screen, edge: int, step: int, font):
    import pygame
    from .assets import grey
    sc = screen
    surf.fill((0, 0, 0))
    w, h = surf.get_size()
    # Rand des ganzen Bildes (Overscan sichtbar machen)
    pygame.draw.rect(surf, grey(0.4), (0, 0, w, h), 2)
    for i in range(0, max(w, h), 40):
        surf.fill(grey(0.25), (i, 0, 2, 6))
        surf.fill(grey(0.25), (0, i, 6, 2))
    # Raster alle 10 mm
    v = sc.visible
    x = 0.0
    while x <= sc.mm_w + 1e-6:
        surf.fill(grey(0.45 if round(x) % 50 else 0.75), (round(sc.x(x)) - 1, v.top, 2, v.h))
        x += GRID_MM
    y = 0.0
    while y <= sc.mm_h + 1e-6:
        surf.fill(grey(0.45 if round(y) % 50 else 0.75), (v.left, round(sc.y(y)) - 1, v.w, 2))
        y += GRID_MM
    # Kreis 60 mm, Mittelkreuz
    r = 30
    pygame.draw.ellipse(surf, grey(1), pygame.Rect(0, 0, sc.w(2 * r), sc.h(2 * r)).move(
        round(sc.x(sc.mm_w / 2 - r)), round(sc.y(sc.mm_h / 2 - r))), 3)
    # Linienstärken waagerecht: 1-px-Linien flimmern im Zeilensprung
    lx, ly = round(sc.x(8)), round(sc.y(12))
    for i, t in enumerate((1, 2, 3, 4, 6)):
        yy = ly + i * 26
        surf.fill(grey(1), (lx, yy, sc.w(25), t))
        surf.blit(font.render(f"{t} px", True, grey(1)), (lx + sc.w(27), yy - 6))
    # Graustufen
    gx, gy = round(sc.x(sc.mm_w - 58)), round(sc.y(sc.mm_h - 14))
    for i in range(10):
        surf.fill(grey(i / 9), (gx + i * sc.w(5), gy, sc.w(5), sc.h(8)))
    # Sichtbarer Bereich: gewählte Kante dick
    for i, rect in enumerate(((v.left, v.top, 3, v.h), (v.left, v.top, v.w, 3),
                              (v.right - 3, v.top, 3, v.h), (v.left, v.bottom - 3, v.w, 3))):
        surf.fill(grey(1) if i != edge else (255, 255, 255), rect)
        if i == edge:
            big = pygame.Rect(rect).inflate(8 if i in (0, 2) else 0, 8 if i in (1, 3) else 0)
            surf.fill((255, 255, 255), big)
    lines = [f"visible_px: [{v.x}, {v.y}, {v.w}, {v.h}]",
             f"visible_mm: [{sc.mm_w:g}, {sc.mm_h:g}]",
             f"Kante {EDGES[edge]}, Schritt {step} px"]
    for i, t in enumerate(lines):
        img = font.render(t, True, grey(1), (0, 0, 0))
        surf.blit(img, img.get_rect(center=(w // 2, round(sc.y(sc.mm_h * 0.68)) + i * 22)))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ferrari.tv.testcard")
    ap.add_argument("--config", default=None)
    ap.add_argument("--window", action="store_true", help="als Fenster (PC)")
    args = ap.parse_args(argv)

    from .. import config as config_mod
    from .display import Screen, open_display
    cfg = config_mod.load(args.config or config_mod.DEFAULT_PATH)
    surf = open_display(cfg.tv, window=args.window)
    if surf is None:
        print("Kein Display. Läuft der Dienst noch? systemctl --user stop ferrari")
        return 1
    import pygame
    pygame.font.init()
    font = pygame.font.Font(str(cfg.tv.font_mono), 20)
    vis = list(cfg.tv.visible_px)
    mm = list(cfg.tv.visible_mm)
    edge, step = 0, 2
    keys = TermKeys()
    print(__doc__.split("\n\n", 2)[2] if keys.fd is not None else "Keine Tastatur im Terminal")
    W, H = cfg.tv.mode
    result = None
    try:
        while result is None:
            ks = keys.read()
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    ks.append("q")
                elif e.type == pygame.KEYDOWN:
                    name = {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left",
                            pygame.K_RIGHT: "right", pygame.K_RETURN: "\n",
                            pygame.K_TAB: "\t"}.get(e.key, e.unicode)
                    ks.append(name)
            for k in ks:
                x0, y0, x1, y1 = vis[0], vis[1], vis[0] + vis[2], vis[1] + vis[3]
                d = {"left": -step, "right": step, "up": -step, "down": step}.get(k, 0)
                if k == "\t":
                    edge = (edge + 1) % 4
                elif k in ("[", "]"):
                    step = max(1, step // 2) if k == "[" else min(32, step * 2)
                elif k in "wWhH" and k:
                    i = 0 if k in "wW" else 1
                    mm[i] = max(10.0, mm[i] + (0.5 if k.isupper() else -0.5))
                elif k in ("\n", "\r"):
                    result = True
                elif k in ("q", "\x1b"):
                    result = False
                elif d:
                    if edge == 0 and k in ("left", "right"):
                        x0 = min(max(0, x0 + d), x1 - 64)
                    elif edge == 2 and k in ("left", "right"):
                        x1 = max(min(W, x1 + d), x0 + 64)
                    elif edge == 1 and k in ("up", "down"):
                        y0 = min(max(0, y0 + d), y1 - 64)
                    elif edge == 3 and k in ("up", "down"):
                        y1 = max(min(H, y1 + d), y0 + 64)
                vis = [x0, y0, x1 - x0, y1 - y0]
            draw(surf, Screen(cfg.tv.mode, vis, mm), edge, step, font)
            pygame.display.flip()
            pygame.time.wait(10)
    finally:
        keys.close()
        pygame.quit()
    if result:
        print("\nIn config.yaml unter tv: eintragen:\n")
        print(f"  visible_px: [{vis[0]}, {vis[1]}, {vis[2]}, {vis[3]}]")
        print(f"  visible_mm: [{mm[0]:g}, {mm[1]:g}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
