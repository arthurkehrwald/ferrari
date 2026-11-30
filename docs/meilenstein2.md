# Meilenstein 2: Ventilatoren

Plan für die Umsetzung. Grundlage: [plan.md](../plan.md), [decisions.md](decisions.md),
[pins.md](pins.md).

## Umfang

Dazu gehört:
- Relais-Firmware aufspielen und die Zuordnung Kanal → Relais prüfen
- Polarität des Relaisboards und Failsafe mit echter Hardware prüfen
- Ventilatorstufe aus `car_state.speed_kmh`, mit Hysterese und Mindestdauer pro Stufe
- Aus im Standby und bei Schalter „Ventilatoren An/Aus“ auf Aus
- Ventilatoren beim Beenden der Software aktiv abschalten
- Anzeige der Stufen in `tools/dash.py`
- Abnahme ohne Netzspannung (Durchgangsprüfung), danach mit Netzspannung

Nicht dazu gehören: Ventilatorsymbol auf dem Fernseher (M5), Abschalten während des
Truthahn-Spiels (M8). Für M8 reicht es, `Fans` dann wie im Standby zu behandeln.

## Ausgangslage

- Am Pi hängen T80, Pico und Pro Micro (`/dev/ferrari-*` vorhanden). Der Dienst ist gestoppt.
- `Relay.set_fan(index, stage)` und `protocol.fan_bits()` gibt es schon (M0). Es fehlt die
  Logik, wann welche Stufe gilt.
- Ein Ventilator hängt an r1, r2, r3. Das Relaisboard hat noch keine Netzspannung.

### Verkabelung Pro Micro → Relaisboard

Die erste Verkabelung (r1 an D0 usw.) passte nicht zur Firmware. Sie ist jetzt an die
Firmware angepasst, Kanal n = Relais r(n+1), wie in [pins.md](pins.md):

| Relais | r1 | r2 | r3 | r4 | r5 | r6 | r7 | r8 | r9 | r10 | r11 | r12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Pin | D2 | D3 | D4 | D5 | D6 | D7 | D8 | D9 | D10 | D16 | D14 | D15 |

- D0/D1 bleiben frei, die Firmware bleibt unverändert.
- r13 bis r16 (A0 bis A3) sind noch nicht verdrahtet. r13 ist der Fernseher (Kanal 12).
- Nach einem Reset und im Bootloader sind alle Pins hochohmig. Bei einem active-low Board mit
  Optokopplern fließt dann kein Strom durch die Optokoppler-LED, die Relais bleiben aus. Das
  wird in Schritt 2 geprüft.

## Aufbau

```
ferrari/fans.py      Stufenlogik, rein rechnerisch (keine Geräte, keine Uhr), wie sim.py
ferrari/config.py    + FanConfig (Abschnitt "fans")
ferrari/__main__.py  Fans pro Tick aufrufen, Ergebnis an relay.set_fan(); beim Beenden aus
tools/dash.py        + Relay-Thread, Anzeige der Stufen
tests/test_fans.py, tests/test_config.py
```

- **`fans.Fans`**:
  - `update(dt, speed_kmh: float | None, enabled: bool) -> list[int]` liefert die Stufe
    (0 bis 3) jedes Ventilators. `speed_kmh` ist `None` im Standby.
  - Kennt weder Relais noch Uhr. Damit lassen sich Hysterese und Mindestdauer mit gefälschtem
    `dt` testen, wie in `test_drive.py`.
- **Hauptschleife** nach `drive.tick()`:
  `update_fans()` in `__main__.py` (auch von `tools/dash.py` genutzt) übergibt
  `car_state.speed_kmh` (im Standby `None`) und `fans_enabled()`: Der Schalter `fans.switch`
  (Name unter `pico.switches`) ist geschlossen = aus. Ist der Pico nicht konfiguriert, gilt
  „frei“, weil `pico.state` nach einem Verbindungsverlust den alten Stand hält.
  `set_fan()` sendet nur bei einer Änderung der Maske, der Aufruf pro Tick ist also billig.
  Stufenwechsel werden auf INFO protokolliert (in `Fans`, nicht im Relay-Thread).
- **Beenden:** Im `finally` erst alle Ventilatoren auf 0 setzen, kurz warten, bis das `R`
  gesendet ist, dann die Threads stoppen. Ohne das laufen die Ventilatoren nach einem
  `systemctl stop` noch 1 s bis zum Firmware-Timeout weiter. Der Fernseher bleibt an.

## Stufenlogik

Konfiguration (Vorschlag, wird an der Probefahrt abgestimmt):

```yaml
# Ventilatoren (Meilenstein 2). Welche Relais: relay.fans
fans:
  # Ab dieser Geschwindigkeit gilt Stufe 1, 2, 3 (km/h, aufsteigend)
  thresholds_kmh: [15, 90, 180]
  # Zurückgeschaltet wird erst, wenn die Geschwindigkeit so weit unter der Schwelle liegt
  hysteresis_kmh: 10
  # Eine Stufe bleibt mindestens so lange, bevor die Geschwindigkeit sie wieder ändert
  min_stage_s: 3.0
  # Mehrere Ventilatoren schalten nacheinander (Einschaltstrom, Klackern)
  stagger_s: 0.4
```

Begründung der Schwellen: 0–100 km/h dauert 3,2 s, 0–200 km/h 9,9 s, die Spitze liegt bei
319 km/h. Stufe 1 kommt also sofort nach dem Anfahren, Stufe 3 erst bei ernsthaftem Fahren.

Regeln:

| Situation | Verhalten |
|---|---|
| Geschwindigkeit steigt über eine Schwelle | Zielstufe sofort, frühestens `min_stage_s` nach dem letzten Wechsel |
| Geschwindigkeit fällt | Zielstufe erst unter `Schwelle − hysteresis_kmh`, ebenfalls nach `min_stage_s` |
| Sprung über mehrere Schwellen | direkt in die Zielstufe, ein Wechsel |
| Standby (`speed_kmh is None`) | sofort 0, ohne Mindestdauer |
| Schalter auf Aus | sofort 0, ohne Mindestdauer |
| Schalter wieder an / Motor gestartet | normal nach Geschwindigkeit, ohne Wartezeit |
| Mehrere Ventilatoren | gleiche Zielstufe, Wechsel nacheinander im Abstand `stagger_s` (auch beim Ausschalten) |

- **Warum die Mindestdauer nicht beim Abschalten gilt:** Standby und Schalter sind bewusste
  Bedienhandlungen. Wer den Schalter umlegt, erwartet, dass die Ventilatoren sofort ausgehen.
  Klappern entsteht dadurch nicht, weil das selten passiert.
- **Mindestdauer zählt pro Ventilator** ab seinem letzten Wechsel. So verschiebt der Versatz
  durch `stagger_s` nichts.
- **Prüfung in `FanConfig`:** Schwellen streng aufsteigend und > 0, Abstand zwischen zwei
  Schwellen größer als `hysteresis_kmh` (sonst überspringt das Zurückschalten eine Stufe),
  `min_stage_s ≥ 0`, `stagger_s ≥ 0`.

### Anzahl Ventilatoren

Angeschlossen ist zunächst einer. `relay.fans` bekommt deshalb nur `[[0, 1, 2]]`, die anderen
drei Einträge werden auskommentiert. Sonst klackern r4 bis r12 bei jeder Fahrt mit, ohne dass
etwas daran hängt. `Fans` nimmt die Anzahl aus `len(relay.fans)`.

## Schritte

1. ✓ **Firmware prüfen und aufspielen**
   - Verkabelung an die Firmware angepasst (siehe oben), `PINS` bleibt.
   - `tools/deploy.sh`, dann auf dem Pi `tools/flash_relay.sh`, damit sicher der Stand aus
     dem Repo läuft. Danach `?` → `HELLO relay 1`.
2. ✓ **Relaisboard ohne Netzspannung prüfen** (nur Spulenversorgung JD-VCC / VCC, 5 V)
   - **Polarität:** Nach dem Einstecken müssen alle Relais-LEDs aus sein und nichts klicken.
     Klicken alle sofort an, ist das Board active-high: `ACTIVE_LOW 0`, neu flashen.
   - **Zuordnung:** In `tools/monitor.py` die Kanäle 0 bis B einzeln umschalten. Kanal n muss
     r(n+1) klicken lassen.
   - **Failsafe:** Einige Relais einschalten, `monitor.py` mit `kill -9` beenden. Nach etwa
     1 s fallen sie ab, ein in der Keep-Maske eingetragener Kanal bleibt an.
   - **Reset:** Pro Micro abstecken und wieder anstecken. Dabei darf kein Relais kurz anziehen
     (Pins hochohmig, dann zuerst Pegel, dann Ausgang).
   - **Ergebnis 30.11.:** Polarität active-low ✓, Zuordnung r1 bis r12 ✓ (nach Tausch zweier
     Leitungen), Failsafe mit Keep-Maske ✓ (`T` nach ≈ 1 s).
     **Fehler:** Ist der Pro Micro stromlos (USB ab), ziehen *alle* Relais an, also auch alle
     Ventilatoren auf Stufe 3. Ursache: Der Eingang des Relaisboards hängt am externen 5 V.
     Strom fließt von dort durch die Optokoppler-LED in den Pin und über dessen Schutzdiode in
     die stromlose Versorgung des Pro Micro. Für die Optokoppler sieht das aus wie LOW.
     Das Board (RELM-16) hat keinen Jumper VCC–JD-VCC, die Versorgungen lassen sich nicht
     trennen. **Abhilfe:** +5 V der Schraubklemme zusätzlich an RAW des Pro Micro (Details in
     [pins.md](pins.md)). Nachtest ✓: Ohne USB läuft der Pro Micro weiter, nach ≈ 1 s
     fallen die Relais ab, ein Keep-Kanal bleibt an.
3. ✓ **Ventilator ohne Netzspannung prüfen** (selbst gemacht: r1 = Stufe 1, r1+r2 = Stufe 2,
   r1+r2+r3 = Stufe 3, passt zu `fan_bits()`) (Durchgangsprüfer am Ventilatorstecker)
   - Welche Ader ist welche Stufe? Die niedrigste Stufe hat meist den größten
     Wicklungswiderstand. Notfalls mit dem Originalschalter des Ventilators vergleichen.
   - Für jede Stufe 0 bis 3 (per `monitor.py`: 0 = `000`, 1 = `001`, 2 = `011`, 3 = `111`)
     darf genau die erwartete Wicklung Durchgang zur Phase haben, bei 0 keine.
   - Auch die unerlaubten Masken (`010`, `100`, `110`, `101`) durchprobieren: Höchstens eine
     Wicklung darf Durchgang haben. Das belegt die Kurzschlussfestigkeit der Verdrahtung.
4. ✓ **`FanConfig`** in `config.py` und `config.yaml`, mit Tests in `test_config.py`.
5. ✓ **`fans.py` und `test_fans.py`:**
   - Hochschalten über jede Schwelle, Sprung 0 → 3 in einem Wechsel
   - Hysterese: Pendeln um eine Schwelle (± 5 km/h) wechselt nicht
   - Mindestdauer: Schneller Wechsel wird verzögert, nach `min_stage_s` nachgeholt
   - Standby und Schalter: sofort 0, auch innerhalb der Mindestdauer
   - Versatz: Bei zwei Ventilatoren schaltet der zweite `stagger_s` später
   - Ein einzelner Ventilator wird durch den Versatz nicht verzögert, und Abschalten durch
     Standby oder Schalter startet keine Mindestdauer (sonst liefe er beim Wiedereinschalten
     erst nach 3 s an)
6. ✓ **Einbinden** in `__main__.py` (siehe Aufbau), mit Abschalten beim Beenden. Mit `-v`
   zeigt die Statuszeile auch die Stufen.
7. ✓ **`tools/dash.py`:** Relay-Thread mitstarten, Zeile „Ventilatoren“ mit Stufe pro
   Ventilator, Relaismaske gesetzt/bestätigt und Schalterstellung. Damit lässt sich die
   Abstimmung bei der Probefahrt machen.
8. ✓ **Probefahrt ohne Netzspannung:** Mit `tools.dash` fahren, die Relais klicken hören und die
   Schwellen grob abstimmen. Prüfen: Zündschloss aus → sofort aus; Abwürgen → sofort aus;
   kein Klappern beim Pendeln um eine Schwelle.
9. ✓ **Abnahme mit Netzspannung** (Relaisboard auf isolierender Unterlage, noch ohne Gehäuse):
   - Jede Stufe einmal per `monitor.py`, dann eine Probefahrt.
   - Dienst stoppen (`systemctl --user stop ferrari`): Ventilator geht sofort aus.
   - USB des Pro Micro abziehen: Ventilator geht aus.
   - **Befund: Das Lenkrad trennt sich beim Schalten der Netzlast** (USB-Disconnect im
     Kernel-Log, danach sofortiges Neuverbinden). Ohne Netzspannung, bei gleichem Klicken
     der Relais, kam es nie vor. Pico und Pro Micro sind nicht betroffen, keine Unterspannung
     am Pi (`get_throttled` = 0).
   - Sauberer Test, Lenkrad nicht berührt, 11 Stufenwechsel alle 4 s: 2 Trennungen, beide
     beim **Ausschalten aus Stufe 3 bzw. 2** (`111 → 000`, `011 → 000`). Einschalten,
     Hochschalten und Ausschalten aus Stufe 1 lösten nichts aus. Passt zum Abschaltfunken
     einer induktiven Last.
   - **Abhilfe (offen):** RC-Glied 0,1 µF X2 + 100 Ω parallel zu jedem Ventilator (zwischen
     gemeinsamem Anschluss und N), Ferritkern am USB-Kabel des Lenkrads, 230-V-Leitungen
     getrennt von USB führen. Danach denselben Test wiederholen (Messlatte: 2 von 11).
10. ✓ **`decisions.md` ergänzen:** Pinbelegung, Stufenlogik, gewählte Werte, Ergebnis der
    Polaritätsprüfung. Offenen Punkt „Relaisboard noch nicht angeschlossen“ schließen.

## Entscheidungen

- **Schalterlogik „Ventilatoren An/Aus“:** Schalter geschlossen = Ventilatoren aus. Offen
  (oder Konsole nicht verdrahtet, oder Pico nicht verbunden) = Ventilatoren laufen. Grund: Die
  Konsole ist noch nicht verdrahtet, und ein offener Eingang darf die Ventilatoren nicht
  dauerhaft stilllegen. Laut plan.md *schaltet* der Schalter die Ventilatoren *aus*, das passt
  dazu. `fans.switch: null` schaltet die Abfrage ganz ab.
- **Alle Ventilatoren gleiche Stufe**, nur zeitversetzt. Die Alternative wäre, die
  Ventilatoren gestaffelt zuzuschalten (Ventilator 2 erst ab Stufe 3 von Ventilator 1 usw.),
  das ergibt bis zu 12 Abstufungen. Bei Ventilatoren, die alle geradeaus blasen, ist das
  kaum zu spüren, macht aber die Konfiguration unübersichtlich. Kann später nachgerüstet
  werden, wenn mehr Ventilatoren hängen.
- **Keine Logik in der Firmware.** Mindestdauer und Hysterese liegen auf dem Pi, wie in
  decisions.md vorgesehen. Die Firmware bleibt ein reiner Maskensetzer mit Failsafe.

## Offene Punkte

- **Lenkrad-Trennungen beim Schalten der Netzlast** (Schritt 9): RC-Glied besorgen, einbauen,
  Test wiederholen.

- Betriebsspannung der Ventilatoren (power.md): Bei 230 V reicht das Relaisboard. Kontakt-
  belastbarkeit der Relais prüfen (meist 10 A / 250 V AC, für Ventilatoren ausreichend).
- Gehäuse/Berührschutz für das Relaisboard (parts.md, Stand „?“), bevor Netzspannung anliegt.
- Mit mehreren Ventilatoren: Einschaltstrom gemeinsam auf einer Steckdose, `stagger_s` prüfen.
