"""Motor und Fahrzeug aus engine-sim: Fahrphysik und Motorsound (Meilenstein 3).

engine-sim (Submodul engine-sim/, Bibliothek libenginesim.so) simuliert Motor, Kupplung,
Getriebe und Fahrzeug in eigenen C++-Threads und erzeugt daraus den Klang. Dieses Modul
- erzeugt das Hauptskript aus config.yaml (Motor aus dem Skript, Fahrzeug und Getriebe aus
  der Konfiguration),
- liest den Zustand für sim.Car und schreibt die Steuerwerte,
- spielt den Klang über pw-play auf dem Sink ferrari-effects ab (eigener Thread).

Fehlt die Bibliothek oder lädt das Skript nicht, liefert create_engine() das Ersatzmodell
aus simple_engine.py: Das Auto fährt dann lautlos, Musik und Ventilatoren laufen weiter.

    python -m ferrari.engine           lädt den Motor und misst Start, Leerlauf und Physiklast
"""
from __future__ import annotations

import logging
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Protocol

from .config import DriveConfig

log = logging.getLogger("ferrari.engine")

SAMPLE_RATE = 44100     # engine-sim liefert Mono, int16, 44,1 kHz
ES_DIR = Path(__file__).resolve().parent.parent / "engine-sim" / "es"


class Engine(Protocol):
    """Was sim.Car von einem Motor braucht. Gang: -1 = N, 0 = 1. Gang."""
    throttle: float
    clutch: float       # 1 = geschlossen
    brake: float
    gear: int
    ignition: bool
    starter: bool

    @property
    def rpm(self) -> float: ...
    @property
    def speed_ms(self) -> float: ...
    @property
    def gear_count(self) -> int: ...
    @property
    def has_sound(self) -> bool: ...

    def advance(self, dt: float) -> None:
        """Einmal pro Tick. engine-sim rechnet im eigenen Thread, hier wird nur der Zustand
        gelesen. Im Offline-Modus (Tests, Abstimmung) und beim Ersatzmodell wird dt gerechnet."""

    def pause(self) -> None: ...
    def resume(self) -> None: ...
    def close(self) -> None: ...


def build_script(cfg: DriveConfig) -> str:
    """Hauptskript für engine-sim: Motor aus cfg.engine.script, Fahrzeug und Getriebe aus der
    Konfiguration (alles in SI-Einheiten). Das main() des Motorskripts wird nicht aufgerufen."""
    v = cfg.vehicle
    gears = "".join(f"\n        .add_gear({g})" for g in cfg.gear_ratios)
    return f'''import "engine_sim.mr"
import "{cfg.engine.script.resolve().as_posix()}"

private node ferrari_vehicle {{
    alias output __out:
        vehicle(
            mass: {v.mass_kg},
            drag_coefficient: {v.drag_coefficient},
            cross_sectional_area: {v.frontal_area_m2},
            diff_ratio: {v.diff_ratio},
            tire_radius: {v.tire_radius_m},
            rolling_resistance: {v.rolling_resistance_n}
        );
}}

private node ferrari_transmission {{
    alias output __out:
        transmission(max_clutch_torque: {v.max_clutch_torque_nm}){gears};
}}

public node ferrari_main {{
    set_engine({cfg.engine.node}())
    set_vehicle(ferrari_vehicle())
    set_transmission(ferrari_transmission())
}}

ferrari_main()
'''


class EngineSimEngine:
    """engine-sim über die Python-Bindung des Submoduls.

    realtime=True: Simulationsthread und Audio laufen, advance() liest nur.
    realtime=False: advance(dt) rechnet genau dt (es_simulate), ohne Ton. Für Tests und die
    Abstimmung; schneller als Echtzeit.
    """

    has_sound = True

    def __init__(self, cfg: DriveConfig, sink: str | None = None, realtime: bool = True):
        import engine_sim  # Submodul, per .pth in der venv (setup.sh)

        e = cfg.engine
        t0 = time.monotonic()
        # engine-sim schreibt error_log.log ins Arbeitsverzeichnis
        with tempfile.TemporaryDirectory(prefix="ferrari-es-") as tmp:
            script = Path(tmp) / "main.mr"
            script.write_text(build_script(cfg))
            cwd = os.getcwd()
            os.chdir(tmp)
            try:
                self.sim = engine_sim.EngineSim(
                    script, ES_DIR, fluid_steps=e.fluid_steps, frequency_scale=e.frequency_scale,
                    target_latency=e.target_latency, max_brake_deceleration=cfg.max_brake)
            except RuntimeError as err:
                errors = Path(tmp, "error_log.log")
                detail = errors.read_text(errors="replace").strip() if errors.exists() else ""
                raise RuntimeError(f"{err}\n{detail}".strip()) from None
            finally:
                os.chdir(cwd)
        self.sim.set_volume(e.volume)
        log.info("%s geladen in %.1f s: %d Zylinder, %d Gänge, Physik %d Hz",
                 self.sim.name, time.monotonic() - t0, self.sim.cylinder_count,
                 self.sim.gear_count, self.sim.stats()["simulation_frequency"])
        if self.sim.gear_count != len(cfg.gear_ratios):
            raise RuntimeError(f"Skript hat {self.sim.gear_count} Gänge, erwartet "
                               f"{len(cfg.gear_ratios)}")
        self.realtime = realtime
        self._stats = self.sim.stats()
        self._running = False
        self.audio: AudioPump | None = None
        if realtime:
            self.audio = AudioPump(self.sim, sink, e.audio_latency)
            self.audio.start()
            self.resume()

    # Steuerwerte: direkt an die Bindung (thread-sicher, wirken im nächsten Simulationsschritt)
    throttle = property(lambda s: s.sim.throttle, lambda s, v: setattr(s.sim, "throttle", v))
    clutch = property(lambda s: s.sim.clutch, lambda s, v: setattr(s.sim, "clutch", v))
    brake = property(lambda s: s.sim.brake, lambda s, v: setattr(s.sim, "brake", v))
    gear = property(lambda s: s.sim.gear, lambda s, v: setattr(s.sim, "gear", v))
    ignition = property(lambda s: s.sim.ignition, lambda s, v: setattr(s.sim, "ignition", v))
    starter = property(lambda s: s.sim.starter, lambda s, v: setattr(s.sim, "starter", v))

    @property
    def rpm(self) -> float:
        return self._stats["rpm"]

    @property
    def speed_ms(self) -> float:
        return self._stats["vehicle_speed"]

    @property
    def gear_count(self) -> int:
        return self.sim.gear_count

    @property
    def paused(self) -> bool:
        return self.realtime and not self._running

    def stats(self) -> dict:
        """Letzter Stand: rpm, vehicle_speed, physics_load, underrun_samples, ..."""
        return self._stats

    def advance(self, dt: float) -> None:
        if not self.realtime:
            self.sim.simulate(dt)
        self._stats = self.sim.stats()

    def pause(self) -> None:
        """Simulationsthread anhalten. Spart im Standby etwa 70 % eines Kerns."""
        if self.realtime and self._running:
            self.sim.stop()
            self._running = False
            self.audio.set_active(False)
            log.info("Motorsimulation angehalten")

    def resume(self) -> None:
        if self.realtime and not self._running:
            self.sim.start()
            self._running = True
            self.audio.set_active(True)
            log.info("Motorsimulation läuft")

    def close(self) -> None:
        if self.audio:
            self.audio.stop()
        self.sim.close()


class AudioPump(threading.Thread):
    """Liest den Klang aus engine-sim und schreibt ihn in pw-play.

    - Endet pw-play (PipeWire neu gestartet, DAC weg), wird es nach 1 s neu gestartet.
    - Ohne pw-play wird trotzdem im Echtzeittakt gelesen und verworfen: engine-sim regelt
      seine Schrittzahl auf den Füllstand des Synthesizers, ohne Leser bliebe die Physik
      stehen und das Auto auch.
    - Zählt Aussetzer: Wartet die Pumpe bei laufender Simulation länger als STARVED_S auf
      Samples, ist der Puffer von pw-play leergelaufen (Physik kommt nicht hinterher). Der
      Zähler underrun_samples von engine-sim sieht das nicht, weil hier nie aufgefüllt wird.
    - Während die Simulation pausiert, bekommt pw-play Stille. Liefe es leer, setzte der Ton
      beim Fortsetzen mit einem Knacks wieder ein. Nach dem Fortsetzen wird kurz eingeblendet.
    """

    BLOCK = 256         # Samples, 5,8 ms
    STARVED_S = 0.02
    WARMUP_S = 1.0      # nach dem Fortsetzen füllen sich erst die Puffer
    FADE_IN = 441       # Samples (10 ms) Einblenden nach dem Fortsetzen

    def __init__(self, sim, sink: str | None, latency: float):
        super().__init__(name="engine-audio", daemon=True)
        self.sim = sim
        self.sink = sink
        self.latency = latency
        self._halt = threading.Event()
        self._proc: subprocess.Popen | None = None
        self.restarts = 0
        self.dropouts = 0
        self.active = False         # Simulation läuft (von EngineSimEngine gesetzt)
        self.active_since = 0.0
        self._fade = 0              # noch einzublendende Samples

    def set_active(self, active: bool):
        if active and not self.active:
            self._fade = self.FADE_IN
        self.active = active
        self.active_since = time.monotonic()

    def _fade_in(self, buf: bytearray):
        samples = memoryview(buf).cast("h")
        done = self.FADE_IN - self._fade
        n = min(self._fade, len(samples))
        for i in range(n):
            samples[i] = int(samples[i] * (done + i) / self.FADE_IN)
        self._fade -= n

    def _open(self):
        cmd = ["pw-play", "--raw", "--format=s16", f"--rate={SAMPLE_RATE}", "--channels=1",
               f"--latency={int(self.latency * SAMPLE_RATE)}", "--media-role=Game"]
        if self.sink:
            cmd.append(f"--target={self.sink}")
        cmd.append("-")
        try:
            # stderr nicht als Pipe: Liest sie niemand, könnte pw-play daran hängen bleiben
            proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    bufsize=0)
        except OSError as e:
            log.error("pw-play nicht startbar: %s", e)
            return None
        try:
            # Kleiner Pipe-Puffer, sonst kommen bis zu 0,7 s Latenz dazu
            import fcntl
            fcntl.fcntl(proc.stdin, getattr(fcntl, "F_SETPIPE_SZ", 1031), 4096)
        except OSError:
            pass
        log.info("Motor-Audio an %s", self.sink or "Standard-Ausgang")
        return proc

    def _write(self, buf) -> None:
        try:
            self._proc.stdin.write(buf)   # blockiert, wenn der Puffer voll ist: Takt
        except (BrokenPipeError, ValueError, OSError):
            log.warning("pw-play beendet (Exit-Code %s), neuer Versuch in 1 s",
                        self._proc.poll())
            self._kill()
            self.restarts += 1

    def run(self):
        buf = bytearray(self.BLOCK * 2)
        silence = bytes(self.BLOCK * 2)
        retry_at = 0.0
        discard_t0: float | None = None
        discarded = 0
        wait_since: float | None = None
        while not self._halt.is_set():
            now = time.monotonic()
            if self._proc is None and now >= retry_at:
                self._proc = self._open()
                retry_at = now + 1.0
                discard_t0 = None
            if self.sim.audio_available() < self.BLOCK:
                if not self.active and self._proc is not None:
                    self._write(silence)        # pausiert: pw-play nicht leerlaufen lassen
                    continue
                if wait_since is None:
                    wait_since = now
                elif (wait_since > 0 and now - wait_since > self.STARVED_S and self.active
                      and self._proc is not None and now - self.active_since > self.WARMUP_S):
                    self.dropouts += 1
                    wait_since = -1.0           # pro Lücke nur einmal zählen
                time.sleep(0.001)
                continue
            wait_since = None
            if self._proc is None:
                # Im Echtzeittakt verwerfen, damit die Physik weder steht noch vorausläuft
                if discard_t0 is None:
                    discard_t0, discarded = now, 0
                if discarded > (now - discard_t0) * SAMPLE_RATE:
                    time.sleep(0.002)
                    continue
                self.sim.read_audio_into(buf)
                discarded += self.BLOCK
                continue
            self.sim.read_audio_into(buf)
            if self._fade:
                self._fade_in(buf)
            self._write(buf)

    def _kill(self):
        if self._proc is None:
            return
        try:
            self._proc.stdin.close()
        except OSError:
            pass
        self._proc.terminate()
        try:
            self._proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            self._proc.kill()
        self._proc = None

    @property
    def playing(self) -> bool:
        return self._proc is not None

    def stop(self):
        self._halt.set()
        if self.is_alive():
            self.join(timeout=1)
        self._kill()


def create_engine(cfg: DriveConfig, sink: str | None) -> Engine:
    """engine-sim, oder bei einem Fehler das lautlose Ersatzmodell."""
    try:
        return EngineSimEngine(cfg, sink)
    except (ImportError, OSError, RuntimeError) as e:
        from .simple_engine import SimpleEngine
        log.error("engine-sim nicht verfügbar, fahre ohne Motorsound: %s", e)
        return SimpleEngine(cfg)


# --- python -m ferrari.engine: Messungen am Motor ---------------------------------------

def main():
    import argparse

    from . import config

    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--listen", action="store_true",
                    help="in Echtzeit mit Ton (Sink ferrari-effects) statt offline")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = config.load()
    d = cfg.drive

    if args.listen:
        eng = EngineSimEngine(d, cfg.audio.sinks["effects"])
        step = lambda dt: (time.sleep(dt), eng.advance(dt))  # noqa: E731
    else:
        eng = EngineSimEngine(d, realtime=False)
        step = eng.advance
    dt = 0.02

    def run(seconds):
        for _ in range(round(seconds / dt)):
            step(dt)

    eng.ignition, eng.starter, eng.throttle = True, True, d.start.throttle
    t = 0.0
    while eng.rpm < d.start.running_rpm and t < d.start.timeout_s:
        step(dt)
        t += dt
    eng.starter, eng.throttle = False, 0.0
    print(f"Anlassen mit Gas {d.start.throttle}: {t:.2f} s bis {d.start.running_rpm:.0f} U/min")
    run(3)
    print(f"Leerlauf nach 3 s: {eng.rpm:.0f} U/min")
    eng.throttle = 1.0
    run(1.5)
    print(f"Vollgas in N, 1,5 s: {eng.rpm:.0f} U/min")
    eng.throttle = 0.0
    run(3)
    if args.listen:
        s = eng.stats()
        print(f"Physiklast {s['physics_load'] * 100:.0f} %, Aussetzer {eng.audio.dropouts}, "
              f"pw-play-Neustarts {eng.audio.restarts}")
    eng.ignition = False
    run(2)
    print(f"Zündung aus, nach 2 s: {eng.rpm:.0f} U/min")
    eng.close()


if __name__ == "__main__":
    main()
