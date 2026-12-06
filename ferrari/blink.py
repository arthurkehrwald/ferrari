"""Gemeinsamer Blinktakt für Fernseher (M5) und LED-Streifen (M6), damit beide gleichzeitig
blinken: Die Phase hängt nur von der monotonen Uhr ab."""
from __future__ import annotations


def blink(now: float, hz: float, duty: float = 0.5) -> bool:
    """An oder aus zum Zeitpunkt now (time.monotonic())."""
    return (now * hz) % 1.0 < duty
