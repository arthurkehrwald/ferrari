"""tv.yaml prüfen und das Programm der nächsten Tage zeigen.

    python -m ferrari.tv.check [tv.yaml] [--days 7] [--no-probe]

Ohne Pfad: tv.program aus config.yaml. Prüft auch die Videos selbst (PyAV): Größe passend zum
sichtbaren Bereich (sonst skaliert der Pi), kein Ton, nicht über 720p. Exit-Code 1 bei Fehlern.
"""
from __future__ import annotations

import argparse
import datetime as dt
import sys

from . import schedule
from .catalog import CatalogError, load

WEEKDAYS = "Mo Di Mi Do Fr Sa So".split()


def probe(video, area_px) -> list[str]:
    """Hinweise zu einer Videodatei, leer wenn sie wie von tools/tv_video.py aussieht."""
    try:
        import av
    except ImportError:
        return []
    notes = []
    try:
        with av.open(str(video.file)) as c:
            if not c.streams.video:
                return ["keine Videospur"]
            cc = c.streams.video[0].codec_context
            if (cc.width, cc.height) != tuple(area_px):
                notes.append(f"{cc.width}x{cc.height} statt {area_px[0]}x{area_px[1]}, wird "
                             "auf dem Pi skaliert")
            if cc.height > 720:
                notes.append("über 720p, kostet beim Dekodieren viel CPU")
            if c.streams.audio:
                notes.append("hat eine Tonspur (wird nicht abgespielt)")
    except Exception as e:      # noqa: BLE001 - jede kaputte Datei melden
        notes.append(f"nicht lesbar: {e}")
    return notes


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m ferrari.tv.check")
    ap.add_argument("path", nargs="?")
    ap.add_argument("--config", default=None)
    ap.add_argument("--days", type=int, default=0, help="Programm so vieler Tage (Standard: "
                                                       "ein Zyklus, mindestens 2)")
    ap.add_argument("--no-probe", action="store_true", help="Videodateien nicht öffnen")
    args = ap.parse_args(argv)

    from .. import config as config_mod
    cfg = config_mod.load(args.config or config_mod.DEFAULT_PATH)
    path = args.path or cfg.tv.program
    area = cfg.tv.visible_px[2:]
    try:
        cat = load(path)
    except CatalogError as e:
        print(e)
        return 1
    print(f"{path}: {len(cat.videos)} Videos, {len(cat.program)} Programmpunkte, "
          f"Zyklus {cat.days} Tag(e)")
    for w in cat.warnings:
        print(f"  Warnung: {w}")
    if not args.no_probe:
        for v in cat.videos:
            if v.exists:
                for n in probe(v, area):
                    print(f"  Hinweis {v.file.name}: {n}")
    for it in cat.program:
        if not it.pause and not cat.videos_for(it):
            print(f"  Warnung: program[{it.index}] ({it.describe()}) hat kein abspielbares "
                  "Video, dort läuft der Bildschirmschoner")
    today = dt.date.today()
    n = args.days or max(2, cat.days)
    print()
    for d, num, items in schedule.listing(cat.program, cat.days, today, n):
        print(f"{WEEKDAYS[d.weekday()]} {d:%d.%m.%Y}  Tag {num}")
        for t, it in items:
            vids = ", ".join(v.title for v in cat.videos_for(it))
            print(f"  {t:%H:%M}  {it.what}" + (f"  ({vids})" if vids else ""))
    cur = schedule.current(cat.program, cat.days, dt.datetime.now())
    if cur:
        print(f"\nJetzt: {cur[0].describe()} (seit {cur[1]:%d.%m. %H:%M})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
