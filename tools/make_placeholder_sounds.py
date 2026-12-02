"""Erzeugt Platzhalter-Samples für Meilenstein 3, bis echte Aufnahmen da sind.
(Quietschen: echte Aufnahme, siehe sounds/CREDITS.md und tools/split_sounds.py)

    python -m tools.make_placeholder_sounds      schreibt sounds/party_horn.wav

Nur Standardbibliothek. Vorhandene Dateien werden überschrieben.
"""
from __future__ import annotations

import array
import math
import wave
from pathlib import Path

RATE = 44100
OUT = Path(__file__).resolve().parent.parent / "sounds"


def write(name: str, samples: list[float]):
    data = array.array("h", (round(max(-1.0, min(1.0, s)) * 32000) for s in samples))
    with wave.open(str(OUT / name), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data.tobytes())
    print(f"{OUT / name}: {len(samples) / RATE:.1f} s")


def party_horn(seconds: float = 1.2) -> list[float]:
    """Partytröte: schnarrender Sägezahn, der nach oben gleitet, mit Ein- und Ausschwingen."""
    n = int(seconds * RATE)
    out, ph = [], 0.0
    for i in range(n):
        t = i / RATE
        f = 380 + 140 * min(1.0, t / 0.25) + 8 * math.sin(2 * math.pi * 28 * t)
        ph = (ph + f / RATE) % 1.0
        saw = 2 * ph - 1
        env = min(1.0, t / 0.03) * min(1.0, (seconds - t) / 0.15)
        out.append(0.6 * env * (saw + 0.3 * (1 if ph < 0.5 else -1)))
    return out


def main():
    OUT.mkdir(exist_ok=True)
    write("party_horn.wav", party_horn())


if __name__ == "__main__":
    main()
