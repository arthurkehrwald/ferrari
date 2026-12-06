"""Testanzeige im Terminal, mit allen Werten, die der Fernseher nicht zeigt.

    ssh -t ferrari@ferrari.local 'cd ferrari && .venv/bin/python -m tools.dash [--no-tv]'

Startet das ganze Auto (ferrari.app.App) im eigenen Prozess, wie der Dienst, auch mit Bild
auf dem Fernseher. Der Dienst muss dafür gestoppt sein (systemctl --user stop ferrari).

Tasten ersetzen die Mittelkonsole, solange der Pico nicht verdrahtet ist. Sie erzeugen
dieselben Ereignisse wie der Pico (siehe keymap()).
"""
from __future__ import annotations

import argparse
import curses
import logging
import time
from collections import deque

from ferrari import config as config_mod
from ferrari import devices as ev
from ferrari.app import App, matrix_text
from ferrari.drive import DRIVING
from tools.monitor import ListHandler, bar

MAX_DT = 0.1

# 3x5-Ziffern für die großen Anzeigen
FONT = {
    "0": ["###", "# #", "# #", "# #", "###"], "1": [" # ", "## ", " # ", " # ", "###"],
    "2": ["###", "  #", "###", "#  ", "###"], "3": ["###", "  #", "###", "  #", "###"],
    "4": ["# #", "# #", "###", "  #", "  #"], "5": ["###", "#  ", "###", "  #", "###"],
    "6": ["###", "#  ", "###", "# #", "###"], "7": ["###", "  #", "  #", "  #", "  #"],
    "8": ["###", "# #", "###", "# #", "###"], "9": ["###", "# #", "###", "  #", "###"],
    "N": ["#  #", "## #", "# ##", "#  #", "#  #"], " ": ["   "] * 5, "-": ["   ", "   ", "###", "   ", "   "],
}


def big(text: str) -> list[str]:
    """Text in großen Ziffern, jedes Pixel doppelt breit (Terminalzeichen sind schmal)."""
    rows = []
    for y in range(5):
        rows.append("  ".join(FONT.get(ch, FONT[" "])[y].replace("#", "██").replace(" ", "  ")
                              for ch in text))
    return rows


def keymap(cfg):
    """Taste -> Ereignis wie vom Pico (Ersatz für die Mittelkonsole), oder Funktion."""
    det = cfg.audio.encoder_steps_per_detent
    return {
        ord("n"): ev.ButtonPressed("next"), curses.KEY_RIGHT: ev.ButtonPressed("next"),
        ord("p"): ev.ButtonPressed("prev"), curses.KEY_LEFT: ev.ButtonPressed("prev"),
        ord("e"): ev.ButtonPressed("eject"),
        ord("+"): ev.EncoderTurned("music_volume", det),
        ord("-"): ev.EncoderTurned("music_volume", -det),
        ord("."): ev.EncoderTurned("effects_volume", det),
        ord(","): ev.EncoderTurned("effects_volume", -det),
        ord("i"): "ignition",
        ord("E"): "seek_end",
    }


HELP = ("n/→ nächster  p/← vorheriger  e auswerfen  E 10 s vor CD-Ende  "
        "+/- Musik  ./, Effekte  i Zündschloss  q beenden")


def matrix_rows(frame: bytes) -> list[str]:
    """Vorschau der LED-Matrix (Bit 0 = oben)."""
    return ["".join("█" if c >> y & 1 else "·" for c in frame) for y in range(8)]


def fmt_time(s: float) -> str:
    return f"{int(s) // 60}:{int(s) % 60:02d}"


def run(scr, cfg, use_tv=True):
    curses.curs_set(0)
    scr.nodelay(True)
    scr.keypad(True)
    log_lines: deque[str] = deque(maxlen=200)
    root = logging.getLogger()
    root.addHandler(ListHandler(log_lines))
    root.setLevel(logging.INFO)

    display = None
    if use_tv:
        from ferrari.tv.display import open_display
        display = open_display(cfg.tv)
    app = App(cfg, display)
    app.start()
    keys = keymap(cfg)
    ignition_on = False
    drive, engine, wheel, pico, relay, fans = (app.drive, app.engine, app.wheel, app.pico,
                                               app.relay, app.fans)

    last = time.monotonic()
    blink = False
    try:
        while True:
            while True:
                k = scr.getch()
                if k == -1:
                    break
                if k in (ord("q"), 27):
                    return
                action = keys.get(k)
                if action == "ignition":
                    ignition_on = not ignition_on
                    app.events.put(ev.SwitchChanged("ignition", ignition_on))
                elif action == "seek_end":
                    app.cd.seek_end()
                elif action is not None:
                    app.events.put(action)
            for e in app.pending_events():
                app.handle(e)
            now = time.monotonic()
            ws = wheel.state
            app.tick(min(now - last, MAX_DT))
            last = now
            if display is not None:
                import pygame
                for e in pygame.event.get():
                    if e.type == pygame.KEYDOWN and e.unicode:
                        app.key(e.unicode)
                app.draw()
                pygame.display.flip()           # wartet mit VSync auf den Bildwechsel
            blink = int(now * 4) % 2 == 0

            rows: list[str] = []
            st = drive.car_state
            dev = (f"Lenkrad {'ok' if wheel.connected else 'GETRENNT'}   "
                   f"Pico {'ok' if pico.configured else '-'}   "
                   f"Relais {'ok' if relay.connected else '-'}   "
                   f"CD {'ok' if app.cd.state.status != 'absent' else '-'}   "
                   f"Matrix {'ok' if app.matrix.available else '-'}")
            if hasattr(engine, "stats"):
                s = engine.stats()
                audio = engine.audio
                phys = "pausiert" if engine.paused else f"{s['physics_load'] * 100:3.0f} %"
                snd = (f"Motor: Physik {phys}   "
                       f"Aussetzer {audio.dropouts}   "
                       f"pw-play {'läuft' if audio.playing else 'AUS'}"
                       f"{f' ({audio.restarts} Neustarts)' if audio.restarts else ''}")
            else:
                snd = "Motor: OHNE TON (engine-sim nicht geladen, Ersatzmodell)"
            if drive.mode == DRIVING and st:
                rows.append(f"FAHRT    {dev}    Abgewürgt: {drive.stall_count}")
                rows.append("")
                speed = big(f"{st.speed_kmh:3.0f}")
                gear = big(st.gear_label)
                for s, g in zip(speed, gear):
                    rows.append(f"  {s}        {g}")
                rows.append(f"  {'km/h':>22}{'Gang':>22}")
                rows.append("")
                rpm_frac = min(1.0, st.rpm / cfg.drive.max_rpm)
                rows.append(f"  Drehzahl {st.rpm:5.0f}  [{bar(rpm_frac, 40)}]")
                rows.append(f"  Gas       {ws.throttle:4.2f}  [{bar(ws.throttle, 40)}]")
                rows.append(f"  Bremse    {ws.brake:4.2f}  [{bar(ws.brake, 40)}]")
                rows.append(f"  Lenkung  {ws.steer:+5.2f}  [{bar((ws.steer + 1) / 2, 40)}]")
                rows.append(f"  Kupplung  {st.clutch:4.2f}  [{bar(st.clutch, 40)}]")
                rows.append(f"  Quietschen {st.skid:3.1f}  [{bar(st.skid, 40)}]")
                rows.append("")
                warn = []
                if st.starting:
                    warn.append("ANLASSEN ...")
                if st.limiter:
                    warn.append("HOCHSCHALTEN!")
                if st.stall_warning and blink:
                    warn.append(">>> RUNTERSCHALTEN! <<<")
                rows.append("  " + "   ".join(warn))
                rows.append(f"  Strecke {st.distance_m / 1000:6.2f} km   "
                            f"Standby in {cfg.drive.idle_timeout_s - drive.idle_s:3.0f} s ohne Pedal")
            else:
                rows.append(f"STANDBY  {dev}    Abgewürgt: {drive.stall_count}")
                rows.append("")
                rows.append("  Motor aus. Starten mit dem Zündschloss (Taste i)"
                            + (f" oder {cfg.wheel.ignition_button}"
                               if cfg.wheel.ignition_button is not None else "") + ".")
                rows.append(f"  Gas {ws.throttle:4.2f}   Bremse {ws.brake:4.2f}"
                            f"   Motor {drive.car.rpm:4.0f} U/min")
            rows.append("")
            rows.append(f"  {snd}")
            act = "?" if relay.actual_mask is None else f"{relay.actual_mask:04X}"
            th = cfg.fans.thresholds_kmh
            rows.append(f"  Ventilatoren {' '.join(f'[{bar(s / 3, 3)}]' for s in fans.stages)}"
                        f"  Stufe {','.join(map(str, fans.stages))} (Ziel {fans.target})"
                        f"   {'frei' if app.fans_enabled() else 'AUS (Schalter)'}"
                        f"   Relais {relay.mask:04X}/{act}")
            rows.append(f"  Schwellen {th[0]:.0f}/{th[1]:.0f}/{th[2]:.0f} km/h,"
                        f" Hysterese {cfg.fans.hysteresis_kmh:.0f}")
            rows.append("")
            cd = app.cd.state
            leds = app.leds
            led = ("grün" if leds.get("cd_green") else "") + ("rot" if leds.get("cd_red") else "")
            if cd.playing:
                rows.append(f"  CD  Track {cd.track}/{cd.tracks}  {fmt_time(cd.pos_s)} / "
                            f"{fmt_time(cd.length_s)}   gelesen {cd.read_frac * 100:3.0f} %"
                            f"   Fehler {cd.errors}   LED {led or 'aus'}")
            else:
                names = {"absent": "kein Laufwerk", "empty": "keine CD",
                         "loading": "CD wird geladen", "ejected": "ausgeworfen"}
                rows.append(f"  CD  {names.get(cd.status, cd.status)}   LED {led or 'aus'}")
            rows.append(f"  Lautstärke  Musik {app.store.get('volume', 'music') * 100:3.0f} %"
                        f"   Effekte {app.store.get('volume', 'effects') * 100:3.0f} %")
            rows.append(f"  Fernseher: {app.tv.status()}   Zeichnen {app.draw_ms:4.1f} ms"
                        if app.tv is not None else "  Fernseher: aus")
            rows.append(f"  Matrix: {matrix_text(cd) or 'Lauflicht'}")
            rows += ["  " + r for r in matrix_rows(app.matrix_frame)]
            rows.append(HELP)

            scr.erase()
            h, w = scr.getmaxyx()
            rows.append("-" * min(w - 1, 78))
            free = h - len(rows) - 1
            rows += list(log_lines)[-free:] if free > 0 else []
            for y, line in enumerate(rows[: h - 1]):
                scr.addnstr(y, 0, line, w - 1)
            scr.refresh()
            if display is None:
                time.sleep(0.02)
    finally:
        app.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=config_mod.DEFAULT_PATH)
    ap.add_argument("--no-tv", action="store_true", help="ohne Bild auf dem Fernseher")
    args = ap.parse_args()
    cfg = config_mod.load(args.config)
    curses.wrapper(run, cfg, not args.no_tv)


if __name__ == "__main__":
    main()
