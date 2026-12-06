"""tv.yaml: Videokatalog und Fernsehprogramm laden und prüfen.

    videos:
      - id: kitt                  # optional, nötig für ID-Listen
        file: kitt.mp4            # relativ zu tv.yaml
        title: Knight Rider Intro # Displayname
        author: NBC               # optional
        tags: [80er, autos]
        source: https://...       # optional
    program:
      - start: "10:00"            # jeden Tag
        tags: [autos]
      - start: "14:00"
        day: 2                    # nur an Tag 2
        ids: [kitt]
      - start: "02:00"
        pause: true               # Sendepause

Fehler (CatalogError) verhindern das Programm, das Auto läuft trotzdem (Bildschirmschoner).
Warnungen (fehlende Dateien) überspringen nur einzelne Videos.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

import yaml

log = logging.getLogger("ferrari.tv")

VIDEO_KEYS = {"id", "file", "title", "author", "tags", "source", "es_folgt", "das_war",
              "rauschen"}
FLAG_KEYS = ("es_folgt", "das_war", "rauschen")     # Karten und Störbild, Standard an
ITEM_KEYS = {"start", "day", "tags", "ids", "pause"}


class CatalogError(Exception):
    def __init__(self, errors: list[str]):
        super().__init__("Fehler in tv.yaml:\n  " + "\n  ".join(errors))
        self.errors = errors


@dataclass(frozen=True)
class Video:
    file: Path
    title: str
    author: str | None = None
    tags: tuple[str, ...] = ()
    id: str | None = None
    source: str | None = None
    exists: bool = True
    es_folgt: bool = True           # Karte "Es folgt" vor dem Video
    das_war: bool = True            # Karte "Das war" nach dem Video
    rauschen: bool = True           # Störbild vor dem Video (Wechsel von einem anderen Video)


@dataclass(frozen=True)
class ProgramItem:
    index: int                      # Position in tv.yaml (für Meldungen und Gleichheit)
    start_s: int                    # Sekunden nach Mitternacht
    day: int | None = None          # None: jeden Tag
    tags: tuple[str, ...] | None = None
    ids: tuple[str, ...] | None = None
    pause: bool = False             # Sendepause

    @property
    def start_text(self) -> str:
        h, rest = divmod(self.start_s, 3600)
        m, s = divmod(rest, 60)
        return f"{h:02d}:{m:02d}" + (f":{s:02d}" if s else "")

    @property
    def what(self) -> str:
        return ("Sendepause" if self.pause else
                f"Tags {', '.join(self.tags)}" if self.tags else f"IDs {', '.join(self.ids)}")

    def describe(self) -> str:
        day = f" Tag {self.day}" if self.day is not None else ""
        return f"{self.start_text}{day}: {self.what}"


@dataclass
class Catalog:
    videos: list[Video]
    program: list[ProgramItem]
    days: int = 1                   # Zahl der Tage im Zyklus (größter Tag-Wert)
    warnings: list[str] = field(default_factory=list)
    path: Path | None = None

    def videos_for(self, item: ProgramItem) -> list[Video]:
        """Abspielbare Videos eines Programmpunkts: bei Tags alle mit mindestens einem der
        Tags (Reihenfolge wie in tv.yaml), bei IDs in der angegebenen Reihenfolge."""
        if item.pause:
            return []
        if item.ids is not None:
            by_id = {v.id: v for v in self.videos if v.id}
            return [by_id[i] for i in item.ids if i in by_id and by_id[i].exists]
        tags = set(item.tags or ())
        return [v for v in self.videos if v.exists and tags & set(v.tags)]


def parse_time(v) -> int | None:
    """"HH:MM" oder "HH:MM:SS" -> Sekunden. YAML macht aus 10:00 ohne Anführungszeichen die
    Zahl 600 (Basis 60), also Minuten. Das wird auch angenommen."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v * 60 if 0 <= v < 24 * 60 else None
    if not isinstance(v, str):
        return None
    parts = v.strip().split(":")
    if not 2 <= len(parts) <= 3 or not all(p.isdigit() for p in parts):
        return None
    h, m, s = (int(p) for p in parts + ["0"] * (3 - len(parts)))
    if h > 23 or m > 59 or s > 59:
        return None
    return h * 3600 + m * 60 + s


def _str_list(v) -> tuple[str, ...] | None:
    if isinstance(v, list) and v and all(isinstance(x, str) and x for x in v):
        return tuple(v)
    return None


def parse(raw, base: Path, check_files: bool = True) -> Catalog:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(raw, dict):
        raise CatalogError(["Datei ist leer oder kein YAML-Mapping"])
    for k in raw:
        if k not in ("videos", "program"):
            errors.append(f"{k}: unbekannter Eintrag (erlaubt: videos, program)")

    videos: list[Video] = []
    ids: dict[str, int] = {}
    raw_videos = raw.get("videos") or []
    if not isinstance(raw_videos, list):
        errors.append("videos: erwartet eine Liste")
        raw_videos = []
    for i, v in enumerate(raw_videos):
        p = f"videos[{i}]"
        if not isinstance(v, dict):
            errors.append(f"{p}: erwartet {{file, title, ...}}")
            continue
        for k in v:
            if k not in VIDEO_KEYS:
                errors.append(f"{p}.{k}: unbekannt (erlaubt: {', '.join(sorted(VIDEO_KEYS))})")
        file, title = v.get("file"), v.get("title")
        if not isinstance(file, str) or not file:
            errors.append(f"{p}.file: fehlt")
            continue
        if not isinstance(title, str) or not title:
            errors.append(f"{p}.title: fehlt")
        author = v.get("author")
        if author is not None and not isinstance(author, (str, int)):
            errors.append(f"{p}.author: erwartet Text")
            author = None
        tags = v.get("tags", [])
        if tags == []:
            tags = ()
        else:
            tags = _str_list(tags)
            if tags is None:
                errors.append(f"{p}.tags: erwartet eine Liste von Wörtern")
                tags = ()
        vid = v.get("id")
        if vid is not None:
            if not isinstance(vid, (str, int)) or isinstance(vid, bool):
                errors.append(f"{p}.id: erwartet Text")
                vid = None
            else:
                vid = str(vid)
                if vid in ids:
                    errors.append(f"{p}.id: {vid!r} gibt es schon (videos[{ids[vid]}])")
                ids[vid] = i
        flags = {}
        for k in FLAG_KEYS:
            f = v.get(k, True)
            if not isinstance(f, bool):
                errors.append(f"{p}.{k}: erwartet true oder false")
                f = True
            flags[k] = f
        path = Path(file)
        path = path if path.is_absolute() else base / path
        exists = path.is_file() if check_files else True
        if not exists:
            warnings.append(f"{p}.file: {path} fehlt, wird übersprungen")
        videos.append(Video(path, str(title or file), None if author is None else str(author),
                            tags, vid, v.get("source"), exists, **flags))

    all_tags = {t for v in videos for t in v.tags}
    existing_tags = {t for v in videos if v.exists for t in v.tags}
    program: list[ProgramItem] = []
    raw_program = raw.get("program") or []
    if not isinstance(raw_program, list):
        errors.append("program: erwartet eine Liste")
        raw_program = []
    for i, it in enumerate(raw_program):
        p = f"program[{i}]"
        if not isinstance(it, dict):
            errors.append(f"{p}: erwartet {{start, tags|ids|pause}}")
            continue
        for k in it:
            if k not in ITEM_KEYS:
                errors.append(f"{p}.{k}: unbekannt (erlaubt: {', '.join(sorted(ITEM_KEYS))})")
        start = parse_time(it.get("start"))
        if start is None:
            errors.append(f"{p}.start: erwartet eine Uhrzeit wie \"14:30\", ist "
                          f"{it.get('start')!r}")
            continue
        day = it.get("day")
        if day is not None and (not isinstance(day, int) or isinstance(day, bool) or day < 1):
            errors.append(f"{p}.day: erwartet eine ganze Zahl ab 1, ist {day!r}")
            day = None
        kinds = [k for k in ("tags", "ids", "pause") if it.get(k) not in (None, False)]
        if len(kinds) != 1:
            errors.append(f"{p}: braucht genau eins von tags, ids, pause: true")
            continue
        tags = ids_ = None
        pause = False
        if kinds[0] == "pause":
            if it["pause"] is not True:
                errors.append(f"{p}.pause: erwartet true")
            pause = True
        elif kinds[0] == "tags":
            tags = _str_list(it["tags"])
            if tags is None:
                errors.append(f"{p}.tags: erwartet eine Liste von Wörtern")
                continue
            for t in tags:
                if t not in all_tags:
                    errors.append(f"{p}.tags: kein Video hat den Tag {t!r}")
            if all_tags & set(tags) and not existing_tags & set(tags):
                warnings.append(f"{p}.tags: alle Videos dazu fehlen")
        else:
            ids_ = _str_list([str(x) for x in it["ids"]] if isinstance(it["ids"], list)
                             else None)
            if ids_ is None:
                errors.append(f"{p}.ids: erwartet eine Liste von IDs")
                continue
            for x in ids_:
                if x not in ids:
                    errors.append(f"{p}.ids: unbekannte ID {x!r}")
        program.append(ProgramItem(i, start, day, tags, ids_, pause))

    days = sorted({it.day for it in program if it.day is not None})
    n = max(days) if days else 1
    missing = sorted(set(range(1, n + 1)) - set(days))
    if days and missing:
        errors.append(f"program: Tag {', '.join(map(str, missing))} "
                      f"{'fehlt' if len(missing) == 1 else 'fehlen'} "
                      f"(vorhanden: {', '.join(map(str, days))})")
    # Zwei Punkte, die am selben Tag zur selben Zeit beginnen würden
    for a_i, a in enumerate(program):
        for b in program[a_i + 1:]:
            if a.start_s == b.start_s and (a.day is None or b.day is None or a.day == b.day):
                errors.append(f"program[{b.index}]: beginnt zur selben Zeit wie "
                              f"program[{a.index}] ({a.start_text})")
    if not program and not errors:
        warnings.append("program: leer, es läuft nur der Bildschirmschoner")
    if errors:
        raise CatalogError(errors)
    return Catalog(videos, program, n, warnings)


def load(path: Path | str, check_files: bool = True) -> Catalog:
    path = Path(path)
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise CatalogError([f"{path}: {e.strerror}"]) from e
    except yaml.YAMLError as e:
        raise CatalogError([f"{path}: {e}"]) from e
    cat = parse(raw, path.parent, check_files)
    cat.path = path
    return cat
