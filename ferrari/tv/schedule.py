"""Fernsehprogramm: welcher Programmpunkt wann gilt (rein rechnerisch, Zeit als Argument).

- Tag eines Datums: (Tage seit 1.1.1970) mod N + 1, N = größter Tag-Wert. Der 1.1.1970 ist Tag 1.
- Ein Programmpunkt ohne Tag gilt jeden Tag.
- Es gilt der Punkt, dessen Beginn am kürzesten zurückliegt, auch über Mitternacht hinweg.
"""
from __future__ import annotations

import datetime as dt

from .catalog import ProgramItem

EPOCH = dt.date(1970, 1, 1)


def day_number(d: dt.date, days: int) -> int:
    return (d - EPOCH).days % max(1, days) + 1


def applies(item: ProgramItem, d: dt.date, days: int) -> bool:
    return item.day is None or item.day == day_number(d, days)


def starts_on(program: list[ProgramItem], d: dt.date, days: int):
    """(Beginn, Punkt) aller Punkte, die am Datum d beginnen, nach Uhrzeit."""
    base = dt.datetime.combine(d, dt.time())
    return sorted(((base + dt.timedelta(seconds=it.start_s), it)
                   for it in program if applies(it, d, days)), key=lambda x: x[0])


def current(program: list[ProgramItem], days: int, now: dt.datetime):
    """(Programmpunkt, Beginn) der gerade läuft, oder None bei leerem Programm."""
    if not program:
        return None
    for back in range(days + 1):            # an einzelnen Tagen kann es nichts geben
        d = now.date() - dt.timedelta(days=back)
        started = [(t, it) for t, it in starts_on(program, d, days) if t <= now]
        if started:
            t, it = started[-1]
            return it, t
    return None


def next_change(program: list[ProgramItem], days: int, now: dt.datetime):
    """(Beginn, Punkt) des nächsten Programmpunkts nach now, oder None."""
    for ahead in range(days + 1):
        d = now.date() + dt.timedelta(days=ahead)
        for t, it in starts_on(program, d, days):
            if t > now:
                return t, it
    return None


def listing(program: list[ProgramItem], days: int, start: dt.date, n_days: int):
    """Programm der nächsten n_days Tage: [(Datum, Tag-Nummer, [(Beginn, Punkt)])]."""
    out = []
    for i in range(n_days):
        d = start + dt.timedelta(days=i)
        out.append((d, day_number(d, days), starts_on(program, d, days)))
    return out
