# Meilenstein 3: Fahrtgeräusche

Plan für die Umsetzung. Grundlage: [plan.md](../plan.md), [decisions.md](decisions.md),
[meilenstein1.md](meilenstein1.md).

## Planänderung

Der Motorsound kommt nicht aus Samples, sondern aus [engine-sim](https://github.com/arthurkehrwald/engine-sim)
(Fork von AngeTheGreat, MIT-Lizenz). Der Fork hat schon einen headless-Build für Linux/Pi 5,
eine C-API (`libenginesim.so`), eine Python-Bindung (ctypes) und eine Bremse im Fahrzeugmodell
(Details in `engine-sim/headless/NOTES.md`).

engine-sim simuliert nicht nur den Klang, sondern Motor, Kupplung, Getriebe und Fahrzeug
physikalisch. Drehzahl und Geschwindigkeit *entstehen* dort. Würde man sie aus dem eigenen
Modell aufzwingen (Dyno-Modus), klängen Last, Anlassen und Abwürgen nicht echt. Deshalb:

**engine-sim wird die Fahrphysik. `sim.Car` wird vom Physikmodell zur Steuerlogik** um
engine-sim herum: Kupplungsautomatik, Schaltvorgang, Anlassen, Abwürg-Erkennung, Warnungen,
Haftungsverlust. Die Schnittstelle nach außen (`CarState`, Ereignisse von `Drive`) bleibt,
sodass Ventilatoren (M2) und alles Spätere nichts merken.

## Umfang

Dazu gehört:
- engine-sim als Submodul einbinden, auf dem Pi bauen, aus Python laden
- Fahrzeug und Getriebe aus `config.yaml`, Motor aus einem engine-sim-Skript (Ferrari F136 V8)
- Überarbeitung von `sim.py` (Steuerlogik statt Physik) und Anpassung von `drive.py`
- Motor-Audio auf den Sink `ferrari-effects`, mit Neustart bei Abbruch
- Anlassen (Anlasser aus engine-sim), Abstellen (Motor läuft natürlich aus), Abwürgen
  (echter Abwürgvorgang), Begrenzer (Zündunterbrechung des Motorskripts)
- Schaltverhalten wie ein Paddle-Getriebe (vorgemerkt in decisions.md, jetzt hörbar)
- Samples für das, was engine-sim nicht kann: Reifenquietschen, Partytröte bei 10·x
- Ersatzmodell ohne engine-sim für Tests und als Rückfallebene
- Anzeige in `tools/dash.py`: Kupplung, Anlasser, Physiklast, Aussetzer

Nicht dazu gehören: Nitro (M10, braucht eine Erweiterung der C-API, siehe unten), Konfetti
auf dem Fernseher (M5), Lenkrad-Soundeffekte (M9).

## Einbindung von engine-sim

### Repository: Git-Submodul

`engine-sim/` wird ein Submodul auf den Fork `arthurkehrwald/engine-sim`, fest auf einen Commit.

- **Warum nicht reinkopieren:** Der Fork hat selbst Submodule (piranha, Constraint-Solver,
  csv-io) und einen Patch, der beim Konfigurieren auf piranha angewendet wird. Eine Kopie
  verliert den Bezug zum Upstream, und Änderungen an der C-API wären zwei Repos ohne Verbindung.
- **Warum nicht ein separater Checkout auf dem Pi:** Dann wüsste das Ferrari-Repo nicht, welcher
  Stand der Bibliothek zu welchem Stand des Python-Codes gehört.
- Nur die drei nötigen Unter-Submodule werden geholt, nicht delta-studio (groß, DirectX):
  `git -C engine-sim submodule update --init dependencies/submodules/{piranha,simple-2d-constraint-solver,csv-io}`

### Bauen

- `tools/build_engine.sh`: `cmake -S engine-sim/headless -B engine-sim/build-headless` +
  Build, Release, `-mcpu=native`. Auf dem Pi etwa 30 s. Aufgerufen von `setup.sh` und von
  Hand nach einem Update des Submoduls.
- `setup.sh` installiert `cmake` und `g++` per apt (es gibt dort sudo, der pip-Umweg aus den
  NOTES ist nicht nötig).
- **`deploy.sh`:** `--exclude /engine-sim/build-headless/` (nur dieses Verzeichnis, nicht
  `build*`, das träfe `piranha/include/build_settings.h`). Sonst löscht `rsync --delete` den
  Build auf dem Pi, und eine Bibliothek vom PC läuft dort ohnehin nicht (`-mcpu=native`).
  Ändert sich der C++-Code, nach dem Deploy auf dem Pi `tools/build_engine.sh`.
- Am PC wird genauso gebaut, damit Integrationstests und Abstimmung dort laufen.

### Python

- Die Bindung `engine-sim/headless/python/engine_sim.py` wird *nicht* kopiert. `setup.sh` legt
  eine `.pth`-Datei in die venv, die auf das Verzeichnis zeigt. Dann geht `import engine_sim`
  ohne `sys.path`-Basteln, und die Bindung bleibt mit der C-API im selben Repo.
- `AudioOutput` aus der Bindung wird nicht benutzt, sondern ein eigener Audio-Thread (unten).
- Prozessmodell: **im selben Prozess per ctypes.** Simulation und Synthese laufen in eigenen
  C++-Threads ohne GIL. Ein eigener Prozess würde einen Absturz im C++-Code isolieren, kostet
  aber IPC für Steuerwerte und Zustand. Stürzt engine-sim ab, startet systemd den Dienst neu
  (2 s). Das reicht.

### Nötige Änderungen am Fork

| Änderung | Grund |
|---|---|
| `es_simulate(h, seconds)`: genau `seconds / timestep` Schritte, ohne Latenzregelung | `Simulator::startFrame` koppelt die Schrittzahl an den Füllstand des Synthesizers (±10 %). Ohne Audio-Leser bleibt die Physik stehen, mit schnellem Leser läuft sie 10 % zu schnell. Für Tests und die Abstimmungstabelle braucht es exakte Zeit. Die Kopplung ist gewolltes Verhalten des Originals (Audio ist der Taktgeber, Upstream-Commit bac9f8e „Fixed synchronization algorithm“), nur für die headless-Nutzung ungeeignet. |
| Kommentar zu `es_update` in `engine_sim_api.h` korrigieren | Er verspricht „simulate `dt` seconds“, wegen der Kopplung stimmt das nicht |
| optional: Puffergröße in `Synthesizer::renderAudio` (2000 Samples, fest) konfigurierbar | Nur falls die Latenz Pedal → Ton zu träge ist (NOTES: 80–125 ms gesamt) |

Später (M10): `es_set_boost(force)` als zusätzliche Antriebskraft am Fahrzeug, analog zur
Bremse. engine-sim kennt keinen Leistungsfaktor, und `throttle` ist auf 1 begrenzt.

## Aufbau

```
engine-sim/              Submodul (Fork), Build in engine-sim/build-headless/
ferrari/engine.py        Anbindung: Skript erzeugen, EngineSim laden, Thread an/aus, Audio-Thread
ferrari/simple_engine.py Ersatzmodell mit derselben Schnittstelle (aus dem M1-Modell abgeleitet)
ferrari/sim.py           Car: Steuerlogik statt Physik, CarState wie bisher
ferrari/sounds.py        Samples über pygame.mixer: Quietschen (zufällige Samples), Partytröte
ferrari/drive.py         Start/Stopp über Car, EngineStopped("start_failed")
ferrari/config.py        DriveConfig neu (Fahrzeug, Getriebe, Kupplung, Motor), SoundConfig
ferrari/__main__.py      Engine erzeugen (mit Rückfall), Sounds pro Tick, sauberes Beenden
tools/dash.py            + Kupplung, Anlasser, Physiklast, Aussetzer
tools/build_engine.sh
tools/make_placeholder_sounds.py  Platzhalter (Partytröte)
tools/split_sounds.py             zerlegt die Quietsch-Aufnahme in sounds/skid/
tests/test_sim.py        Steuerlogik gegen simple_engine (deterministisch, ohne Bibliothek)
tests/test_engine.py     Integration mit libenginesim.so über es_simulate, sonst übersprungen
```

### Schnittstelle `Engine` (Protocol)

Gemeinsam für `engine.EngineSimEngine` und `simple_engine.SimpleEngine`:

- Steuern: `throttle`, `clutch`, `brake`, `gear` (−1 = N, 0 = 1. Gang), `ignition`, `starter`
- Lesen: `rpm`, `speed_ms`, `gear_count`
- `advance(dt)`: Bei engine-sim nichts (eigener Thread), beim Ersatzmodell ein Rechenschritt.
  In Tests `es_simulate(dt)`.
- `pause()` / `resume()`: Simulationsthread anhalten (Standby nach dem Auslaufen, Truthahn M8)

`Car` sieht nur diese Schnittstelle. Damit sind die Tests der Steuerlogik schnell und
deterministisch, und dieselbe Logik läuft im Betrieb mit engine-sim.

### Skript aus der Konfiguration

`engine.py` schreibt beim Start ein temporäres Hauptskript, wie `EngineSim.from_engine()`:

```
import "engine_sim.mr"
import "<drive.engine.script>"
vehicle(...) und transmission(...).add_gear(...) aus config.yaml
set_engine(<drive.engine.node>())  ...
```

- **Eine Quelle für die Übersetzungen:** Python braucht sie selbst (verweigertes
  Runterschalten, km/h pro 1000 U/min für die Abstimmung, Begrenzer-Anzeige). Ständen sie im
  `.mr`, müsste man sie doppelt pflegen.
- Der Motor kommt unverändert aus `assets/engines/atg-video-2/08_ferrari_f136_v8.mr`
  (`public node f136_v8`). Dessen `main` wird nicht aufgerufen.
- Startwerte sind das Fahrzeug aus dem F136-Skript. Das passt erstaunlich gut zu M1:
  1\. Gang bis ≈ 78 km/h, 6. Gang bis ≈ 315 km/h bei 9000 U/min.

## Steuerlogik in `sim.Car`

| Situation | Verhalten |
|---|---|
| Zündschloss im Standby | `ignition` an, `starter` an, etwas Gas (`start.throttle`). Anlasser aus, sobald `rpm > start.running_rpm` und mindestens `start.min_crank_s` vergangen sind. Nach `start.timeout_s` ohne Erfolg: `EngineStopped("start_failed")`, zurück in Standby. |
| Während des Anlassens | Pedale und Schaltwippen werden ignoriert, Gang N |
| N | Gang −1 in engine-sim, Drehzahl folgt frei dem Gas |
| 1\. Gang unter `launch_kmh` | Schleifende Kupplung: Eingriff wächst mit der Drehzahl über Leerlauf (Formel aus `t80_demo.py`). Kein Abwürgen möglich. |
| 2\. Gang und höher, oder 1. Gang darüber | Kupplung zu. Fällt die Drehzahl, würgt der Motor in engine-sim wirklich ab. |
| Hochschalten | Kupplung für `shift_time_s` auf, Gas in der Zeit 0 (Zugkraftunterbrechung) |
| Runterschalten | Kupplung für `shift_time_s` auf, Zwischengas `shift_blip` |
| Runterschalten über `max_rpm` | verweigert (`ShiftRefused`), wie in M1. Drehzahl aus Geschwindigkeit und Übersetzung berechnet. |
| Bremse | `brake` direkt, volle Verzögerung `max_brake` |
| `rpm < warn_rpm` bei geschlossener Kupplung im Gang | `stall_warning` |
| `rpm < stall_rpm` bei geschlossener Kupplung im Gang | `stalled`: Zündung aus, Kupplung auf, der Motor läuft hörbar aus |
| `rpm ≥ max_rpm` im 1. bis 5. Gang | `limiter` mit Haltezeit (für „HOCHSCHALTEN!“). Das Stottern macht der Drehzahlbegrenzer im Motorskript (Zündunterbrechung bei 9300). |
| Standby | Zündung aus, Gang N, Bremse voll: Das Auto steht nach wenigen Sekunden, beim nächsten Start also wieder bei 0 km/h. Nach dem Auslaufen (`rpm == 0`, Geschwindigkeit 0) `pause()`. |

- **Haftungsverlust** bleibt wie in M1, nur mit gemessenen Werten: Beschleunigung aus der
  Ableitung von `speed_ms` (geglättet), Bremse aus dem Pedal, Lenkgeschwindigkeit × Tempo.
  Neu nach der ersten Probefahrt: **Drift**. Abruptes Einlenken quietscht weiter, solange das
  Lenkrad eingeschlagen bleibt, bis man zurückdreht (`drift_release`).
- **`power_cut`** entfällt im `CarState`. Das Stottern ist jetzt im Klang selbst. Neu sind
  `starting` (Anlasser dreht) und `clutch` (für die Testanzeige).
- **`rpm`** kommt direkt aus engine-sim, ungeglättet. Zittert die Anzeige in M5, dort glätten.
- **`distance_m`** wird aus `speed_ms` integriert (für Nitro, M10).

### Standby pausiert die Simulation

engine-sim rechnet auch mit stehendem Motor 8000 Schritte pro Sekunde, also etwa 70 % eines
Kerns. Im Standby wäre das reine Abwärme im Zelt. Deshalb hält `pause()` den
Simulationsthread an, sobald der Motor ausgelaufen ist. `resume()` beim Zündschloss.
Der Audio-Thread liefert dann Stille. Gemessen: Last im Leerlauf 63 %, pausiert 0. Ob es
beim Anhalten und Fortsetzen knackt, steht im Hörtest aus.

## Audio

### Motor: eigener Audio-Thread → `ferrari-effects`

- `pw-play --raw --format=s16 --rate=44100 --channels=1 --target=ferrari-effects -`, gespeist
  aus `read_audio_into()`. Das ist der Weg, der auf dem Pi schon getestet ist, und braucht
  keine Pakete. PipeWire rechnet auf 48 kHz um.
- **Der Thread verbindet sich selbst neu** wie die Gerätethreads: Endet `pw-play` (PipeWire
  neu gestartet, DAC abgesteckt), wird es nach 1 s neu gestartet.
- **Der Thread liest auch ohne Ausgabe weiter** und verwirft die Samples. Grund: engine-sim
  regelt seine Schrittzahl auf den Füllstand des Synthesizers. Liest niemand, bleibt die
  Physik stehen, und das Auto würde ohne Ton auch nicht mehr fahren.
- **Aussetzer** zählt der Audio-Thread selbst: Wartet er bei laufender Simulation länger als
  20 ms auf Samples, ist der Puffer von pw-play leergelaufen. Der Zähler `underrun_samples` von
  engine-sim sieht das nicht, weil der Thread nur liest, was bereitliegt.
- **Latenz:** Ziel-Latenz 30 ms (Python-Standard), dazu ≤ 45 ms Synthesizer, dazu
  `pw-play --latency`. Am Pedal prüfen. Ist es zu träge: zuerst `pw-play`-Latenz senken, dann
  `sounddevice` (braucht `libportaudio2`), zuletzt den Synthesizer-Puffer im Fork.
- Lautstärke des Motors relativ zu den Samples: `drive.engine.volume` (`set_volume`). Die
  Gesamtlautstärke regelt wie bisher der Drehgeber am Sink.

### Samples: `ferrari/sounds.py`

- `pygame.mixer`, `PULSE_SINK=ferrari-effects` und `SDL_AUDIODRIVER=pulseaudio` vor
  `mixer.init()`. Ohne den Treiber wählt SDL evtl. ALSA oder PipeWire direkt, die
  `PULSE_SINK` nicht beachten. Geprüft mit `pactl list sink-inputs`: Motor (pw-play) und
  Samples (python3) hängen am Sink `ferrari-effects`.
- **Reifenquietschen:** echte Aufnahme (freesound 614627, CC0, siehe `sounds/CREDITS.md`).
  Eine saubere Schleife ist schwer zu finden und die Wiederholung hört man schnell. Deshalb
  hat `tools/split_sounds.py` die Aufnahme einmal in 31 Samples von 1–4 s zerlegt (an den
  Pausen, lange Abschnitte an der leisesten Stelle, 10 ms Blenden, gleicher Pegel,
  `sounds/skid/`). `sounds.py` spielt sie zufällig ohne Lücke nacheinander
  (`Channel.queue()`, nie dasselbe zweimal hintereinander) auf einem reservierten Kanal.
  Die Lautstärke folgt `skid` (kurze Rampe gegen Knacken) und steht schon vor dem Start.
  Im Standby aus. Jedes Sample schwillt an und ab, langes Rutschen schwankt daher etwas.
- Die **Partytröte** ist noch ein Platzhalter aus `tools/make_placeholder_sounds.py`.
- **Partytröte:** einmalig bei `Stalled.milestone`.
- Fehlt eine Datei, wird gewarnt und der Ton fällt weg. Das Programm startet trotzdem.
- Anlass-, Abstell- und Abwürggeräusch kommen aus engine-sim und brauchen keine Samples.

```yaml
sounds:
  skid: sounds/skid/
  skid_volume: 0.8
  party_horn: sounds/party_horn.wav
  party_horn_volume: 1.0
```

## Konfiguration

`drive` wird umgebaut. Entfallen: `torque_curve`, `accel_scale`, `rolling_resistance`,
`air_drag`, `engine_brake`, `rev_up_rpm_s`, `rev_down_rpm_s`, `kmh_per_1000rpm`,
`limiter_cut_s`, `launch_rpm`, `nitro_power` (kommt in M10 anders wieder).

```yaml
drive:
  engine:
    script: engine-sim/assets/engines/atg-video-2/08_ferrari_f136_v8.mr
    node: f136_v8
    fluid_steps: 6          # Kostenregler, Preset "balanced"
    frequency_scale: 0.8
    target_latency: 0.03
    audio_latency: 0.03     # pw-play
    volume: 1.0
  vehicle:                  # Startwerte aus dem F136-Skript
    mass_kg: 1614
    drag_coefficient: 0.3
    frontal_area_m2: 2.32
    diff_ratio: 3.42
    tire_radius_m: 0.254
    rolling_resistance_n: 200
    max_clutch_torque_nm: 680
  gear_ratios: [3.23, 2.19, 1.61, 1.23, 0.97, 0.8]
  max_brake: 10.0           # m/s²
  start: {throttle: 0.3, running_rpm: 700, min_crank_s: 0.4, timeout_s: 4}
  idle_rpm: 950
  launch_kmh: 15
  shift_time_s: 0.15
  shift_blip: 0.5
  warn_rpm: 2300
  stall_rpm: 600
  max_rpm: 8900             # "HOCHSCHALTEN!" und Grenze fürs Runterschalten
  limiter_hold_s: 0.5
  idle_timeout_s: 60
  skid: {steer_rate: 3.0, accel: 8.0, brake: 8.0, min_kmh: 20, drift_release: 0.6}
```

Gegenüber dem Plan flacher (`launch_kmh`, `shift_time_s` statt eigener Unterabschnitte), und
`max_rpm` bleibt der Name aus M1 statt `limiter_rpm`. Geprüft wird: Übersetzungen fallend,
Fahrzeugwerte > 0, `stall < idle < max`, `stall < warn < max`, `running_rpm > stall_rpm`.
Ein fehlendes Motorskript ist **kein** Konfigurationsfehler, dann greift das Ersatzmodell.

## Schritte

1. ✓ **engine-sim einbinden**
   - Submodul auf `headless-linux` des Forks (`.gitmodules` mit `branch = headless-linux`),
     `tools/build_engine.sh`, `setup.sh` (apt `cmake ninja-build g++`, `.pth`, Build),
     `deploy.sh` (schließt alle `.git`, den Build und delta-studio/direct-to-video aus).
   - Fork-Commit `affcab5`: `es_simulate()` mit neuem `Simulator::setLatencyControl()`,
     Kommentar zu `es_update` korrigiert, NOTES ergänzt. Gepusht auf `headless-linux`.
   - **Befund:** Der Eingang des Synthesizers ist ein Ringpuffer mit 1 s, der beim Überlauf
     still umbricht. `es_simulate` holt deshalb nebenbei Audio ab und wartet, wenn der
     Renderer zurückliegt.
   - Build am PC und auf dem Pi (35 s, cmake vorerst aus `~/es-venv`, weil sudo ein Passwort
     braucht; `setup.sh` holt es künftig per apt). `.pth` auf dem Pi von Hand angelegt.
2. ✓ **Erzeugtes Skript und Messungen** (`python -m ferrari.engine`, `--listen` mit Ton)
   - Import des F136-Skripts ohne dessen `main` funktioniert.
   - Ladezeit 0,8 s am PC, **2,1 s auf dem Pi**. Leerlauf ≈ 990 U/min (Pi: 1020–1040).
   - **Kaltstart** dauert 1,3 bis 1,8 s, je nach Gas (0,1: 1,8 s, 0,3: 1,4 s, 0,5: 1,3 s).
     Ohne Gas springt er erst nach 2,9 s an. Ein warmer Motor springt nach 0,3 s an,
     `min_crank_s` 0,4 lässt den Anlasser trotzdem hörbar orgeln.
   - Im Gang mit geschlossener Kupplung folgt die Drehzahl der Geschwindigkeit bis unter
     300 U/min. Die Schwelle `stall_rpm` 600 greift also zuverlässig.
   - **Physiklast auf dem Pi** (Echtzeit, Volllast durch alle Gänge, 25 s, mit Ton):

     | Preset | Leerlauf | Volllast im Gang Mittel / Spitze | Aussetzer |
     |---|---|---|---|
     | balanced (fluid 6, × 0,8) | 63 % | 70 % / 90 % | 0 |
     | fast (fluid 4, × 0,8) | 49 % | 57 % / 76 % | 0 |

     43 °C, keine Drosselung. Vorerst `balanced`. Wenn mit dem Fernseher (M5) Aussetzer
     kommen, auf `fast` wechseln (laut NOTES 2,2 dB Klangänderung beim F136).
3. ✓ **`DriveConfig` umbauen**, Tests in `test_config.py`.
4. ✓ **`simple_engine.py`**: Anlasser, Leerlauf, Kupplung, Abwürgen durch geschlossene
   Kupplung, Bremse, Luftwiderstand. Qualitativ wie engine-sim.
5. ✓ **`sim.Car` und `test_sim.py`** (17 Tests gegen `SimpleEngine`).
6. ✓ **`engine.py`** mit Audio-Thread, Pause, Rückfall. `test_engine.py` (5 Tests mit echtem
   engine-sim, 12 s am PC, übersprungen ohne Bibliothek).
   - Getestet auf dem Pi: Abschießen von pw-play während der Fahrt. pw-play startet sofort
     neu, das Auto fährt ohne Unterbrechung weiter, 0 Aussetzer.
   - Beim Beenden bleibt kein pw-play übrig.
7. ✓ **Abstimmung** (`python -m ferrari.sim`, mit Steuerlogik und Schalten bei 98 %):

   | 0–50 | 0–100 | 0–150 | 0–200 | 0–250 | 0–280 | 0–300 | Spitze |
   |---|---|---|---|---|---|---|---|
   | 2,3 s | 4,2 s | 7,1 s | 11,6 s | 19,0 s | 28,1 s | 40,9 s | 313 km/h |

   Nach der ersten Probefahrt: Mit `drag_coefficient` 0,3 lief der 6. Gang bei 324 km/h in
   den Begrenzer von engine-sim (`rev_limit` 9300, 0,1 s Abschaltung). Bei Dauervollgas
   klang das etwa alle 1,7 s wie ein kurzer, ansteigender und abgehackter Ton. Mit 0,37
   (der echte F430 hat 0,34, die Stirnfläche ist geschätzt) begrenzt der Luftwiderstand:
   Spitze etwa 313 km/h bei 8950 U/min. Vorher: 0–200 11,4 s, 0–300 31,4 s, 324 km/h.

   Ohne Zugkraftunterbrechung und Kupplungsautomatik (reines engine-sim) waren es 3,3 s
   auf 100. Etwas langsamer als das Ziel 3 bis 4 s, aber alle Fernseh-Schwellen sind
   erreichbar. Feinabstimmung bei der Probefahrt (Masse, `shift_time_s`, Anfahrkupplung).
   Die Ventilatorschwellen (15/90/180) passen weiter.
8. ✓ **`drive.py`** und `test_drive.py` (Anlassen vor dem Schalten, Start fehlgeschlagen,
   Pause im Standby).
9. ✓ **`sounds.py`** und `test_sounds.py`. Platzhalter-Samples erzeugt.
10. ✓ **Einbinden** in `__main__.py` und `tools/dash.py`. Kurzer Lauf des Dienstes auf dem Pi
    mit `-v`: Motor lädt, pausiert im Standby, Ton auf `ferrari-effects`, sauberes Ende.
11. **Hörtest und Probefahrt** am Lenkrad (offen, braucht dich):
    `systemctl --user stop ferrari`, dann
    `ssh -t ferrari@ferrari.local 'cd ferrari && .venv/bin/python -m tools.dash'`
    - DAC-Pegel bleibt vorerst bei 20 % (zu laut sonst). Der offene Punkt aus M0 (100 %, nur
      an den Sinks regeln) wird entschieden, wenn die Lautsprecher dran sind.
    - Latenz Pedal → Ton, Knacken bei Pause/Fortsetzen
    - Schaltgefühl (`shift_time_s`, `shift_blip`), Kupplungsautomatik beim Anfahren
    - Pegel Motor gegen Quietschen gegen Musik (`drive.engine.volume`, `sounds.*_volume`)
    - Klang `balanced` gegen `fast`
    - Temperatur des Pi nach 30 min Fahren im Gehäuse
12. ✓ **`decisions.md` ergänzen**, Ziele in meilenstein1.md als überholt markieren.

### Befunde der ersten Probefahrt

- **Verzögerung Pedal → Ton** ist zu merken, aber akzeptabel. Später angehen.
- **„HOCHSCHALTEN!“ kam auch im 6. Gang** (und beim Hochdrehen in N). Behoben: nur noch im
  1. bis 5. Gang.
- **Gelegentlich lautes Knallen, ohne erkennbares Muster.** Untersucht mit Skriptfahrten auf
  dem Pi, mitgeschnitten an zwei Stellen gleichzeitig: direkt aus engine-sim (in der Pumpe)
  und am Monitor von `ferrari-effects`.
  - Im Strom aus engine-sim gibt es keine Knaller. Am Sink springt die Welle mitten in einem
    gleichmäßigen Ton über fast den ganzen Wertebereich: Samples gehen verloren.
  - Gleichzeitig zählt der DAC-Treiber in `pw-top` Fehler hoch: **Xruns im PipeWire-Graphen.**
  - Ursache: **PipeWire läuft ohne Echtzeitpriorität** (`data-loop.0` als `TS`,
    `ulimit -r` = 0). Die Limits in `/etc/security/limits.d/25-pw-rlimits.conf` gelten nur
    für die Gruppe `pipewire`, und `ferrari` war nicht Mitglied. Unter der Last von
    engine-sim verpasst PipeWire dann gelegentlich seinen 5,3-ms-Zyklus (256 Samples).
  - Gegenprobe mit größerem Zyklus (`pw-metadata -n settings 0 clock.force-quantum`):

    | Zyklus | große Knaller pro Lauf (≈ 100 s) |
    |---|---|
    | 256 (5,3 ms) | 3 bis 15 |
    | 512 (10,7 ms) | 0 |
    | 1024 (21,3 ms) | 0 |

  - **Abhilfe:** `ferrari` in die Gruppe `pipewire` (`setup.sh`), dann neu starten. Danach
    mit 256 erneut messen. Knallt es trotzdem, den Zyklus auf 512 erhöhen (+5 ms Latenz).
- **Kleine Knackser beim Fortsetzen** nach der Pause: Während der Pause lief pw-play leer
  (Fehlerzähler über 12 000) und setzte hart wieder ein. Behoben: Die Pumpe schreibt in der
  Pause Stille und blendet nach dem Fortsetzen 10 ms ein. Im Mitschnitt danach kein Knacksen
  mehr.

## Entscheidungen

- **engine-sim als Physik, nicht nur als Klangerzeuger.** Die Alternative wäre, das M1-Modell
  zu behalten und engine-sim per Dyno auf dessen Drehzahl zu zwingen. Das hält die Tests
  einfach, aber Last, Anlassen, Abwürgen und Schaltvorgänge klängen nicht echt, und genau das
  ist der Grund für engine-sim.
- **Abwürgen entsteht in der Physik**, nicht durch eine Schwelle allein. Die Schwelle
  `stall_rpm` erklärt den Motor nur für tot, wenn er ohnehin ausgeht. Die Regeln aus M1
  (1. Gang verzeiht, 2. Gang aus dem Stand würgt ab) ergeben sich aus der Kupplungsautomatik.
- **Kein Reset des Fahrzeugs in der C-API.** Stattdessen bremst der Standby voll. Das spart eine
  Änderung am Fork und klingt nicht anders, weil der Motor dann ohnehin aus ist.
- **Ersatzmodell statt harter Abhängigkeit.** Fehlt `libenginesim.so` oder lädt das Skript
  nicht, fährt das Auto lautlos weiter. Ein Absturzloop wegen des Motorsounds würde sonst auch
  Musik und Ventilatoren mitnehmen.

## Für die nächsten Meilensteine

- **M5 (Fernseher):** `CarState` bleibt gleich, nur `power_cut` entfällt (neu: `starting`,
  `clutch`). pygame im selben
  Prozess teilt sich die CPU mit engine-sim (≈ 1 Kern Physik + ¼ Kern Synthese). Die Anzeige
  sollte bei 25–30 fps bleiben. Im Standby (Videos) ist engine-sim pausiert.
- **M8 (Truthahn):** „Fahrtmodus einfrieren, Motorsound stumm“ ist `engine.pause()`. Der
  Zustand bleibt exakt erhalten. Danach `resume()`.
- **M10 (Nitro):** braucht `es_set_boost()` im Fork. Die Nebelmaschine hängt an `Car.nitro`.

## Offene Punkte

- **Echtzeitpriorität für PipeWire** einrichten (`sudo usermod -aG pipewire ferrari`, neu
  starten) und die Knaller-Messung mit Zyklus 256 wiederholen.
- Verzögerung Pedal → Ton verkürzen (später).
- Hörtest und Probefahrt (Schritt 11), soweit noch offen.
- Echtes Sample für die Partytröte.
- `setup.sh` ist mit den neuen Schritten (apt `cmake ninja-build g++`, `.pth`, Build) noch
  nicht auf einem frischen System gelaufen. Auf dem Pi wurden die Schritte von Hand gemacht.
- Auf dem Pi liegt noch `~/engine-sim` (alte Kopie aus der Arbeit am Fork) und `~/es-venv`.
  Beides wird nicht mehr gebraucht, sobald cmake per apt installiert ist.
