# Meilenstein 1: Fahrsimulation ohne Ton

Plan für die Umsetzung. Grundlage: [plan.md](../plan.md), [decisions.md](decisions.md).

## Umfang

Dazu gehört:
- Fahrzeugmodell: Geschwindigkeit, Drehzahl, Gänge N und 1 bis 6, schleifende Kupplung im
  1. Gang, Drehzahlbegrenzer, Abwürgen mit Warnung, Haftungsverlust (nur als Wert, ohne Ton)
- Modi Standby und Fahrt: Zündschloss, 60 s ohne Pedal, Abwürgen
- Abwürg-Zähler in `state.json`
- Eine Testanzeige im Terminal, weil der Fernseher erst in Meilenstein 5 kommt

Nicht dazu gehören Ton (M3), Ventilatoren (M2), Fernseher (M5), LEDs (M6) und Nitro (M10).
Für Nitro ist im Modell nur ein Leistungsfaktor vorgesehen.

## Aufbau

```
ferrari/sim.py      Fahrzeugmodell, rein rechnerisch (keine Geräte, keine Uhr)
ferrari/drive.py    Modi Standby/Fahrt: Ereignisse + Lenkradzustand -> Car, meldet Ereignisse
ferrari/config.py   + DriveConfig, + Schaltwippen und Ersatz-Zündschloss in WheelConfig
ferrari/__main__.py ruft Drive pro Tick mit gemessenem dt auf
tools/dash.py       Terminal-Anzeige der Simulation (per SSH)
tests/test_sim.py, tests/test_drive.py
```

- **`sim.Car`**:
  - `step(dt, throttle, brake, steer)`, `shift_up()` und `shift_down()` ändern den Zustand.
  - `state` liefert einen unveränderlichen `CarState` mit `speed_kmh`, `rpm`, `gear`,
    `limiter`, `stall_warning`, `stalled` und `skid` (0..1).
  - Das Modell kennt weder Uhr noch Geräte. Dadurch lässt es sich in Tests deterministisch
    durchrechnen.
- **`drive.Drive`**:
  - `handle(event)` nimmt Ereignisse an. `tick(dt, wheel_state)` gibt eine Liste von
    Ereignissen zurück: `EngineStarted`, `EngineStopped(reason)`, `Stalled(count)`,
    `Shifted(gear)` und `PedalsInStandby`.
  - In M1 werden diese Ereignisse nur protokolliert. Ab M3 und M5 lösen sie Ton und Anzeige
    aus, ohne dass `Drive` geändert werden muss.
  - Truthahn und Pong (M7, M8) kommen später als eigene Modi dazu. Jetzt gibt es dafür noch
    keine Hooks.
- **Hauptschleife:** Sie bleibt bei `queue.get(timeout)` mit 50 Hz. `dt` kommt aus
  `time.monotonic()` und wird auf höchstens 0,1 s begrenzt, damit das Auto nach einem
  Hänger nicht springt. Der Umbau auf die pygame-Schleife kommt mit M5.

## Fahrzeugmodell

> **Überholt durch [Meilenstein 3](meilenstein3.md):** Die Physik rechnet jetzt engine-sim,
> `sim.Car` ist nur noch Steuerlogik. Das Modell unten lebt vereinfacht als Ersatzmodell
> in `ferrari/simple_engine.py` weiter (Tests, Rückfallebene). Die Werte und Parameter in
> diesem Abschnitt gelten nicht mehr.

| Größe | Modell |
|---|---|
| Drehzahl im Gang | `rpm = v_kmh / kmh_per_1000rpm[gang] * 1000` |
| Drehzahl im Leerlauf | strebt zu `idle + gas·(max − idle)`, begrenzt durch Hochdreh- und Abfallrate |
| Schleifende Kupplung (1. Gang, v < `clutch_kmh`) | `rpm = max(rpm_aus_v, idle + gas·(launch_rpm − idle))` |
| Antrieb | `a = gas · drehmoment(rpm) · accel_scale / kmh_per_1000rpm[gang] · nitro_faktor` (kleine Gänge ziehen stärker) |
| Drehmomentkurve | Stützpunkte in der Konfiguration, linear interpoliert |
| Widerstand | `a_roll + c_luft·v²`, dazu Motorbremse proportional zur Drehzahl, solange im Gang kein Gas gegeben wird |
| Bremse | `bremse · max_brake` |
| Begrenzer | Bei `rpm ≥ max_rpm` fällt die Leistung für `limiter_cut_s` aus. Die Anzeige bleibt kurz stehen, damit „HOCHSCHALTEN!“ nicht flackert. |
| Abwürgen | Im Gang und außerhalb der Kupplungszone: Warnung unter `warn_rpm`, Abwürgen unter `stall_rpm` |
| Haftungsverlust | Höchster Wert aus Lenkgeschwindigkeit·v, Antriebsbeschleunigung und Bremsverzögerung (bei v > `min_kmh`), jeweils über seiner Schwelle |

Folge: Im 1. Gang kann man nicht abwürgen. Fährt man im 2. Gang an oder bremst ohne
Runterzuschalten, würgt man den Motor ab. Das ist so gewollt.

Werte nach der ersten Abstimmung am PC (am Lenkrad noch zu prüfen):

```yaml
drive:
  idle_rpm: 900
  warn_rpm: 1300
  stall_rpm: 600
  max_rpm: 8500
  launch_rpm: 2500
  clutch_kmh: 15
  rev_up_rpm_s: 9000
  rev_down_rpm_s: 5000
  # Spitze je Gang bei max_rpm: 80/125/170/215/265/320 km/h
  kmh_per_1000rpm: [9.4, 14.7, 20.0, 25.3, 31.2, 37.6]
  torque_curve: [[1000, 0.6], [4000, 0.9], [6500, 1.0], [8500, 0.85]]
  accel_scale: 110
  rolling_resistance: 0.3     # m/s²
  air_drag: 0.00024           # m/s² pro (m/s)²
  engine_brake: 1.5           # m/s² bei max_rpm
  max_brake: 10.0             # m/s²
  limiter_cut_s: 0.08
  idle_timeout_s: 60
  skid: {steer_rate: 3.0, accel: 8.0, brake: 8.0, min_kmh: 20}
  nitro_power: 1.0            # Platzhalter für M10
```

Ziele für die Abstimmung: 0–100 km/h in etwa 3 bis 4 s, Spitze 300 bis 320 km/h. Damit
sind die Fernseh-Effekte ab 200, 250 und 280 km/h erreichbar, aber nicht nebenbei.
`python -m ferrari.sim` gibt eine Tabelle mit Volllastzeiten aus. Mit ihr lassen sich die
Werte am PC abstimmen. Stand mit den Werten oben:

| 0–100 | 0–200 | 0–250 | 0–280 | 0–300 | Spitze | Ausrollen 100→50 in N / im 4. |
|---|---|---|---|---|---|---|
| 3,2 s | 9,9 s | 16,5 s | 23,3 s | 30,3 s | 319 km/h (Begrenzer im 6.) | 34 s / 15 s |

Der erste Luftwiderstand (0,0011) war zehnmal zu hoch: Damit kam das Auto nur auf
188 km/h. Haftungsverlust beim Anfahren gibt es nur im 1. Gang bei viel Gas. Bei einer
Vollbremsung liegt der Wert bei etwa 0,5.

## Modi

- **Standby → Fahrt:** Das Zündschloss wird betätigt. Das Auto startet in N mit `idle_rpm`.
- **Fahrt → Standby**, jeweils mit `EngineStopped(reason)`:
  - Zündschloss
  - `idle_timeout_s` lang Gas und Bremse unter der Totzone
  - Abwürgen: Der Zähler wird erhöht und gespeichert. `Stalled(count)` meldet auch, ob
    `count % 10 == 0`.
- **Pedale im Standby:** `PedalsInStandby` wird gemeldet, gedrosselt auf höchstens alle paar
  Sekunden. Die Anzeige dazu kommt in M5.
- **Schaltwippen** wirken nur im Fahrtmodus.
- **Ersatz-Zündschloss:** `wheel.ignition_button` in `config.yaml` (Index eines
  Lenkradknopfs, `null` = aus). Der Knopf wirkt wie ein Wechsel des Zündschlosses und steht
  in keiner Soundliste (M9).
  - Am Pi ist keine Tastatur angeschlossen, und am Auto soll man ohne Laptop fahren können.
  - Der Eintrag wird entfernt, sobald das echte Zündschloss verbaut ist.

## Schritte

1. **Lenkradknöpfe bestimmen** ✓
   - Linke Wippe ist Knopf 4 (runter), rechte Wippe Knopf 5 (hoch).
   - Ersatz-Zündschloss ist D-Pad oben. Die Diagonalen oben-links und oben-rechts zählen
     mit, damit ein leicht schräger Druck nicht doppelt schaltet.
   - Das Lenkrad schickt in Ruhe 25 bis 85 Reports pro Sekunde, beim Lenken 100. Das
     reicht, um die Lenkgeschwindigkeit zu berechnen.
2. ✓ **Konfiguration:** `DriveConfig` mit Prüfung (Gänge aufsteigend,
   `stall < warn < idle < max`, Drehmomentkurve sortiert, Knopf-Indizes verschieden). Tests in
   `test_config.py`.
3. ✓ **`sim.py` und `test_sim.py`:**
   - Anfahren im 1. Gang ohne Abwürgen; im 2. Gang aus dem Stand wird abgewürgt
   - Begrenzer greift; die Spitze im 1. Gang liegt bei etwa 80 km/h
   - In N folgt die Drehzahl dem Gas
   - Ausrollen langsam, Bremse und Motorbremse spürbar stärker
   - Spitze und 0–100-Zeit im Zielbereich
   - Gangbereich N bis 6 begrenzt
   - Haftungsverlust bei Vollbremsung und schnellem Lenken
4. ✓ **`drive.py` und `test_drive.py`:**
   - Zündschloss und Ersatzknopf schalten in beide Richtungen um
   - Timeout nach 60 s, mit gefälschtem `dt` getestet
   - Abwürgen erhöht den Zähler im Store und führt in den Standby
   - Schaltwippen werden im Standby ignoriert
5. ✓ **In `__main__.py` einbinden:** Ereignisse auf INFO protokollieren, mit `-v` zusätzlich
   einmal pro Sekunde eine Statuszeile.
6. ✓ **`tools/dash.py`:**
   - Eine curses-Anzeige wie `monitor.py`, mit Geräte-Threads und `Drive` im selben Prozess.
   - Sie zeigt km/h, Gang, Drehzahl als Balken, Warnungen, Haftungsverlust, Modus,
     Leerlauf-Timer und Abwürg-Zähler.
   - Sie dient auch als Probelauf für den Inhalt des Fahrbildschirms in M5.
7. **Test auf dem Pi** (Tests ✓, Probefahrt am Lenkrad offen): `tools/deploy.sh`, dort `pytest`, dann
   `ssh -t ferrari@ferrari.local 'cd ferrari && .venv/bin/python -m tools.dash'`. Am Lenkrad
   fahren und die Werte abstimmen.
8. ✓ **`decisions.md` ergänzen:** Modell, gewählte Werte, Schnittstelle von `Drive` für M2, M3
   und M5.

## Entscheidungen

- **Runterschalten, das über `max_rpm` führen würde, wird verweigert** und protokolliert.
  Die Alternative wäre, den Gang einzulegen und den Begrenzer greifen zu lassen. Die
  Verweigerung verzeiht mehr und erspart Sonderfälle beim Ton.
- **Drehzahlsprünge beim Schalten** werden leicht geglättet (ca. 0,1 s). Das hilft dem
  Motorsound in M3, ohne die Simulation zu verfälschen.
