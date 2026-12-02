"""Testanzeige der Fahrsimulation im Terminal, bis der Fernseher läuft (Meilenstein 5).

    ssh -t ferrari@ferrari.local 'cd ferrari && .venv/bin/python -m tools.dash'

Startet Lenkrad, Pico, Relais, Fahrsimulation mit Motorsound (engine-sim) und Ventilatoren
im eigenen Prozess, wie der Dienst. Der Dienst muss dafür gestoppt sein
(systemctl --user stop ferrari). Bedienung nur am Auto: Zündschloss oder
Ersatzknopf startet, Wippen schalten. Taste q beendet.
"""
from __future__ import annotations

import argparse
import curses
import logging
import queue
import time
from collections import deque

from ferrari import config as config_mod
from ferrari.__main__ import fans_enabled, update_fans
from ferrari.devices.pico import Pico
from ferrari.devices.relay import Relay
from ferrari.devices.wheel import Wheel
from ferrari.drive import DRIVING, Drive
from ferrari.engine import create_engine
from ferrari.fans import Fans
from ferrari.persist import DEFAULTS, Store
from ferrari.sounds import Sounds, init_mixer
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


def run(scr, cfg):
    curses.curs_set(0)
    scr.nodelay(True)
    log_lines: deque[str] = deque(maxlen=200)
    root = logging.getLogger()
    root.addHandler(ListHandler(log_lines))
    root.setLevel(logging.INFO)

    store = Store(cfg.persist.path, cfg.persist.save_delay_s,
                  dict(DEFAULTS, volume=dict(cfg.audio.default_volume)))
    sink = cfg.audio.sinks["effects"]
    engine = create_engine(cfg.drive, sink)
    sounds = Sounds(cfg.sounds, init_mixer(sink))
    drive = Drive(cfg, store, engine)
    events: queue.Queue = queue.Queue()
    fans = Fans(cfg.fans, len(cfg.relay.fans))
    wheel, pico, relay = Wheel(cfg.wheel, events), Pico(cfg.pico, events), Relay(cfg.relay, events)
    threads = (wheel, pico, relay)
    for t in threads:
        t.start()

    last = time.monotonic()
    blink = False
    try:
        while True:
            while True:
                try:
                    drive.handle(events.get_nowait())
                except queue.Empty:
                    break
            now = time.monotonic()
            ws = wheel.state
            dt = min(now - last, MAX_DT)
            for e in drive.tick(dt, ws):
                sounds.handle(e)
            sounds.update(dt, drive.car_state)
            update_fans(fans, relay, pico, drive, cfg, dt)
            last = now
            store.tick()
            if scr.getch() in (ord("q"), 27):
                break
            blink = int(now * 4) % 2 == 0

            rows: list[str] = []
            st = drive.car_state
            dev = (f"Lenkrad {'ok' if wheel.connected else 'GETRENNT'}   "
                   f"Pico {'ok' if pico.configured else '-'}   "
                   f"Relais {'ok' if relay.connected else '-'}")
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
                rows.append("  Motor aus. Starten mit dem Zündschloss"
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
                        f"   {'frei' if fans_enabled(cfg, pico) else 'AUS (Schalter)'}"
                        f"   Relais {relay.mask:04X}/{act}")
            rows.append(f"  Schwellen {th[0]:.0f}/{th[1]:.0f}/{th[2]:.0f} km/h,"
                        f" Hysterese {cfg.fans.hysteresis_kmh:.0f}")
            rows.append("q beenden")

            scr.erase()
            h, w = scr.getmaxyx()
            rows.append("-" * min(w - 1, 78))
            free = h - len(rows) - 1
            rows += list(log_lines)[-free:] if free > 0 else []
            for y, line in enumerate(rows[: h - 1]):
                scr.addnstr(y, 0, line, w - 1)
            scr.refresh()
            time.sleep(0.02)
    finally:
        for i in range(len(cfg.relay.fans)):
            relay.set_fan(i, 0)
        store.flush()
        for t in threads:
            t.stop()
        sounds.close()
        engine.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=config_mod.DEFAULT_PATH)
    args = ap.parse_args()
    cfg = config_mod.load(args.config)
    curses.wrapper(run, cfg)


if __name__ == "__main__":
    main()
