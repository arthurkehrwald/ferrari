# Technische Entscheidungen

Was in den Meilensteinen 0 bis 4 entschieden wurde, warum, und was daraus für die weiteren Meilensteine
folgt. Pins: [pins.md](pins.md), Protokoll: [protocol.md](protocol.md).

## Aufbau der Software

```
ferrari/            Python-Paket, Start mit  python -m ferrari
  __main__.py       Takt (50 Hz), Signale, Watchdog
  app.py            App: das ganze Auto (Geräte, Lautstärken, Drive, Ton, Ventilatoren, CD,
                    LEDs, Matrix), genutzt vom Dienst und von tools/dash.py
  cdplayer.py       CD-Spieler: CD in den RAM lesen, über pw-play spielen, Zustand, LEDs
  marquee.py        Text für die LED-Matrix (CP437-Schrift, Lauftext)
  scanner.py        Lauflicht der LED-Matrix (wie KITT)
  sim.py            Steuerlogik ums Auto (Kupplung, Schalten, Anlassen, Warnungen),
                    python -m ferrari.sim zum Abstimmen
  engine.py         engine-sim: Skript aus config.yaml, Zustand, Audio-Thread (pw-play)
  simple_engine.py  Ersatzmodell ohne engine-sim (Tests, Rückfallebene)
  sounds.py         Samples (Quietschen, Partytröte) über pygame.mixer
  drive.py          Modi Standby/Fahrt, meldet Ereignisse für Ton und Anzeige
  config.py         config.yaml -> Dataclasses, mit Prüfung und Fehlermeldungen mit Pfad
  persist.py        Zähler, Highscore, Lautstärken als JSON, atomar und verzögert geschrieben
  protocol.py       Kodieren und Dekodieren der Zeilen zu Pico und Pro Micro, Relaismasken
  audio.py          Lautstärke der virtuellen Sinks über pactl
  sdnotify.py       sd_notify für den systemd-Watchdog, ohne Abhängigkeit
  devices/          Lenkrad (hidraw), Pico und Pro Micro (seriell), CD-Laufwerk (ioctl),
                    LED-Matrix (SPI), je ein Thread
  blink.py          gemeinsamer Blinktakt (Fernseher, später LED-Streifen)
  tv/               Fernseher: Anzeige, Fahranzeige, Programm, Videos, Testbild, Vorschau
engine-sim/         Submodul: Fork von engine-sim (Branch headless-linux), Build mit
                    tools/build_engine.sh
sounds/             Samples, Herkunft in sounds/CREDITS.md (Partytröte noch Platzhalter)
firmware/pico/      MicroPython
firmware/relay/     Arduino (C++)
tools/              monitor.py, dash.py, tv_video.py, flash_pico.sh, flash_relay.sh, deploy.sh
fonts/              Schriften für den Fernseher, Lizenzen in fonts/CREDITS.md
tests/              pytest, läuft auf PC und Pi
```

### Threads und Ereignisse

Jedes Gerät läuft in einem eigenen Thread. Der Thread verbindet sich selbst neu, wenn das Gerät
fehlt oder abgesteckt wird (Versuch jede Sekunde), und legt Ereignisse (`ButtonPressed`,
`SwitchChanged`, `EncoderTurned`, `AnalogChanged`, `WheelButton`, `Connected`, `Lost`) in eine
gemeinsame Queue. Die Hauptschleife ist der einzige Ort mit Programmlogik.

- **Lenkrad und Pedale** sind ein Zustand und kein Ereignisstrom: `wheel.state` wird bei jedem
  HID-Report atomar ersetzt und von der Hauptschleife gelesen. Nur Lenkradknöpfe erzeugen
  Ereignisse. Beim Abstecken wird der Zustand auf „alles losgelassen“ gesetzt.
- **Ausgaben** (Relais, Pico-Ausgänge, LEDs) laufen über Methoden der Gerätethreads
  (`relay.set_fan()`, `pico.set_output()`, `pico.send_leds()`). Sie sind threadsicher, und den
  gewünschten Zustand stellen die Threads nach einem Neuverbinden selbst wieder her.
- Die Hauptschleife meldet sich bei jedem Durchlauf beim systemd-Watchdog. Hängt sie, startet
  systemd den Dienst nach 10 s neu. Das ist getestet.

**Für die nächsten Meilensteine:** Die Modi (Standby, Fahrt, Truthahn, Pong) kommen in die
Hauptschleife oder in eigene Module, die sie pro Tick aufruft. pygame braucht ohnehin eine
Schleife im Hauptthread; die bestehende 50-Hz-Schleife sollte dafür zur pygame-Schleife werden
(`clock.tick(fps)` statt `queue.get(timeout)`). Blockierende Arbeit (pactl, Dateizugriffe,
CD lesen) gehört in Threads, sonst ruckelt die Anzeige und der Watchdog schlägt zu.

### Konfiguration

- **Eine Datei, eine Quelle:** Auch die Pico-Pinbelegung steht in `config.yaml`. Der Pi schickt
  sie beim Verbinden per `CFG` an den Pico. Eine neue Belegung braucht also nur einen Neustart
  der Software, kein Flashen.
- **Die Relais-Pins** sind dagegen fest in der Firmware. Grund: Beim Einschalten muss der Pro Micro
  die Relais sofort sicher abschalten, bevor der Pi überhaupt da ist. In `config.yaml` steht nur,
  welches Gerät an welchem der 16 Kanäle hängt.
- Die Prüfung sammelt alle Fehler und nennt den Pfad (`pico.analog.pong_left: GP5 hat keinen ADC`).
  Mit falscher Konfiguration startet das Programm nicht (Exit-Code 2).
- Neue Abschnitte (Fahrphysik, Fernseher, …) kommen erst mit ihren Meilensteinen dazu. Dafür
  jeweils eine Dataclass in `config.py` ergänzen und in `_parse()` lesen.

### Persistenz

- JSON in `/var/lib/ferrari/state.json`. Geschrieben wird über eine Temp-Datei, fsync und rename,
  danach wird auch das Verzeichnis gesynct. Ein Stromausfall hinterlässt also entweder die alte
  oder die neue Datei.
- Geschrieben wird frühestens 2 s nach der letzten Änderung (`persist.save_delay_s`). Schnelles
  Drehen am Lautstärkeregler erzeugt so nur einen Schreibvorgang. Beim Beenden wird sofort
  geschrieben.
- Eine kaputte Datei oder unbekannte Schlüssel führen zu Standardwerten statt zu einem Absturz.
- **Zurücksetzen** (laut Plan nur per SSH): Dienst stoppen, Datei bearbeiten oder löschen,
  Dienst starten.

## Mikrocontroller

### Protokoll

Zeilenbasiertes ASCII statt eines Binärprotokolls: Man kann es mit `screen` oder einem
Zehnzeiler mitlesen und von Hand testen, und Fehlermeldungen von MicroPython landen lesbar im Log.
Die Bandbreite reicht für alles außer möglicherweise den LED-Frames (siehe unten).

Beide Seiten prüfen die Gegenseite: Der Pi konfiguriert und schaltet nur, wenn `HELLO` den
richtigen Gerätetyp und die richtige Protokollversion meldet. Bei inkompatiblen Änderungen am
Protokoll also `PICO_PROTOCOL` bzw. `RELAY_PROTOCOL` in `protocol.py` und `VERSION` in der
Firmware gemeinsam erhöhen.

### Pico: MicroPython

- **Warum MicroPython:** Es ist dieselbe Sprache wie auf dem Pi, und Updates gehen vom Pi aus per
  `mpremote`, ohne BOOTSEL-Taste. `tools/flash_pico.sh --micropython` schickt den Pico per
  Software in den Bootloader und installiert MicroPython neu (Version im Skript festgelegt).
- **Taster** werden jede Millisekunde abgefragt und in Software entprellt (`debounce_ms`).
  **Drehgeber** laufen über Hardware-Interrupts mit Quadratur-Tabelle. Der Pico meldet Rohschritte,
  der Pi rechnet in Raststufen um (`encoder_steps_per_detent`).
- **Analogwerte** werden alle 20 ms gelesen, geglättet (exponentiell) und nur bei Änderungen über
  `analog_deadband` gemeldet. Die Anschläge (0 und 4095) sind trotz Glättung erreichbar. Offene
  ADC-Eingänge ohne Poti schwanken stark und erzeugen viele Meldungen. Deshalb protokolliert die
  Hauptschleife `AnalogChanged` nur im Debug-Log.
- **Snapshot jede Sekunde:** Er dient als Heartbeat und gleicht verlorene Ereignisse aus. Der erste
  Snapshot nach dem Verbinden wird still übernommen: Die Stellung des Zündschlosses beim Start
  löst nichts aus, wie im Plan gefordert.
- Der Pi ignoriert nach einem `CFG` eine Sekunde lang weitere `HELLO`s. Sonst wurde der Pico beim
  Verbinden mehrfach konfiguriert, weil mehrere `?`-Anfragen gleichzeitig unterwegs waren.
- **Kein Watchdog auf dem Pico:** `mpremote` unterbricht das Programm für Updates, ein Watchdog
  würde den Pico dabei neu starten. Bei einer Python-Exception meldet die Firmware `ERR Absturz`
  und startet neu.

**Offen für Meilenstein 6 (LEDs):** Das Format `L <hex>` ist vorläufig. In MicroPython wird
stdin Byte für Byte gelesen. Ein ganzer Frame mit 300 LEDs sind 1800 Hex-Zeichen, und das ist
für 50 fps vermutlich zu langsam. Zwei Möglichkeiten:
- **Der Pi rendert, schnellere Übertragung:** Binär übertragen und in größeren Blöcken lesen
  (z.B. `machine.USBDevice` oder `sys.stdin.buffer.readinto`).
- **Der Pico rendert selbst:** Der Pi schickt nur Parameter (Geschwindigkeit, Modus, Farbe).
  Das braucht viel weniger Bandbreite, und die Animation bleibt flüssig, auch wenn der Pi kurz
  hängt. Dafür liegt dann Logik in der Firmware.

Dort wird auch der PIO-Treiber gebaut, und dort muss die Firmware die Helligkeitsgrenze
(`brightness` aus `CFG`) selbst erzwingen.

### Pro Micro: Arduino

- **Firmware:** Kompiliert als `arduino:avr:micro`. Der Klon meldet sich als Arduino Micro
  (2341:8037), Pinbelegung und 16 MHz passen. arduino-cli liegt in `~/.local/bin` und wird von
  `setup.sh` installiert.
- **Generische Firmware:** Sie setzt nur 16-Bit-Masken. Weil die Relaiskette Kurzschlüsse in der
  Hardware ausschließt, muss sie nichts über Ventilatoren wissen. Die Umrechnung von Stufe zu
  Relais steht in `protocol.fan_bits()`.
- **Mindestdauer pro Stufe** (gegen Relaisklappern) und Hysterese liegen auf der Pi-Seite in
  `ferrari/fans.py` (Meilenstein 2).
- **Failsafe:** Kommt 1 s lang kein `R`, gehen alle Relais aus, außer denen in der Keep-Maske.
  Die Keep-Maske ist `keep_on_timeout` in `config.yaml`, aktuell nur der Fernseher. Das ist
  getestet: Wenn die Software hängt oder neu startet, gehen die Ventilatoren aus, das Bild bleibt.
- **Polarität:** Die Firmware nimmt ein active-low Relaisboard an. Das ist eine Compile-Zeit-
  Konstante und keine Einstellung, damit sie schon vor dem ersten Kontakt zum Pi stimmt.
- **Kein Watchdog:** Bei manchen Caterina-Bootloadern von Klonen führt ein Watchdog-Reset zu einer
  Boot-Schleife im Bootloader, und die Firmware ist sehr einfach.

## Audio

### Zwei virtuelle Sinks

`ferrari-music` und `ferrari-effects` sind PipeWire-Loopbacks
([setup/pipewire/50-ferrari.conf](../setup/pipewire/50-ferrari.conf)) und leiten auf den
Standard-Ausgang weiter. Die Lautstärke wird am Sink gesetzt, nicht im Programm, das abspielt.

**Für die nächsten Meilensteine:** Jeder Ton muss auf den richtigen Sink:
- Prozesse, die über PulseAudio ausgeben, bekommen `PULSE_SINK=ferrari-music` bzw.
  `ferrari-effects` als Umgebungsvariable, z.B. ein CD-Player wie mpv. Auch SDL/pygame gibt
  meist über den PulseAudio-Treiber aus und beachtet dann `PULSE_SINK`.
- Über PipeWire direkt geht es mit `target.object`, über ALSA mit dem PipeWire-Gerät und
  `PIPEWIRE_NODE`.
- Effekte und Motorsound kommen aus demselben Python-Prozess, die Musik aus einem eigenen. Das
  passt gut: Der Python-Prozess setzt `PULSE_SINK=ferrari-effects` vor der Initialisierung des
  Mixers, der CD-Player bekommt `ferrari-music`.

### Dauerhaft laufende Sinks

PipeWire verwirft Lautstärkeänderungen an einem Loopback-Sink, solange er im Ruhezustand
(SUSPENDED) ist. Das wurde in dieser Session beobachtet: `pactl` meldete Erfolg, der Wert blieb
bei 100 %. Deshalb haben beide Sinks `node.always-process = true`.

Folgen:
- Der DAC bleibt ständig aktiv. Das ist gewollt: kein Knacken beim Aufwachen und keine
  Verzögerung beim ersten Motorgeräusch.
- Es kostet etwas CPU. Auf dem Pi 5 war in `top` nichts zu sehen.

### Weitere Audio-Einstellungen

- **Feste Rate 48 kHz**, 256 Samples pro Zyklus (5,3 ms). Die CD (44,1 kHz) wird umgerechnet,
  dafür gibt es kein hörbares Umschalten der Rate. Braucht der Motorsound kürzere Latenz, wird
  die Zyklusgröße verkleinert. Wenn es knackt, vergrößert man sie.
- **HDMI-Audio ist abgeschaltet**
  ([setup/wireplumber/50-ferrari.conf](../setup/wireplumber/50-ferrari.conf)), sonst würde Ton an
  den Fernseher gehen.
- **Ohne DAC** hängen sich die beiden Sinks gegenseitig hintereinander, weil es keinen anderen
  Ausgang gibt. Das ist harmlos, aber Hörtests sind erst mit DAC möglich.
- **Pegel des DAC:** Muss beim ersten Test mit DAC auf 100 % bzw. 0 dB gestellt werden. Geregelt
  wird ausschließlich an den virtuellen Sinks.
- **Lautstärken nach dem Neustart:** Das Programm setzt sie beim Start aus `state.json`. Den
  eigenen Speicher von WirePlumber in `~/.local/state` würde das Overlay-FS ohnehin bei jedem
  Neustart verwerfen.
- Die Lautstärke wird asynchron per `pactl` gesetzt. Schnelles Drehen fasst ein eigener Thread zu
  einem Aufruf pro Sink zusammen, die Hauptschleife blockiert nie. Die Prozentwerte von `pactl`
  sind kubisch skaliert und damit ungefähr gehörrichtig.

### Getestet mit simulierten Drehgebern

| Drehung | Erwartet | Ergebnis |
|---|---|---|
| Musik +5 Raststufen | 50 % → 65 % | 65 % |
| Effekte −3 Raststufen | 50 % → 41 % | 41 % |
| Musik zweimal eine halbe Raststufe | zusammen eine Stufe: 68 % | 68 % |
| Effekte −100 Raststufen | bleibt bei 0 % | 0 % |

Nach 2 s wird gespeichert. Nach einem Neustart setzt das Programm die gespeicherten Werte wieder,
auch wenn die Sinks zwischendurch verstellt wurden.

## System auf dem Pi

- **Benutzerdienst statt Systemdienst:** `ferrari.service` liegt in `/etc/systemd/user/` und läuft
  dank linger ohne Login. Grund: PipeWire ist ein Benutzerdienst, ein Systemdienst kann nicht
  sauber darauf warten. `setup.sh` entfernt den alten Systemdienst.
- **Logs:** `journalctl _SYSTEMD_USER_UNIT=ferrari.service`. `journalctl --user -u ferrari` findet
  nichts, weil das Journal nicht dauerhaft gespeichert wird. Das passt zum späteren Overlay-FS.
- **Autostart** ist noch nicht aktiviert: `systemctl --user enable --now ferrari`. Solange der
  Dienst läuft, belegt er die seriellen Schnittstellen exklusiv. Monitor und Flash-Skripte
  brauchen sie frei; die Flash-Skripte stoppen den Dienst selbst.
- **Display:** `SDL_VIDEODRIVER=kmsdrm` ist gesetzt, aber ungetestet. Offen ist, ob ein
  Benutzerdienst ohne Login-Sitzung DRM-Master werden darf. Das muss zu Beginn von Meilenstein 5
  geprüft werden, notfalls mit einem udev-/seat-Workaround oder doch als Systemdienst mit
  `XDG_RUNTIME_DIR`.
- **DAC-Overlay** ist jetzt `rpi-dacpro` (passend zum Raspberry Pi DAC Pro). Der HAT hat ein EEPROM,
  würde also auch automatisch erkannt.
- **udev:**
  - feste Namen `/dev/ferrari-wheel`, `/dev/ferrari-pico`, `/dev/ferrari-relay`
  - Bootloader-Zugriff für `picotool` ohne root (Gruppe plugdev)
  - Die Pico-Regel greift erst mit MicroPython (Vendor-ID 2e8a); die alte Pinscape-Firmware hatte 1209.

### Entwicklungsablauf

- Am PC entwickeln, mit `tools/deploy.sh` per rsync auf den Pi bringen. Der Pi braucht keinen
  Schreibzugriff auf das GitHub-Repository und braucht auch keinen.
- Nach einem `deploy.sh` weicht der Klon auf dem Pi vom letzten Commit ab. Zum Aufräumen auf dem
  Pi: `git fetch && git reset --hard origin/master`.
- **Tests:** `.venv/bin/python -m pytest` auf dem Pi. Am PC braucht es eine venv mit
  `requirements-dev.txt`, pyyaml und pyserial.
- `t80_test.py` ist entfernt. `tools/monitor.py` zeigt Lenkrad, Pedale, alle Konsoleneingänge und
  die Relais live an und kann Relais schalten.

## Hardware

Entschieden nach Meilenstein 0. Details: [power.md](power.md), [parts.md](parts.md),
[pins.md](pins.md).

- **Ein 5-V-Netzteil (Mean Well RS-150-5) für alles außer dem Pi:** LED-Streifen, LED-Matrix,
  Relaisboard, HF-Modulator. Jeder Abzweig ist einzeln abgesichert, die Masse wird sternförmig
  verbunden.
- **Der Pi schaltet den Rest:** Ein Netzrelais an GPIO 17 schaltet das RS-150-5 und den
  Verstärker. Ist der Pi aus, ist damit alles aus, auch das 16er-Relaisboard (keine
  Spulenspannung). Das Relais wird vom 5-V-Pin des Pi versorgt, nicht vom Netzteil, das es
  schaltet.
- **Der Pi hat ein eigenes Netzteil** (offiziell, 27 W). Sonst drohen Unterspannung durch
  LED- und Relaislast, ein USB-Limit von 600 mA ohne PD und Störungen im Audio.
- **LED-Streifen nur rot, 10 × 60 WS2812B**, je zwei Rücken an Rücken parallel an einer
  Datenleitung. Die Pico-Konfiguration bleibt bei 5 × 60 LEDs. Nur Rot drittelt den
  Höchststrom (12 statt 36 A), sodass das Netzteil auch ohne Helligkeitsbegrenzung reicht.
- **LED-Matrix 64×8** (zwei MAX7219-Module 4-in-1) direkt am SPI0 des Pi, über einen
  74AHCT125. Ein weiterer Mikrocontroller ist nicht nötig, SPI kollidiert nicht mit dem DAC.

**Für die nächsten Meilensteine:**
- **Meilenstein 6:**
  - Das LED-Format braucht nur ein Byte pro LED (Rot). Das drittelt die Datenmenge und
    entschärft das Bandbreitenproblem von `L <hex>`. Mit 300 LEDs sind es 300 Byte pro Frame.
  - Die Pico-Firmware setzt Grün und Blau fest auf 0 und erzwingt `brightness`. Das ist
    Absicherung, nicht Komfort: Weiß würde das Netzteil überlasten.
- **Netzrelais** (vor dem ersten Aufbau):
  - `gpio=17=op,dh` in `config.txt` und `POWER_OFF_ON_HALT=1` im EEPROM über `setup.sh` setzen.
  - Prüfen, dass das Relais nach dem Herunterfahren abfällt.
  - Die Software muss das Netzrelais nicht schalten. Es folgt allein dem Zustand des Pi.
- **Matrix** (Meilenstein noch offen):
  - `dtparam=spi=on` in `setup.sh`
  - Ansteuerung mit `spidev` (wenige Register) oder `luma.led_matrix`
  - Frames nur bei Änderung senden
  - Beim Beenden löschen, weil der MAX7219 sein Bild hält
  - Ein eigener Abschnitt in `config.yaml` (SPI-Bus, Anzahl Module, Drehung, Helligkeit)

## Fahrsimulation (Meilenstein 1)

Plan und Modell im Detail: [meilenstein1.md](meilenstein1.md). Parameter: Abschnitt `drive`
in `config.yaml`.

> Seit Meilenstein 3 rechnet engine-sim die Physik (siehe unten). Was hier über das
> Fahrzeugmodell und seine Werte steht, gilt nur noch für das Ersatzmodell. Die Moduslogik,
> die Ereignisse von `Drive` und das Verhalten (verweigertes Runterschalten, Abwürgen im
> 2. Gang aus dem Stand, Begrenzer-Anzeige) gelten weiter.

### Aufbau

- **`sim.Car` kennt weder Uhr noch Geräte.** Der Aufrufer übergibt `dt`, Pedale und Lenkung.
  So lässt sich das Modell in Tests deterministisch durchrechnen.
  - `step()` liefert einen unveränderlichen `CarState`: `speed_kmh`, `rpm` (geglättet),
    `gear`, `limiter`, `power_cut`, `stall_warning`, `stalled`, `skid` (0..1) und
    `distance_m`.
- **`drive.Drive` ist der Ort für die Moduslogik.**
  - `handle(event)` bekommt alle Geräteereignisse.
  - `tick(dt, wheel.state)` läuft einmal pro Durchlauf und gibt die Ereignisse seitdem
    zurück: `EngineStarted`, `EngineStopped(reason)` mit `ignition`, `idle` oder `stall`,
    `Stalled(count)` mit `.milestone` bei 10·x, `Shifted(gear)`, `ShiftRefused(gear)` und
    `PedalsInStandby` (höchstens alle 3 s).
  - `drive.car_state` ist im Standby `None`.
- **Die Hauptschleife** begrenzt `dt` auf 0,1 s, damit das Auto nach einem Hänger nicht springt.
- **Lenkradknöpfe in der Konfiguration** sind ein Index (`WheelButton`-Ereignis) oder eine
  D-Pad-Richtung (`dpad_up`, …). D-Pad-Richtungen erzeugen kein Ereignis. `Drive` erkennt
  ihre Flanken selbst aus dem Zustand, die Diagonalen zählen mit
  (`devices.wheel.is_pressed()`).
- **Belegung am T80:** Wippe links = Knopf 4 (runter), Wippe rechts = Knopf 5 (hoch).
  - Das Lenkrad schickt 25 bis 100 Reports pro Sekunde, beim Lenken eher 100.
- **Ersatz-Zündschloss:** `wheel.ignition_button: dpad_up`, solange das echte Zündschloss
  nicht verbaut ist. Danach entfernen. Am Pi gibt es keine Tastatur, und am Auto soll man ohne
  Laptop fahren können.

### Verhalten

- **Gänge nur sequenziell:** N ↔ 1 ↔ … ↔ 6, keine eigene Taste für N.
- **Überdrehen:** Ein Gang, in dem die Drehzahl über `max_rpm` läge, wird verweigert
  (`ShiftRefused`). Aus hohen Gängen kommt man also erst unter etwa 80 km/h in den 1. Gang
  und damit nach N. Das ist bewusst so und wird erst geändert, wenn es beim Fahren stört.
- **Schleifende Kupplung:** Im 1. Gang unter `clutch_kmh` kann man nicht abwürgen.
  - Fährt man im 2. Gang an, würgt man den Motor ab.
  - Bremst man im hohen Gang bis zum Stand, kommt erst „RUNTERSCHALTEN!“, dann geht der
    Motor aus.
- **Begrenzer:** Er unterbricht die Leistung für `limiter_cut_s`, dadurch stottert der Motor.
  Im Gang ist die Geschwindigkeit an der Drehzahlgrenze gedeckelt. `limiter` hält
  „HOCHSCHALTEN!“ mindestens `limiter_hold_s` lang.
- **Werte nach der Abstimmung am PC:** 0–100 in 3,2 s, 0–200 in 9,9 s, 0–280 in 23 s, Spitze
  319 km/h (Begrenzer im 6.). Der Luftwiderstand aus dem ersten Entwurf (0,0011) war zehnmal
  zu hoch, damit kam das Auto nur auf 188 km/h. Am Lenkrad ist das noch nicht abgestimmt.
- **Haftungsverlust** (`skid`):
  - Er wächst mit dem Verhältnis zur jeweiligen Schwelle in `drive.skid`. Bei 50 % über der
    Schwelle ist er voll, danach klingt er über 0,2 s ab.
  - Auslöser sind Vollgas im 1. Gang, eine Vollbremsung (etwa 0,5) und schnelles Lenken.
  - Unter `min_kmh` gibt es kein Quietschen beim Bremsen und Lenken.
  - **Drift** (M3): Schnelles Einlenken nach außen hält den Haftungsverlust, solange das
    Lenkrad in dieselbe Richtung eingeschlagen bleibt. Er endet beim Einschwenken (unter
    `drift_release` des größten Einschlags), beim Lenken über die Mitte oder unter `min_kmh`.
    Nur für den Ton, die Fahrphysik merkt davon nichts.

### Testanzeige

`tools/dash.py` zeigt die Simulation im Terminal per SSH, bis der Fernseher läuft. Es startet
Lenkrad, Pico und `Drive` im eigenen Prozess. Der Dienst muss dafür gestoppt sein, und die
Anzeige schreibt den echten Abwürg-Zähler.

### Für die nächsten Meilensteine

- **Meilenstein 2 (Ventilatoren):** Grundlage ist `car_state.speed_kmh`, im Standby aus.
- **Meilenstein 3 (Ton)** (umgesetzt, Paddle-Schaltverhalten inklusive, siehe unten):
  - **Eingaben für den Motorsound:** `rpm` ist schon geglättet. `power_cut` liefert das
    Stottern am Begrenzer, `skid` das Quietschen.
  - **Ereignisse:** Anlassen bei `EngineStarted`, Abstellgeräusch bei `EngineStopped` mit
    `ignition` oder `idle`. Bei `stall` muss es anders klingen, und bei `Stalled.milestone`
    kommt die Partytröte.
  - **Vorgemerkt: Schaltverhalten wie bei einem Paddle-Getriebe.** Erst bauen, wenn man es
    hören kann:
    - Hochschalten unterbricht die Leistung für 0,1 bis 0,15 s, auch bei Vollgas, mit
      `power_cut` als Schalt-Timer.
    - Runterschalten gibt automatisch Zwischengas, also einen kurzen Drehzahlstoß über den
      Zielwert.
    - Bisher wechselt der Gang sofort und Gas spielt beim Schalten keine Rolle.
- **Meilenstein 5 (Fernseher):**
  - Die Anzeigen entsprechen den Feldern von `CarState`, `drive.stall_count` und
    `PedalsInStandby` (Hinweis auf den Schlüssel).
  - `tools/dash.py` ist dafür ein Probelauf.
  - Mit pygame wird die Hauptschleife zur pygame-Schleife (siehe oben), `Drive` bleibt
    gleich.
- **Meilenstein 6 (LEDs):** Bei `stall_warning` blinken die Streifen.
- **Meilenstein 8 (Truthahn):**
  - Die Spec verlangt, dass der Fahrtmodus eingefroren wird. Das geht schon, indem man
    `drive.tick()` während des Spiels nicht aufruft: Auto und Leerlauf-Timer bleiben dann
    stehen. Geräteereignisse dürfen in der Zeit nicht an `drive.handle()` gehen.
  - Neu nötig ist die Pedalsperre bis zum Loslassen, und das Zündschloss muss während des
    Spiels vorgemerkt werden.
- **Meilenstein 10 (Nitro):** `step(..., nitro=True)` multipliziert den Antrieb mit
  `nitro_power`. Das Nitro-Meter füllt sich über `distance_m`.

## Ventilatoren (Meilenstein 2)

Plan und Testergebnisse: [meilenstein2.md](meilenstein2.md). Parameter: Abschnitt `fans` in
`config.yaml`.

- **`fans.Fans` ist rein rechnerisch** wie `sim.Car`: `update(dt, speed_kmh, enabled)` liefert
  die Stufe jedes Ventilators. Die Hauptschleife gibt sie über `update_fans()` an
  `relay.set_fan()` weiter. `tools/dash.py` nutzt dieselbe Funktion.
- **Regeln:**
  - Hochschalten ab der Schwelle (15/90/180 km/h), zurück erst 10 km/h darunter.
  - Nach einem Wechsel bleibt ein Ventilator mindestens 3 s auf seiner Stufe.
  - Standby und der Schalter „Ventilatoren An/Aus“ schalten sofort ab und starten keine
    Mindestdauer. Beim Wiedereinschalten laufen die Ventilatoren also sofort an.
  - Alle Ventilatoren bekommen dieselbe Stufe, gewechselt wird im Abstand von 0,4 s
    (`stagger_s`). Ein einzelner Ventilator wird dadurch nicht verzögert.
- **Schalter:** geschlossen = aus. Offen, nicht verdrahtet oder Pico nicht verbunden = frei.
  Ein fehlender Eingang soll die Ventilatoren nicht dauerhaft stilllegen.
- **Beim Beenden** setzt die Software die Ventilatoren sofort auf 0, statt auf den
  Firmware-Timeout (1 s) zu warten. Der Fernseher bleibt an.
- **Nur angeschlossene Ventilatoren** stehen in `relay.fans`, sonst klackern leere Relais mit.
  Zurzeit ist es einer.
- **Hardware geprüft:** Board RELM-16 ist active-low. Kanal n schaltet r(n+1), der Failsafe
  greift. Der Pro Micro wird zusätzlich über RAW aus dem 5 V des Boards versorgt, weil ohne
  USB sonst alle Relais anziehen (Details in [pins.md](pins.md)).

### Für die nächsten Meilensteine

- **Meilenstein 5 (Fernseher):** Das Ventilatorsymbol mit drei Balken zeigt `fans.stages`.
- **Meilenstein 8 (Truthahn):** Während des Spiels `fans.update(dt, None, True)` aufrufen,
  wie im Standby.

## Fahrtgeräusche (Meilenstein 3)

Plan, Messungen und Testergebnisse: [meilenstein3.md](meilenstein3.md). Parameter: `drive`
und `sounds` in `config.yaml`.

### engine-sim

- **Fork als Submodul** (`engine-sim/`, Branch `headless-linux` von
  `arthurkehrwald/engine-sim`). Gebaut wird auf dem Zielrechner (`tools/build_engine.sh`,
  `-mcpu=native`), `deploy.sh` kopiert den Build nicht. Nach einer Änderung am C++-Code auf dem
  Pi erneut bauen.
- **Python-Bindung über `.pth`** in der venv, nicht kopiert.
- **Im selben Prozess per ctypes.** Physik und Synthese laufen in C++-Threads ohne GIL. Ein
  Absturz im C++-Code beendet den Dienst, systemd startet ihn neu.
- **engine-sim ist die Fahrphysik**, nicht nur der Klang. `sim.Car` steuert Zündung, Anlasser,
  Kupplung, Gang, Gas und Bremse, wie ein Fahrer mit Kupplungspedal. Abwürgen, Anlassen,
  Begrenzer und Auslaufen sind dadurch echt zu hören.
- **Das Skript wird aus `config.yaml` erzeugt:** Motor aus `drive.engine.script`/`node`,
  Fahrzeug und Getriebe aus `drive.vehicle` und `drive.gear_ratios`. Python braucht die
  Übersetzungen selbst, so gibt es nur eine Quelle.
- **Die Simulationszeit hängt am Audio.** engine-sim regelt die Schrittzahl auf den
  Füllstand des Synthesizers. Das ist im Original gewollt (Audio ist der Taktgeber). Folgen:
  - Der Audio-Thread liest immer, auch ohne pw-play (dann im Echtzeittakt verworfen). Sonst
    bleibt die Physik stehen.
  - Für Tests und Abstimmung gibt es `es_simulate()` im Fork, das genau die verlangte Zeit
    rechnet.
- **Standby pausiert die Simulation**, sobald der Motor ausgelaufen ist und das Auto steht
  (Standby bremst voll). Spart etwa 60 % eines Kerns.
- **Rückfall:** Lädt engine-sim nicht, fährt das Auto mit `simple_engine.py` lautlos weiter.

### Audio

- Motor über `pw-play --target=ferrari-effects` (eigener Thread, startet pw-play nach einem
  Abbruch neu). Samples über `pygame.mixer` mit `PULSE_SINK=ferrari-effects` und
  `SDL_AUDIODRIVER=pulseaudio`. Beides auf dem Pi geprüft.
- Aussetzer zählt der Audio-Thread (> 20 ms ohne Samples bei laufender Simulation).
- **PipeWire braucht Echtzeitpriorität.** Ohne sie verpasst es unter der Last von engine-sim
  gelegentlich einen Zyklus (256 Samples), das knallt laut. Der Benutzer muss in der Gruppe
  `pipewire` sein (Limits aus `25-pw-rlimits.conf`), `setup.sh` trägt ihn ein. Prüfen:
  `ps -eLo cls,rtprio,comm | grep data-loop` muss `FF` zeigen. Mit 512 Samples war es auch
  ohne Echtzeit sauber (Ausweichlösung, +5 ms).
- **In der Pause bekommt pw-play Stille**, sonst läuft es leer und knackt beim Fortsetzen.
- **CPU auf dem Pi 5** mit `balanced`: 63 % eines Kerns im Leerlauf, 70 % im Mittel und bis
  90 % kurzzeitig bei Volllast, 0 Aussetzer. `fast` liegt bei 49 / 57 / 76 %.

### Für die nächsten Meilensteine

- **M5 (Fernseher):** `CarState` hat kein `power_cut` mehr, dafür `starting` (Hinweis
  „Motor startet“) und `clutch`. pygame im selben Prozess: Kommen mit der Anzeige Aussetzer
  dazu, auf `fast` wechseln (`drive.engine.fluid_steps: 4`).
- **M8 (Truthahn):** Einfrieren = `drive.tick()` nicht aufrufen und `car.engine.pause()`.
  Danach `resume()`. Der Zustand bleibt exakt erhalten.
- **M10 (Nitro):** engine-sim kennt keinen Leistungsfaktor. Dafür im Fork
  `es_set_boost(force)` ergänzen (zusätzliche Antriebskraft wie die Bremse).

## CD-Spieler und LED-Matrix (Meilenstein 4)

Plan, Messungen und Testergebnisse: [meilenstein4.md](meilenstein4.md). Parameter: `cd`,
`matrix` und `pico.outputs` in `config.yaml`.

### Laufwerk

- **Eigener Leser statt mpv oder cdparanoia:** `fcntl.ioctl` und `SG_IO` aus Python, keine
  Pakete, kein root (Gruppe `cdrom`). Das Gerät muss mit `O_RDWR` geöffnet werden, sonst lehnt
  der Kernel den Aufweckbefehl ab.
- **Aufweckbefehl** `EA 00 00 00 00 00 01`: Das SuperDrive nimmt ohne ihn keine CD an, und nach
  jedem Anstecken braucht es ihn neu. Der Player sendet ihn bei jedem Verbinden.
- **Die CD kommt komplett in den RAM** (höchstens etwa 850 MB). Die Wiedergabe beginnt mit dem
  ersten gelesenen Block, gelesen wird ab der Abspielposition voraus. Vibrationen können nur
  das Einlesen stören, nicht die Wiedergabe. Danach hält `CDROMSTOP` den Motor an.
- **Geschwindigkeit lässt sich nicht begrenzen** (`SET CD SPEED` und `SET STREAMING` werden
  ignoriert). Das Laufwerk ist aber leise genug.
- **Auswerfen:** erst entsperren, dann auswerfen. Beides scheitert mit `EBUSY`, solange ein
  anderer Prozess das Gerät offen hat (kurz nach dem Einlegen, vermutlich udev). Der Player
  wiederholt bis zu 5 s. Ein Auswurf blockiert bis zu 5 s.
- **Vom Einlegen bis zum Ton etwa 8 s** (Einziehen und Anlaufen). Die LED wird schon beim
  Einziehen rot.
- **CD-Text** per `READ TOC` Format 5: mit CD-Text 0,4 s, ohne 6,4 s. Deshalb erst, wenn 20 s
  Audio vorausgelesen sind. Gekaufte CDs haben meist keinen, eigene Playlists werden mit
  CD-Text gebrannt (Anleitung in meilenstein4.md).
- **Unlesbare Stellen** werden Stille, ganz unlesbare Tracks übersprungen, eine ganz unlesbare
  CD ausgeworfen. Daten-CDs und DVDs werden sofort ausgeworfen.
- **Nach dem Auswerfen** wird eine CD erst angenommen, wenn das Laufwerk einmal „leer“ gemeldet
  hat. Sonst könnte ein veralteter Status die ausgeworfene CD gleich wieder laden.
- `/dev/ferrari-cd` per udev-Regel, ohne Regel nimmt der Player `/dev/sr0`.

### Bedienung und Anzeige

- Nächster Track auf dem letzten Track wirft aus (Ende der CD). Vorheriger Track springt nach
  mehr als 3 s im Track an dessen Anfang, sonst einen Track zurück.
- Status-LED: grün ohne CD, rot mit CD, nach dem Auswerfen 5 s rot blinkend. Zwei
  Pico-Ausgänge `cd_green` (GP0) und `cd_red` (GP3), auf den Pins von Play und Stopp, die
  gestrichen sind. Die App setzt sie nur bei Änderungen.
- LED-Matrix: Interpret und Titel aus dem CD-Text, ohne CD-Text „Track n“, ohne Musik ein
  Lauflicht. Schrift ist CP437 aus luma (Umlaute, ß, viele Akzente), was fehlt, wird ohne
  Akzent geschrieben. Der MAX7219 hat keine Graustufen, darum verblasst der Schweif des
  Lauflichts räumlich (niedriger, zuletzt lückenhaft).
- Matrix über `luma.led_matrix` in einem eigenen Thread, gesendet nur bei Änderungen. Ohne
  SPI oder luma fällt sie weg (eine Warnung). `dtparam=spi=on` setzt `setup.sh`.

### App und Testanzeige

- `ferrari/app.py` enthält alles, was vorher in der Hauptschleife stand. `__main__.py` und
  `tools/dash.py` nutzen dieselbe App, `dash.py` hat keine eigene Kopie der Logik mehr.
- `tools/dash.py` hat Tasten als Ersatz für die Mittelkonsole: `n`/`p`/`e` für die CD,
  `+`/`-` und `.`/`,` für die Lautstärken, `i` für das Zündschloss, `E` springt 10 s vor das
  CD-Ende. Sie erzeugen dieselben Ereignisse wie der Pico.

### Für die nächsten Meilensteine

- ~~**M5 (Fernseher):** `App.tick` aus der pygame-Schleife aufrufen, `pending_events()` ohne
  Timeout. Die Tasten der Testanzeige lassen sich als pygame-Tastaturereignisse übernehmen.~~
  Erledigt.
- **M8 (Truthahn):** Der 8-Bit-Loop läuft nur bei `app.cd.state.playing == False`.

## Fernseher (Meilenstein 5)

Plan, Messungen und Testergebnisse: [meilenstein5.md](meilenstein5.md). Parameter: `tv` in
`config.yaml`, das Programm in `/var/lib/ferrari/tv/tv.yaml` (außerhalb des Repos, weil
`deploy.sh` mit `--delete` synchronisiert).

### Bild

- **pygame auf KMSDRM** im echten Modus 720×576@50 (`FULLSCREEN` ohne `SCALED`, sonst bleibt
  der Desktop-Modus 1280×720@60). Braucht `libegl1` und `libgles2`. `SDL_RENDER_VSYNC=1`
  setzt der Code: `flip()` wartet auf den Bildwechsel und gibt den 50-Hz-Takt vor.
- **Renderer opengles2** (`SDL_FRAMEBUFFER_ACCELERATION`, setzt der Code). Mit SDLs erster
  Wahl „opengl“ läuft alles fehlerfrei und mit 50 fps, aber das Bild bleibt schwarz.
- **Alles wird in mm auf dem Glas gezeichnet.** `tv.visible_px` und `tv.visible_mm` beschreiben
  die sichtbare Fläche (Overscan) und ergeben getrennte Maßstäbe für x und y (PAL-Pixel sind
  nicht quadratisch). Die Referenzgrafik (120×100 mm) wird mit einem einheitlichen Faktor
  eingepasst. Einmessen mit `python -m ferrari.tv.testcard`.
- **Zeichnen in Software**, 0,3 bis 1 ms pro Bild, bis 10 ms bei 265 km/h. SVGs rastert
  `rsvg-convert` passend zur Größe. Beim Start wird alles einmal gezeichnet (`Tv.prepare`),
  sonst gibt es beim ersten Erreichen einer Stufe Hänger bis 137 ms.
- **Ohne Fernseher läuft das Auto weiter.** Fehlt die Anzeige, gibt es keinen `Tv`. Ein kaputtes
  `tv.yaml` ergibt eine Warnung und den Bildschirmschoner.

### Videos

- **Dekodieren mit PyAV in Software** (in einem Thread, 30 bis 48 % eines Kerns bei SD). Der
  HEVC-Hardwaredecoder des Pi 5 ist nur über das ffmpeg von Raspberry Pi erreichbar, nicht über
  PyAV. HEVC bleibt trotzdem das Format, weil die Dateien klein sind (WLAN etwa 0,4 MB/s).
- **`tools/tv_video.py`** wandelt am PC um: Ausschnitt oder Balken, Bildrate, Graustufen (als
  yuv420p, weil HEVC 4:0:0 nur im Rext-Profil geht), ohne Ton, Anfang und Ende abschneiden,
  libx265. Es gibt den Eintrag für `tv.yaml` aus, schreibt ihn aber nicht.
- **Programm:** Tag = (Tage seit 1970-01-01) mod N + 1. Die Tage müssen 1..N lückenlos sein.
  Laufend ist der Punkt mit dem letzten Start ≤ jetzt, bis N Tage zurück. Prüfen mit
  `python -m ferrari.tv.check`.
- **Nach einer Fahrt** geht es über das Störbild an derselben Stelle im Video weiter. Videos,
  die sich nicht öffnen lassen, werden übersprungen. Geht keins, kommt der Bildschirmschoner.

### Für die nächsten Meilensteine

- **M6 (LEDs):** `ferrari/blink.py` mit `tv.blink_hz`, damit Streifen und Fernseher im selben
  Takt blinken.
- **Mini-Spiele:** Szenen in `Tv` ergänzen, `Screen` (mm-Koordinaten) und `Assets` nutzen.

## Offene Punkte aus Meilenstein 5

- **Einmessen am Fernseher** (`visible_px`, `visible_mm`, Linienstärken), bisher geschätzt.
- **Probefahrt** mit echten Pedalen: Tunnel, Warnungen, Abwürgen, Hinweis im Standby.
- **HDMI-Hotplug** nicht getestet (Fernseher-Relais aus und an während des Betriebs).
- **RTC-Batterie** einbauen, sonst stimmt das Programm ohne Netz nicht. Die App protokolliert
  die Uhrzeit beim Start.
- **Echtes Programm und Videos** statt des Testprogramms auf dem Pi.

## Offene Punkte aus Meilenstein 0

- ~~**DAC** fehlt noch (höhere Stiftleiste)~~ Verbaut. Offen bleibt: Hörtest, DAC-Pegel auf 100 %,
  prüfen, dass der DAC Standard-Ausgang ist und beide Sinks darauf weiterleiten. Geplant in
  [meilenstein3.md](meilenstein3.md), Schritt 11.
- **Ab- und Wiederanstecken im laufenden Betrieb:** Das Neuverbinden ist bisher nur über
  Neustarts getestet (Watchdog-Test), noch nicht durch echtes Abstecken.
- **Konsole** ist noch nicht verdrahtet: Raststufen der Drehgeber, Entprellzeit und Glättung der
  Potis mit echter Hardware prüfen.
- ~~**Relaisboard** ist noch nicht angeschlossen: Polarität prüfen~~ Erledigt in Meilenstein 2: active-low, Zuordnung und Failsafe geprüft, Pro Micro zusätzlich über RAW versorgt ([pins.md](pins.md)).

## Offene Punkte aus Meilenstein 1

- **Probefahrt am Lenkrad** mit `tools/dash.py` steht aus. Prüfen: Beschleunigung
  (`accel_scale`), Ausrollen (`rolling_resistance`, `engine_brake`), Quietschen beim Lenken
  (`skid.steer_rate`, bisher nur geschätzt), Vorwarnzeit vor dem Abwürgen (`warn_rpm`).
- **Echtes Zündschloss** einbauen, danach `wheel.ignition_button` aus `config.yaml` entfernen.

## Offene Punkte aus Meilenstein 2

- **Das Lenkrad trennt sich beim Abschalten des Ventilators unter Netzspannung**, 2 von 11
  Wechseln. Abhilfe: RC-Glied 0,1 µF X2 + 100 Ω parallel zu jedem Ventilator, Ferrit am
  USB-Kabel des Lenkrads. Danach den Test aus meilenstein2.md wiederholen.
- **Gehäuse für das Relaisboard** (Berührschutz 230 V).

## Offene Punkte aus Meilenstein 3

- **Echtzeitpriorität für PipeWire** auf dem Pi einrichten und die Knaller-Messung
  wiederholen (meilenstein3.md, Befunde der ersten Probefahrt).
- **Latenz Pedal → Ton** ist merklich, aber akzeptabel. Später verkürzen.
- **Hörtest und Probefahrt** am Lenkrad: Latenz, Schaltgefühl, Pegel, Knacken bei
  Pause/Fortsetzen, `balanced` gegen `fast`.
- **Echtes Sample** für die Partytröte.
- **`setup.sh`** mit den neuen Schritten noch nicht auf einem frischen System getestet.
