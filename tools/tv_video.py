"""Videos für den Röhrenfernseher umwandeln (am PC, braucht ffmpeg mit libx265).

    python -m tools.tv_video EINGABE... [-o tv/] [--cut-start 5] [--cut-end 12]
                             [--fit crop|pad] [--fps 25] [--crf 26] [--repeat 3]
                             [--title "..."] [--author "..."] [--tags a,b] [--id x]

- Ausschnitt: --fit crop (Standard) schneidet mittig auf das Seitenverhältnis des sichtbaren
  Bereichs zu, der Schirm ist voll. --fit pad zeigt alles, mit schwarzen Balken.
- Größe genau tv.visible_px aus config.yaml (nicht quadratische Pixel wie auf der Röhre), der
  Pi muss nichts skalieren. Seitenverhältnis aus tv.visible_mm.
- Graustufen, als HEVC Main 4:2:0 mit leeren Farbkanälen: Reines Grau wäre HEVC Rext 4:0:0,
  das der Hardware-Decoder des Pi 5 nicht kann. Ohne Ton.
- --repeat n: Das (geschnittene) Video n-mal hintereinander in einer Datei. Es wird einmal
  kodiert und dann ohne neues Kodieren aneinandergehängt (concat).
- Gibt zu jedem Video einen Eintrag für tv.yaml aus.

Hochladen:  rsync -av tv/ ferrari@ferrari.local:/var/lib/ferrari/tv/
Prüfen:     ssh ferrari@ferrari.local 'cd ferrari && .venv/bin/python -m ferrari.tv.check'
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path


def probe(path: Path) -> dict:
    """Breite, Höhe, Pixelseitenverhältnis und Dauer (s) der ersten Videospur."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,sample_aspect_ratio,duration:format=duration", "-of", "json",
         str(path)], check=True, capture_output=True, text=True).stdout
    j = json.loads(out)
    if not j.get("streams"):
        raise ValueError(f"{path}: keine Videospur")
    s = j["streams"][0]
    sar = s.get("sample_aspect_ratio") or "1:1"
    num, _, den = sar.partition(":")
    sar_f = float(Fraction(int(num), int(den))) if num.isdigit() and den.isdigit() \
        and int(num) > 0 and int(den) > 0 else 1.0
    dur = s.get("duration") or j.get("format", {}).get("duration")
    return {"width": int(s["width"]), "height": int(s["height"]), "sar": sar_f,
            "duration": float(dur) if dur not in (None, "N/A") else None}


def _even(x: float) -> int:
    return max(2, int(round(x / 2)) * 2)


def filters(src_w: int, src_h: int, sar: float, out_w: int, out_h: int, aspect: float,
            fit: str = "crop", fps: float = 25) -> str:
    """ffmpeg-Filterkette. aspect = Breite/Höhe des sichtbaren Bereichs auf dem Glas."""
    dar = src_w * sar / src_h                   # Seitenverhältnis der Quelle auf dem Schirm
    f = []
    if fit == "crop":
        if dar > aspect:                        # Quelle breiter: links und rechts weg
            f.append(f"crop={_even(src_h * aspect / sar)}:{src_h}")
        elif dar < aspect:                      # Quelle höher: oben und unten weg
            f.append(f"crop={src_w}:{_even(src_w * sar / aspect)}")
        f.append(f"scale={out_w}:{out_h}:flags=lanczos")
    elif fit == "pad":
        if dar > aspect:
            w, h = out_w, _even(out_h * aspect / dar)
        else:
            w, h = _even(out_w * dar / aspect), out_h
        f.append(f"scale={w}:{h}:flags=lanczos")
        f.append(f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:black")
    else:
        raise ValueError(f"unbekanntes --fit {fit!r}")
    par = Fraction(aspect * out_h / out_w).limit_denominator(1000)
    f.append(f"setsar={par.numerator}/{par.denominator}")
    f.append(f"fps={fps:g}")
    f.append("format=gray")
    f.append("format=yuv420p")
    return ",".join(f)


def cut(duration: float | None, start: float, end: float) -> float | None:
    """Länge nach dem Abschneiden von start und end Sekunden (None: bis zum Ende)."""
    if start < 0 or end < 0:
        raise ValueError("Schnittzeiten dürfen nicht negativ sein")
    if duration is None:
        if end:
            raise ValueError("Dauer unbekannt, --cut-end geht nicht")
        return None
    t = duration - start - end
    if t <= 0.1:
        raise ValueError(f"nach dem Schneiden bleibt nichts übrig ({duration:.1f} s lang)")
    return t


def command(src: Path, dst: Path, vf: str, start: float, length: float | None,
            crf: int, preset: str) -> list[str]:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-stats", "-y"]
    if start:
        cmd += ["-ss", f"{start:g}"]
    cmd += ["-i", str(src)]
    if length is not None:
        cmd += ["-t", f"{length:.3f}"]
    cmd += ["-map", "0:v:0", "-an", "-sn", "-dn", "-vf", vf,
            "-c:v", "libx265", "-preset", preset, "-crf", str(crf),
            "-x265-params", "log-level=error", "-tag:v", "hvc1",
            "-movflags", "+faststart", str(dst)]
    return cmd


def repeat_list(once: Path, n: int) -> str:
    """Liste für den concat-Demuxer: once n-mal."""
    name = str(once.resolve()).replace("'", "'\\''")
    return f"file '{name}'\n" * n


def repeat_command(listfile: Path, dst: Path) -> list[str]:
    """ffmpeg-Befehl, der die Liste ohne neues Kodieren aneinanderhängt."""
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
            "-i", str(listfile), "-c", "copy", "-tag:v", "hvc1", "-movflags", "+faststart",
            str(dst)]


def slug(name: str) -> str:
    s = name.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "video"


def yaml_entry(file: str, title: str, author: str | None, tags: list[str], vid: str | None,
               source: str | None) -> str:
    """Eintrag für die Liste videos in tv.yaml."""
    def q(v):
        return json.dumps(v, ensure_ascii=False)     # JSON-Strings sind gültiges YAML
    fields = [("id", q(vid) if vid else None), ("file", q(file)), ("title", q(title)),
              ("author", q(author) if author else None),
              ("tags", "[" + ", ".join(q(t) for t in tags) + "]"),
              ("source", q(source) if source else None)]
    lines = [f"{k}: {v}" for k, v in fields if v is not None]
    return "\n".join(("  - " if i == 0 else "    ") + x for i, x in enumerate(lines))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.tv_video",
                                 description="Videos für den Röhrenfernseher umwandeln")
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("-o", "--out", type=Path, default=Path("tv"), help="Zielordner (tv/)")
    ap.add_argument("--cut-start", type=float, default=0, help="Sekunden am Anfang weg")
    ap.add_argument("--cut-end", type=float, default=0, help="Sekunden am Ende weg")
    ap.add_argument("--fit", choices=["crop", "pad"], default="crop")
    ap.add_argument("--fps", type=float, default=25)
    ap.add_argument("--repeat", type=int, default=1, metavar="N",
                    help="Video N-mal hintereinander (nach dem Schneiden)")
    ap.add_argument("--crf", type=int, default=26, help="Qualität, kleiner = besser (26)")
    ap.add_argument("--preset", default="slow")
    ap.add_argument("--size", help="BxH statt tv.visible_px, z.B. 672x536")
    ap.add_argument("--aspect", type=float, help="Breite/Höhe statt tv.visible_mm")
    ap.add_argument("--config", type=Path, help="config.yaml (Standard: die im Repo)")
    ap.add_argument("--title", help="Displayname (Standard: Dateiname)")
    ap.add_argument("--author")
    ap.add_argument("--tags", default="", help="durch Komma getrennt")
    ap.add_argument("--id")
    ap.add_argument("--source")
    ap.add_argument("-n", "--dry-run", action="store_true", help="nur Befehle zeigen")
    args = ap.parse_args(argv)

    if not args.dry_run and not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        print("ffmpeg und ffprobe werden gebraucht", file=sys.stderr)
        return 2
    if args.size:
        out_w, out_h = (int(x) for x in args.size.lower().split("x"))
    if not args.size or not args.aspect:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
        from ferrari import config as config_mod
        cfg = config_mod.load(args.config or config_mod.DEFAULT_PATH)
        if not args.size:
            out_w, out_h = cfg.tv.visible_px[2:]
        aspect = args.aspect or cfg.tv.visible_mm[0] / cfg.tv.visible_mm[1]
    else:
        aspect = args.aspect
    if len(args.inputs) > 1 and (args.title or args.id):
        print("--title und --id gehen nur mit einer Eingabe", file=sys.stderr)
        return 2
    if args.repeat < 1:
        print("--repeat muss mindestens 1 sein", file=sys.stderr)
        return 2
    tags = [t.strip() for t in args.tags.split(",") if t.strip()]
    args.out.mkdir(parents=True, exist_ok=True)
    entries = []
    for src in args.inputs:
        try:
            info = probe(src)
            length = cut(info["duration"], args.cut_start, args.cut_end)
        except (subprocess.CalledProcessError, ValueError, KeyError) as e:
            print(f"{src}: {e}", file=sys.stderr)
            return 1
        dst = args.out / f"{slug(src.stem)}.mp4"
        if dst.resolve() == src.resolve():
            print(f"{src}: Ziel wäre die Eingabe selbst, anderen Ordner wählen", file=sys.stderr)
            return 1
        vf = filters(info["width"], info["height"], info["sar"], out_w, out_h, aspect,
                     args.fit, args.fps)
        once = dst.with_name(dst.stem + ".einmal.mp4") if args.repeat > 1 else dst
        listfile = dst.with_name(dst.stem + ".liste.txt")
        cmd = command(src, once, vf, args.cut_start, length, args.crf, args.preset)
        rep = f", {args.repeat}x" if args.repeat > 1 else ""
        print(f"{src} ({info['width']}x{info['height']}, "
              f"{info['duration'] or 0:.1f} s) -> {dst} ({out_w}x{out_h}{rep})", file=sys.stderr)
        if args.dry_run:
            print(" ".join(cmd), file=sys.stderr)
            if args.repeat > 1:
                print(" ".join(repeat_command(listfile, dst)), file=sys.stderr)
        else:
            r = subprocess.run(cmd)
            if r.returncode:
                return r.returncode
            if args.repeat > 1:
                listfile.write_text(repeat_list(once, args.repeat))
                try:
                    r = subprocess.run(repeat_command(listfile, dst))
                finally:
                    once.unlink(missing_ok=True)
                    listfile.unlink(missing_ok=True)
                if r.returncode:
                    return r.returncode
        entries.append(yaml_entry(dst.name, args.title or src.stem, args.author, tags,
                                  args.id, args.source))
    print("\n# Für tv.yaml unter videos:")
    print("\n".join(entries))
    return 0


if __name__ == "__main__":
    sys.exit(main())
