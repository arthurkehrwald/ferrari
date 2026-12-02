"""Zerlegt eine Aufnahme mit mehreren Varianten (z. B. Reifenquietschen) in Einzel-Samples.

    python3 tools/split_sounds.py sounds/johnnydekk_screeching-tires.wav sounds/skid

Läuft einmal am PC (braucht numpy), das Ergebnis liegt im Repo. Ablauf:
- Abschnitte zwischen Pausen (Pegel MAX_DB unter der lautesten Stelle, mindestens GAP_S)
- zu lange Abschnitte an der leisesten Stelle zwischen MIN_S und MAX_S schneiden
- an jedem Schnitt FADE_S ein- und ausblenden (gegen Knacken)
- jedes Stück auf den gleichen Pegel (RMS) bringen, Spitzen höchstens PEAK
- als 16 bit Mono 44,1 kHz nach <ziel>/skid_NN.wav; vorhandene skid_*.wav werden gelöscht
"""
from __future__ import annotations

import sys
import wave
from pathlib import Path

import numpy as np

WIN_S = 0.02        # Fenster der Pegelkurve
MAX_DB = 40         # leiser als lauteste Stelle − MAX_DB gilt als Pause
GAP_S = 0.15        # kürzere Pausen trennen nicht
MIN_S = 2.0         # Mindestlänge beim Nachschneiden langer Abschnitte
MAX_S = 4.0         # längere Abschnitte werden geschnitten
SHORT_S = 0.5       # kürzere Reste fallen weg
FADE_S = 0.01
RMS_DB = -20.0      # Zielpegel
PEAK = 0.9


def read(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as w:
        rate, ch, sw, n = w.getframerate(), w.getnchannels(), w.getsampwidth(), w.getnframes()
        raw = w.readframes(n)
    if sw == 3:
        b = np.frombuffer(raw, np.uint8).reshape(-1, 3).astype(np.int32)
        x = b[:, 0] | b[:, 1] << 8 | b[:, 2] << 16
        x = np.where(x >= 1 << 23, x - (1 << 24), x) / float(1 << 23)
    elif sw == 2:
        x = np.frombuffer(raw, np.int16) / 32768.0
    elif sw == 4:
        x = np.frombuffer(raw, np.int32) / float(1 << 31)
    else:
        raise SystemExit(f"{path}: {sw * 8} bit nicht unterstützt")
    return x.reshape(-1, ch).mean(axis=1), rate


def segments(db: np.ndarray, win: int) -> list[tuple[int, int]]:
    """Laute Abschnitte als (Anfang, Ende) in Fenstern."""
    loud = db > db.max() - MAX_DB
    gap = round(GAP_S / WIN_S)
    segs, start, quiet = [], None, 0
    for i, on in enumerate(loud):
        if on:
            if start is None:
                start = i
            quiet = 0
        elif start is not None:
            quiet += 1
            if quiet >= gap:
                segs.append((start, i - quiet + 1))
                start = None
    if start is not None:
        segs.append((start, len(loud)))
    return segs


def cut_long(a: int, b: int, db: np.ndarray) -> list[tuple[int, int]]:
    lo, hi = round(MIN_S / WIN_S), round(MAX_S / WIN_S)
    out = []
    while b - a > hi:
        cut = a + lo + int(np.argmin(db[a + lo:a + hi]))
        out.append((a, cut))
        a = cut
    out.append((a, b))
    return out


def finish(x: np.ndarray, rate: int) -> np.ndarray:
    fade = round(FADE_S * rate)
    ramp = np.linspace(0.0, 1.0, fade)
    x = x.copy()
    x[:fade] *= ramp
    x[-fade:] *= ramp[::-1]
    rms = np.sqrt(np.mean(x ** 2))
    gain = 10 ** (RMS_DB / 20) / rms
    gain = min(gain, PEAK / np.abs(x).max())
    return x * gain


def write(path: Path, x: np.ndarray, rate: int):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def main():
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    src, dst = Path(sys.argv[1]), Path(sys.argv[2])
    x, rate = read(src)
    win = round(WIN_S * rate)
    env = np.sqrt((x[: len(x) // win * win].reshape(-1, win) ** 2).mean(axis=1))
    db = 20 * np.log10(env + 1e-9)
    pieces = [p for a, b in segments(db, win) for p in cut_long(a, b, db)]
    pieces = [(a, b) for a, b in pieces if (b - a) * WIN_S >= SHORT_S]

    dst.mkdir(parents=True, exist_ok=True)
    for old in dst.glob("skid_*.wav"):
        old.unlink()
    for i, (a, b) in enumerate(pieces, 1):
        y = finish(x[a * win:b * win], rate)
        out = dst / f"skid_{i:02d}.wav"
        write(out, y, rate)
        print(f"{out}  {a * WIN_S:6.2f}-{b * WIN_S:6.2f} s  ({(b - a) * WIN_S:.2f} s)")
    print(f"{len(pieces)} Samples")


if __name__ == "__main__":
    main()
