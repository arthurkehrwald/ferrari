"""Nach dem Abwürgen: "ABGEWÜRGT!", der Zähler groß, bei jedem 10. Mal Konfetti."""
from __future__ import annotations

import math
import random

import pygame

from ..config import TvConfig
from .assets import Assets, grey
from .display import Screen

BLACK = (0, 0, 0)
CONFETTI = 260
GRAVITY_MM_S2 = 40.0
DRAG = 1.6                  # 1/s, Luftwiderstand
SPAWN_S = 1.2               # so lange kommt neues Konfetti von oben


class Particle:
    __slots__ = ("x", "y", "vx", "vy", "a", "va", "w", "h", "g", "phase", "born")

    def __init__(self, rng: random.Random, w_mm: float, t: float):
        self.x = rng.uniform(0, w_mm)
        self.y = rng.uniform(-30, -2)
        self.vx = rng.uniform(-15, 15)
        self.vy = rng.uniform(0, 25)
        self.a = rng.uniform(0, math.tau)
        self.va = rng.uniform(-8, 8)
        self.w = rng.uniform(1.6, 3.2)
        self.h = rng.uniform(0.9, 1.8)
        self.g = rng.uniform(0.45, 1.0)
        self.phase = rng.uniform(0, math.tau)
        self.born = t


class StallScreen:
    def __init__(self, cfg: TvConfig, screen: Screen, assets: Assets, rng: random.Random):
        self.cfg = cfg
        self.screen = screen
        self.assets = assets
        self.rng = rng
        self.count = 0
        self.t = 0.0
        self.confetti = False
        self.particles: list[Particle] = []

    @property
    def duration(self) -> float:
        return max(self.cfg.stall_show_s, self.cfg.confetti_s if self.confetti else 0.0)

    def start(self, count: int, milestone: bool):
        self.count = count
        self.t = 0.0
        self.confetti = milestone
        self.particles = []

    def update(self, dt: float):
        self.t += dt
        if not self.confetti:
            return
        w = self.screen.mm_w
        if self.t < SPAWN_S:
            want = round(CONFETTI * self.t / SPAWN_S)
            while len(self.particles) < want:
                self.particles.append(Particle(self.rng, w, self.t))
        k = math.exp(-DRAG * dt)
        for p in self.particles:
            p.vy = (p.vy + GRAVITY_MM_S2 * dt) * k
            p.vx = p.vx * k + math.sin(self.t * 3 + p.phase) * 25 * dt   # Flattern
            p.x += p.vx * dt
            p.y += p.vy * dt
            p.a += p.va * dt
        self.particles = [p for p in self.particles if p.y < self.screen.mm_h + 5]

    def draw(self, surf: pygame.Surface):
        sc, a = self.screen, self.assets
        surf.fill(BLACK)
        cx = sc.x(sc.mm_w / 2)
        h = sc.mm_h
        a.fit_text("mono", "ABGEWÜRGT!", h * 0.12, sc.mm_w - 10).blit_cap(
            surf, cx, sc.y(h * 0.10), center=True)
        a.fit_text("mono", f"{self.count}.", h * 0.40, sc.mm_w - 10, ).blit_cap(
            surf, cx, sc.y(h * 0.33), center=True)
        a.text("mono", "MAL", h * 0.12).blit_cap(surf, cx, sc.y(h * 0.80), center=True)
        for p in self.particles:
            c, s = math.cos(p.a), math.sin(p.a)
            pts = [(sc.x(p.x + dx * c - dy * s), sc.y(p.y + dx * s + dy * c))
                   for dx, dy in ((-p.w / 2, -p.h / 2), (p.w / 2, -p.h / 2),
                                  (p.w / 2, p.h / 2), (-p.w / 2, p.h / 2))]
            # Drehung um die Längsachse: Konfetti blinkt beim Fallen
            shade = p.g * (0.55 + 0.45 * abs(math.sin(self.t * 5 + p.phase)))
            pygame.draw.polygon(surf, grey(shade), pts)
