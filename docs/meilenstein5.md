# Meilenstein 5: Röhrenfernseher

Plan für die Umsetzung. Grundlage: [plan.md](../plan.md) (Abschnitte Fahrtmodus › Röhrenfernseher
und Standbymodus › Fernseher), [decisions.md](decisions.md), Referenzgrafik
[images/fahrtanzeige-referenz.svg](../images/fahrtanzeige-referenz.svg).

## Umfang

Dazu gehört:
- Hauptschleife wird zur pygame-Schleife, Ausgabe per KMS/DRM auf den Fernseher
  (HDMI → HF-Modulator → 6-Zoll-Röhre, monochrom, PAL 720×576 bei 50 Hz)
- **Fahranzeige:** Geschwindigkeit, Drehzahlbalken, Gänge, Ventilatoren, Tunnel-Rechtecke,
  Warnungen „HOCHSCHALTEN!“ / „RUNTERSCHALTEN!“, Hochgeschwindigkeits-Anzeige (Totenkopf,
  ab 250 km/h „MEMENTO MORI“)
- **Abwürgen:** Zähler groß auf dem Fernseher, bei 10·x Konfetti
- **Standby:** Fernsehprogramm aus `tv.yaml`, Videos (ohne Ton), Störbild, „Es folgt“ / „Das war“,
  Sendepause mit DVD-Bildschirmschoner, Hinweis „Motor mit dem Schlüssel starten“
- Fernseher-Relais beim Start einschalten
- **Videos für den Fernseher aufbereiten:** `tools/tv_video.py` (am PC)
- Werkzeuge: Testbild zum Einmessen, Vorschau am PC (PNG und Fenster), Prüfung von `tv.yaml`

Nicht dazu gehören: Ladebildschirm und Spiele (M7, M8), Blinken der LED-Streifen (M6, nutzt aber
den gemeinsamen Blinktakt aus diesem Meilenstein), Nitro-Anzeige (M10).

Entschieden in den Rückfragen (6.12.2026):
- Videos laufen **ohne Ton**.
- Die **RTC bekommt eine Pufferbatterie**, die Uhr stimmt also auch ohne Internet.
- Nach dem Fahren läuft das unterbrochene Video **an derselben Stelle weiter**, wenn der
  Programmpunkt noch derselbe ist.
- Videokatalog und Programm stehen in einer **eigenen Datei `tv.yaml`** neben den Videos.
- Der Fernseher läuft mit **PAL 720×576 bei 50 Hz**, gezeichnet wird mit **50 fps**.
- **Drehzahl nur als Balken, Geschwindigkeit so groß wie in der Referenz.** Die Referenz geht
  hier vor plan.md.
- **MEMENTO MORI:** Deckkraft unten 100 %, oben 60 %. Reihenfolge der Ebenen von hinten nach
  vorn: MEMENTO MORI, Geschwindigkeit (klein, oben), Totenkopf.
- Videos werden **am PC umgewandelt** (Auflösung, Bildrate, Ausschnitt, Graustufen, ohne Ton,
  Anfang und Ende abschneiden, HEVC).

## Ausgangslage (geprüft am 6.12.2026)

| Prüfung | Ergebnis |
|---|---|
| Anschluss | `HDMI-A-2` verbunden (`HDMI-A-1` leer) |
| EDID des Modulators | 1280×720p@60/50 (bevorzugt), CEA-Modi 720×576p@50 (VIC 17/18), 720×480p@59,94, 640×480 |
| pygame | 2.6.1 aus Debian (`python3-pygame`), SDL 2.32.4, Treiber `KMSDRM` |
| `set_mode((720, 576), FULLSCREEN)` | geht, seit `libegl1` und `libgles2` installiert sind (vorher `EGL not initialized`) |
| Zeichenzeit 720×576 | einfache Szene 0,7 ms, mit zwei bildschirmgroßen Alpha-Blits 2,7 ms pro Bild |
| VSync | ohne Hinweis keins (über 1000 fps). Mit `SDL_RENDER_VSYNC=1` **50,7 fps**: SDL setzt den 576p50-Modus und wartet auf den Bildwechsel. Mit `SCALED` bleibt SDL dagegen im 1280×720@60-Desktopmodus (60,7 fps) und skaliert, das wird nicht verwendet. |
| Hardware-Decoder | `/dev/video19` `rpi-hevc-dec`: nur HEVC, nur Main/Main10 mit 4:2:0, und nur über die V4L2-Request-API. Das kann nur das ffmpeg von Raspberry Pi (`apt install ffmpeg`, `-hwaccel drm`), **nicht PyAV**. `hevc_v4l2m2m` in PyAV schlägt fehl (`EINVAL`). |
| Software-Dekodierung mit PyAV 19.0.2 | siehe unten, 30 bis 45 % eines Kerns bei verrauschtem Testbild in 720×576 |
| Schriften | Share Tech Mono liegt in `fonts/`, **Noto Serif fehlt** (auch nicht im System) |
| Uhr | RTC `rpi-rtc` vorhanden, Zeitzone Europe/Berlin, NTP aktiv. Batterie noch nicht dran. |
| Fernseher-Relais | `relay.set_tv()` existiert, wird aber nirgends aufgerufen |
| CPU | 4 Kerne. engine-sim belegt beim Fahren ≈ 1¼ Kerne (M3), im Standby ist es pausiert. |

PyAV ist für die Messung schon in der venv auf dem Pi installiert, steht aber noch nicht in
`requirements.txt`.

### Messung Videodekodierung

Testclips: 8 s `testsrc2` mit starkem Rauschen pro Bild (ungünstigster Fall für den Decoder,
echte Videos sind billiger), 720×576, Graustufen. Dekodiert mit PyAV in Software inklusive
Umwandlung in ein Graustufen-Array, CPU-Zeit bezogen auf Abspielen in Echtzeit:

| Codec | 25 fps | 50 fps |
|---|---|---|
| HEVC Main, yuv420p | 35 % eines Kerns | 46 % |
| H.264, gray | 29 % | 48 % |

Mit Threads (Standard) dekodiert PyAV 200 bis 350 Bilder pro Sekunde, Springen und Aufholen
sind also kein Problem. Mit einem Thread 80 bis 125 Bilder pro Sekunde.

## Entscheidungen zum Aufbau

### Anzeige: pygame auf KMS/DRM, Software-Rendering, 50 fps mit VSync

- `SDL_RENDER_VSYNC=1` setzt das Programm selbst (`open_display`), die Unit bleibt unverändert.
  `libegl1`, `libgles2` und `librsvg2-bin` stehen in `setup.sh` (auf dem Pi installiert).
- `set_mode(tv.mode, FULLSCREEN)` ohne `SCALED`. Nur so bekommt die Röhre echte 576p50.
- Gezeichnet wird auf einer normalen pygame-Surface (Software). Bei 0,7 bis 2,7 ms pro Bild
  reicht das für 50 fps.
- **Warum 50 und nicht 25 fps:** Die 25 im ersten Entwurf waren Vorsicht wegen engine-sim, bevor
  gemessen war. Die Messung zeigt, dass Zeichnen billig ist. 50 fps passen genau zu den 50
  Halbbildern der Röhre, Tunnel und Lauftext laufen damit gleichmäßig. Mit 25 fps würde jedes
  Bild doppelt gezeigt und Bewegung ruckeln. Eine Einstellung für 25 fps gibt es nicht: Mit
  VSync gäbe es dafür keinen sauberen Takt, und die Messung (unten) zeigt, dass sie nicht
  nötig ist.
- **Ohne Fernseher läuft das Auto weiter:** Scheitert `set_mode()`, protokolliert die App eine
  Warnung und zeichnet nicht. Ton, Ventilatoren, CD und Matrix laufen normal weiter.
- `--window` (für die Entwicklung am PC) öffnet ein normales Fenster statt Vollbild.

### Takt

- Mit Fernseher gibt `flip()` den Takt vor: VSync blockiert bis zum nächsten Bildwechsel, also
  50 Hz. Das ersetzt `queue.get(timeout)`. Pro Durchlauf: Ereignisse holen, `app.tick(dt)`,
  zeichnen, `flip()`.
- Ohne Fernseher (oder wenn VSync nicht greift) schläft die Schleife bis 20 ms voll sind.
  Dauert ein Durchlauf mit `flip()` schon länger als 15 ms, wird nicht geschlafen.
- `dt` wird weiter gemessen und auf 0,1 s begrenzt. Fällt ein Bild aus, stimmt die Simulation
  trotzdem.
- **Budget:** 20 ms pro Durchlauf. Zeichnen 1 bis 3 ms, `app.tick` heute unter 1 ms. Die
  Zeichenzeit pro Bild und verpasste Bildwechsel kommen in die Statuszeile (`-v`) und in
  `dash.py`. Gemessen wird beim Fahren mit engine-sim (Abnahme 3).
- Blinken (Warnungen, Abwürgen und in M6 die LEDs) läuft über eine gemeinsame Funktion
  `blink(now, hz)`, damit Fernseher und LEDs gleichzeitig blinken.

### Auflösung, Pixelseitenverhältnis und Einmessen

720×576 auf einer 4:3-Röhre heißt: Die Pixel sind nicht quadratisch, sondern etwa 1,07-mal so
breit wie hoch. Dazu kommt Overscan. Beides wird einmal am Gerät eingemessen:

- **Testbild** `python -m ferrari.tv.testcard`: mm-Raster, Kreis (zeigt Verzerrung), Rahmen in
  5-mm-Schritten vom Rand, dünne und dicke waagerechte Linien, Graustufen. Mit den Pfeiltasten
  verschiebt man die vier Ränder des sichtbaren Bereichs, und das Testbild gibt die Werte für
  `config.yaml` aus.
- **Gezeichnet wird in Millimetern:** `tv.visible_px` (sichtbarer Bereich in Pixeln) und
  `tv.visible_mm` (seine Größe auf dem Glas, mit dem Lineal gemessen) ergeben den Maßstab in x
  und y getrennt. Text und Bilder werden in x passend gestreckt, ein Kreis bleibt auf dem Glas
  rund.
- **Zeilensprung:** Linien mindestens 2 mm dick, keine 1-px-Kanten waagerecht. Das prüft das
  Testbild (dünne Linien flimmern sichtbar).
- Alles wird in Graustufen gezeichnet, der Fernseher ist monochrom.

### Grafiken: SVG zur Laufzeit rastern

Die Grafiken in `images/` sind SVGs in mm (`fans-0..3.svg`, `rpm-rect-*.svg`) oder PNGs.
pygame (nicht pygame-ce) kann SVGs nur in Originalgröße laden, bei 96 dpi also 93 px breit für
den Ventilator. Deshalb:

- Beim Start werden SVGs mit `rsvg-convert` in genau der benötigten Pixelgröße gerastert
  (Größe in mm × Maßstab in x und y) und im RAM gehalten. Das passiert einmal pro Bild.
- PNGs werden geladen und mit `smoothscale` skaliert.
- Fehlt eine Datei oder `rsvg-convert`, gibt es eine Warnung und einen Platzhalter (Rahmen
  mit Dateiname). Der Start bricht nicht ab.
- Die Referenz-SVG ist nur die Vorlage. Positionen und Größen stehen in `ferrari/tv/layout.py`
  in mm, abgelesen aus der Referenz (Tabelle unten). Sie wird zur Laufzeit nicht geparst.

### Videos: am PC umwandeln, auf dem Pi in Software dekodieren

**Umwandeln mit `tools/tv_video.py`** (läuft am PC, braucht ffmpeg mit libx265):

```
tools/tv_video.py EINGABE... [-o ORDNER] [--cut-start 5] [--cut-end 12] [--fit crop|pad]
                  [--fps 25] [--repeat 3] [--crf 26] [--title "…" --author "…" --tags a,b --id x]
```

| Schritt | Umsetzung |
|---|---|
| Ausschnitt | `--fit crop` (Standard): mittig auf das Seitenverhältnis der sichtbaren Fläche (`tv.visible_mm`) zuschneiden, der Bildschirm ist voll. `--fit pad`: ganzes Bild mit schwarzen Balken. Das Pixelseitenverhältnis der Quelle wird berücksichtigt. |
| Auflösung | genau `tv.visible_px` (b × h), also nicht quadratische Pixel wie auf der Röhre. Der Pi muss nichts skalieren, das Bild wird nur in den sichtbaren Bereich kopiert. |
| Bildrate | `--fps`, Standard 25. Filme und Fernsehen haben ohnehin 24 bis 30, die Röhre zeigt jedes Bild zweimal. 50 nur für Quellen mit 50/60 Bildern (kostet etwa 1,4-mal so viel CPU). |
| Graustufen | `format=gray`, dann `yuv420p`: **HEVC Main mit leeren Farbkanälen.** Reines Grau (`-pix_fmt gray`) würde HEVC Rext 4:0:0, das der Hardware-Decoder nicht kann. Die leeren Farbkanäle kosten praktisch keine Bitrate (im Test war die Datei sogar kleiner). |
| Ton | entfernt (`-an`) |
| Anfang/Ende | `--cut-start` / `--cut-end` in Sekunden, Dauer per ffprobe |
| Wiederholen | `--repeat n`: das geschnittene Video n-mal hintereinander in einer Datei. Einmal kodiert, dann mit dem concat-Demuxer ohne neues Kodieren aneinandergehängt (`-c copy`). Zwischendateien werden gelöscht. |
| Codec | libx265, `-crf 26`, `-preset slow`, `-tag:v hvc1`, `+faststart` |
| Ausgabe | `<name>.mp4` (Name aus der Eingabe, ohne Umlaute und Leerzeichen) und dazu ein fertiger Eintrag für `tv.yaml` auf der Konsole (mit `--title` usw. ausgefüllt). In `tv.yaml` wird nicht automatisch geschrieben, damit Kommentare und Reihenfolge erhalten bleiben. `-n` zeigt nur den ffmpeg-Befehl. |

Die Standardwerte für Auflösung und Seitenverhältnis kommen aus `config.yaml`
(`tv.visible_px`, `tv.visible_mm`), damit Videos und Einmessung zusammenpassen. Ändert sich die
Einmessung stark, müssen die Videos neu umgewandelt werden. Leichte Abweichungen gleicht der
Pi mit Skalieren aus (kostet etwas CPU, Warnung im Log).

**Dekodieren auf dem Pi mit PyAV in Software.** Die Hardware wird vorerst nicht verwendet:
- In Software kostet ein SD-Video im ungünstigsten Fall ein Drittel bis die Hälfte eines Kerns
  (Messung oben). Im Standby ist engine-sim pausiert, drei Kerne sind frei.
- Der Hardware-Decoder ginge nur über das ffmpeg-Programm von Raspberry Pi als eigener Prozess
  (`ffmpeg -hwaccel drm … -f rawvideo pipe:`). Die Bilder kommen dann im Spezialformat SAND aus
  der Hardware und müssen trotzdem in der CPU umgewandelt werden. Dazu kämen ein weiteres Paket,
  ein Prozess mit Pipe statt eines Threads und schwierigeres Springen zur gespeicherten Position.
  Der Gewinn wäre ein Teil eines Kerns, der im Standby ohnehin frei ist.
- **HEVC lohnt sich trotzdem:** Die Dateien sind etwa halb so groß wie H.264 (wichtig beim
  Hochladen über WLAN, gemessen 0,4 MB/s), Software-Dekodierung kostet kaum mehr, und der Weg
  zur Hardware bleibt offen, falls die CPU doch knapp wird (siehe Offene Punkte).

**Abspielen:**
- `av` kommt in `requirements.txt` (Wheel mit eingebautem ffmpeg, kein apt-Paket nötig).
- Pro Video ein Decoder-Thread: Er öffnet die Datei, springt bei Bedarf auf die gespeicherte
  Position, dekodiert in Graustufen (`to_ndarray(format="gray")`) und legt bis zu 4 Bilder in
  eine Queue. Passt die Größe nicht zu `visible_px` (Video nicht mit `tv_video.py` umgewandelt),
  skaliert swscale im Decoder-Thread mit erhaltenem Seitenverhältnis.
- Die Hauptschleife nimmt das Bild, dessen Zeitstempel zur Abspielzeit passt. Ist sie zu spät,
  verwirft sie Bilder, ist sie zu früh, zeigt sie das vorige weiter. Die Uhr des Videos ist die
  Spielzeit, nicht die Wanduhr. Beim Pausieren (Fahrtmodus) bleibt sie stehen.
- Kaputte oder fehlende Datei: Warnung, Video wird übersprungen. Ist gar kein Video
  abspielbar, gibt es den Bildschirmschoner.
- Die Prüfung von `tv.yaml` warnt bei Videos, die nicht wie von `tv_video.py` aussehen (andere
  Größe, Ton vorhanden, mehr als 720p).

### Fernsehprogramm

#### Tage

- Der Tag eines Datums ist `(Tage seit 1.1.1970) mod N + 1`, wobei N der größte vorkommende
  Tag-Wert ist. Damit ist der 1.1.1970 Tag 1.
- **Auslegung von „Lücken“:** Die Spanne läuft immer von 1 bis N. Fehlt ein Wert dazwischen
  (auch die 1), meldet die Prüfung einen Fehler. Damit ist „Spanne zwischen kleinstem und
  größtem Wert“ eindeutig.
- Programmpunkte ohne Tag gelten an jedem Tag.
- Gibt es überhaupt keinen Tag-Wert, ist N = 1.

#### Aktueller Programmpunkt

Es gilt der Programmpunkt, dessen Startzeitpunkt am kürzesten zurückliegt. Gesucht wird über
gestern und heute (bei Lücken in einzelnen Tagen bis zu N Tage zurück), damit ein Punkt von
22:00 auch um 01:00 noch läuft. Ein neuer Programmpunkt beginnt sofort, wenn seine Startzeit
erreicht ist. Das laufende Video wird dann mit dem Störbild abgebrochen.

`ferrari/tv/schedule.py` ist rein rechnerisch: Funktionen bekommen Datum und Uhrzeit als
Argument. So lassen sich Mitternacht, Tageswechsel und Modulo in Tests durchrechnen.

#### Ablauf im Standby

```
Störbild ─► „Es folgt …“ ─► Video ─► „Das war …“ ─► Störbild ─► „Es folgt …“ ─► …
```

- Bei einer Tag-Liste: Alle passenden Videos werden gemischt und nacheinander gespielt. Danach
  wird neu gemischt, ohne dass das zuletzt gespielte gleich wieder als erstes kommt.
- Bei einer ID-Liste: in der Reihenfolge, als Schleife.
- **Pro Video abschaltbar** in `tv.yaml`: `es_folgt: false`, `das_war: false`,
  `rauschen: false` (Störbild vor diesem Video beim Wechsel von einem anderen). Das nächste
  Video wird deshalb schon vor dem Störbild gewählt. Ohne Karte startet das Video sofort, und
  bis es sein erstes Bild hat, bleibt das letzte Bild des vorigen stehen. Videos mit allen drei
  Schaltern aus laufen also nahtlos hintereinander. Beim Wechsel des Programmpunkts, nach einem
  Fehler und nach dem Fahren kommt das Störbild immer.
- **Sendepause:** Störbild, dann Bildschirmschoner (Bild prallt mit konstanter Geschwindigkeit
  diagonal an den Rändern des sichtbaren Bereichs ab), bis der nächste Programmpunkt beginnt.
- **Zurück aus dem Fahrtmodus:** Kurzes Störbild. Ist der Programmpunkt noch derselbe, läuft das
  Video an der unterbrochenen Stelle weiter (ohne „Es folgt“). Wurde während der Fahrt
  ein Titel angezeigt, kommt er erneut. Hat inzwischen ein anderer Programmpunkt begonnen,
  startet dieser.
- Zustand pro Programmpunkt (Mischreihenfolge, Video, Position) bleibt im RAM, bis ein anderer
  Programmpunkt beginnt. Nach einem Neustart geht es mit einem neuen Video los.
- **Titel:** „Das war“ bzw. „Es folgt“ und „von“ klein, Displayname und Ersteller deutlich
  größer, alles zentriert. Ohne Ersteller nur die ersten zwei Zeilen. Zu lange Namen werden
  umbrochen und notfalls kleiner gesetzt.
- **Störbild:** ein paar vorberechnete Rauschbilder in niedriger Auflösung (z.B. 180×144),
  hochskaliert ohne Glättung und zufällig gewechselt. Das ist billig und sieht nach Röhre aus.

#### Hinweis „Motor starten“

Werden im Standby die Pedale getreten **oder das Lenkrad gedreht**, erscheint für `hint.show_s`
Sekunden groß „ZÜNDSCHLÜSSEL DREHEN“ (Text konfigurierbar) über dem laufenden Bild. Das Video
läuft dahinter weiter. `Drive` meldet bisher nur Pedale (`PedalsInStandby`). Neu kommt Lenken
dazu: eine Änderung des Einschlags um mehr als `drive.hint_steer` gegenüber dem letzten
Ruhewert. Das Ereignis heißt dann `ControlsInStandby`.

### Fahranzeige

Layout aus der Referenz (Seite 120 × 100 mm, wird auf `tv.visible_mm` abgebildet):

| Element | Referenz (x, y, b, h in mm) | Umsetzung |
|---|---|---|
| Geschwindigkeit | 35, 19, 49 × 24 | immer dreistellig mit führenden Nullen („098“), Share Tech Mono, zentriert, **Größe wie in der Referenz** (Breite von „888“ = 49 mm von 120 mm) |
| Drehzahlbalken | 18, 50, 85 × 8 | **nur Balken, keine Zahl:** 14 Segmente aus `rpm-rect-fill.svg` / `rpm-rect-no-fill.svg`. Leuchtend: `ceil(rpm / max_rpm · 14)` |
| Gänge | 19, 69, 37 × 13 | „N123456“, aktueller Gang doppelt so groß (wie Referenz), andere grau (`gear_dim`), gemeinsame Grundlinie |
| Ventilatoren | 76, 62, 25 × 20 | `fans-<stufe>.svg`, Stufe = höchste aktuelle Stufe aller Ventilatoren (0 bei Schalter aus) |
| Tunnel | Rahmen bei 1, 4, 8, 12 mm vom Rand | siehe unten |
| Warnung | Text 5, 65, 110 × 10; Pfeil 35, 20, 50 × 34 | „RUNTERSCHALTEN!“ mit `downarrow.png`, „HOCHSCHALTEN!“ mit demselben Pfeil um 180° gedreht. Blinkt mit `blink_hz`. Die anderen Elemente sind dann aus, der Tunnel bleibt. |

plan.md wird angepasst: Drehzahl nur als Balken, Größe der Geschwindigkeit „wie in der Referenz“
statt „2/3 der Bildbreite“.

**Tunnel** (`ferrari/tv/tunnel.py`, rein rechnerisch, mit Tests):
- Jedes Rechteck hat einen Fortschritt t von 0 bis 1. Bei t = 0 liegt es `tunnel.start_mm`
  (30 mm) vom Rand entfernt, bei t = 1 am Rand. Erst wenn es samt Linie ganz aus dem Bild ist,
  wird es innen wieder eingesetzt.
- Der Abstand zum Rand folgt einer Perspektive (anfangs langsam, nach außen schneller). Die
  Rechtecke liegen in gleichen Abständen von t.
- t wächst proportional zur Geschwindigkeit (`tunnel.rate`). Im Stand stehen die Rechtecke.
- Linienstärke und Helligkeit steigen mit t (innen dunkelgrau, außen weiß, wie in der
  Referenz). Die inneren überlappen die Anzeige also nur blass.
- **Lenken** verschiebt die Rechtecke waagerecht, die inneren stärker als die äußeren
  (`tunnel.steer_mm` = 20, Faktor √(1 − t), damit auch die äußeren und schnellen deutlich
  mitgehen). Außerdem **neigen** sie sich um ihre Mitte (`tunnel.tilt_deg` = 8° für das
  innerste, gleicher Faktor), beim Rechtslenken gegen den Uhrzeigersinn wie eine Kamera, die
  sich in die Kurve legt. Geneigte Rechtecke werden als vier Trapeze gezeichnet. So entsteht der Eindruck einer Kurve. Der Lenkwert wird geglättet.

**Hochgeschwindigkeit** (Schwellen konfigurierbar):
- Zwischen 200 und 225 km/h blendet die normale Anzeige (mit Tunnel und Warnungen) ganz aus
  (`high_speed.normal_out_kmh`), danach zwischen 225 und 250 km/h die
  Hochgeschwindigkeits-Anzeige ein (`high_speed.fade_in_kmh`): `skull-mono.png` bildschirmfüllend ohne Verzerrung, oben
  mittig die Geschwindigkeit klein. Die Geschwindigkeit liegt **hinter dem Totenkopf** und vor
  MEMENTO MORI (Reihenfolge von hinten: Text, Geschwindigkeit, Totenkopf).
- Zwischen 250 und 280 km/h wird hinter dem Bild „MEMENTO MORI •“ eingeblendet: Noto Serif,
  so hoch wie der Bildschirm (wie in der Referenz), zwei Kopien nebeneinander, endlos von rechts
  nach links. Beim Erscheinen läuft der Text von rechts herein, mit dem ersten Buchstaben voran
  (die Laufposition wird zurückgesetzt, solange er unsichtbar ist).
- **Verlauf:** Deckkraft unten 100 %, oben 60 %, linear dazwischen. Darauf kommt die Einblendung zwischen 250 und 280 km/h. Der Text wird
  beim Start einmal mit Verlauf gerendert und dann nur noch verschoben.
- Ebenen werden nur gezeichnet, wenn ihre Deckkraft über 0 liegt. Beim Überblenden wird die
  normale Anzeige mit einer schwarzen Fläche abgedunkelt und die Hochgeschwindigkeits-Anzeige
  auf einer eigenen Surface mit `set_alpha` aufgelegt (gemessen
  2,7 ms für zwei solche Blits).

**Anlassen:** Ab `EngineStarted` zeigt der Fernseher die Fahranzeige. Schlägt der Start fehl,
geht es zurück zum Programm.

### Abwürgen

- Die Warnung „RUNTERSCHALTEN!“ ist die oben beschriebene. Sie blinkt im selben Takt wie
  später die LEDs.
- Nach `Stalled(count)` zeigt der Fernseher `stall.show_s` Sekunden lang groß „ABGEWÜRGT!“
  und darunter „zum 37. Mal“. Danach läuft das Programm weiter.
- Bei `count % 10 == 0` fällt dazu Konfetti: einige hundert kleine Rechtecke in Graustufen,
  mit zufälliger Drehung, Schwerkraft und leichtem Flattern. Die Partytröte kommt schon aus M3.
- Gestaltung (Schrift, Größe, Konfetti-Dichte) ist ein Vorschlag. Eigene Grafiken lassen sich
  über die Konfiguration einbinden (siehe Offene Punkte).

## Aufbau

```
ferrari/tv/
  __init__.py      Tv: handle(event), update(dt, app), draw(surface); wählt die Szene
  display.py       pygame-Display (KMSDRM oder --window), Maßstab mm → px, Rückfall ohne TV
  assets.py        Bilder (SVG über rsvg-convert, PNG), Schriften, Cache, Platzhalter
  layout.py        Positionen und Größen der Fahranzeige in mm (aus der Referenz)
  dashboard.py     Fahranzeige inklusive Warnungen und Hochgeschwindigkeit
  tunnel.py        Tunnel-Rechtecke (rein rechnerisch)
  stall.py         Abwürg-Anzeige und Konfetti
  catalog.py       tv.yaml laden und prüfen → Video, ProgramItem
  schedule.py      Tage, aktueller Programmpunkt (rein rechnerisch)
  channel.py       Ablauf im Standby: Mischen, Titel, Störbild, Fortsetzen, Sendepause
  video.py         PyAV-Decoder-Thread
  screens.py       Titelkarten, Störbild, Bildschirmschoner, Hinweis
  testcard.py      python -m ferrari.tv.testcard
  preview.py       python -m ferrari.tv.preview (PNG oder Fenster, ohne Geräte)
  check.py         python -m ferrari.tv.check [tv.yaml]: Prüfung + Programm der nächsten Tage
ferrari/drive.py   + ControlsInStandby (Lenken)
ferrari/app.py     + Tv, set_tv(True) beim Start
ferrari/__main__.py  pygame-Schleife mit VSync-Takt, --window
tools/tv_video.py  Videos für den Fernseher umwandeln (am PC)
tools/dash.py      zeigt Zeichenzeit und Szene des Fernsehers; der Fernseher läuft hier mit
fonts/NotoSerif-Regular.ttf (+ OFL-Lizenz)
tests/test_tv_schedule.py, test_tv_catalog.py, test_tv_channel.py, test_tv_tunnel.py,
tests/test_tv_render.py, test_tv_video.py (inklusive tv_video.py)
```

- **`Tv` kennt keine Geräte.** Es bekommt Ereignisse aus `Drive` und liest `drive.mode`,
  `car_state`, `wheel.state.steer`, `fans.stages` und die Uhrzeit. Damit lässt es sich in
  `preview.py` und in Tests ohne Hardware betreiben.
- **Szenen:** `standby` (Programm), `drive` (Fahranzeige), `stall` (Abwürgen, mit Zeitlimit).
  Der Hinweis „Motor starten“ ist eine Überlagerung.
- **`App.tick`** ruft `tv.update(dt)` auf. `__main__` ruft danach `tv.draw()` und `flip()`.
  `dash.py` macht dasselbe, der Fernseher zeigt also auch beim Testen per SSH das Bild.
- **Pause des Videos:** `channel.pause()` beim Wechsel in den Fahrtmodus beendet den
  Decoder-Thread und merkt sich die Position. `resume()` öffnet die Datei neu und springt
  dorthin. So kostet ein pausiertes Video während der Fahrt keine CPU.
- **Tastatur am Pi:** pygame-Tastenereignisse werden auf dieselbe Tabelle wie in `dash.py`
  abgebildet (n, p, e, +, -, i …). Nützlich, wenn eine USB-Tastatur dran hängt.
- **Vorschau am PC:** `python -m ferrari.tv.preview --speed 98 --gear 4 --rpm 3000 --fans 2
  -o a.png` rendert ein Bild offscreen (`SDL_VIDEODRIVER=dummy`). Ohne `-o` öffnet sich ein
  Fenster: ↑/↓ Geschwindigkeit, ←/→ Lenken, 0–6 Gang, w/u Warnungen, s Abwürgen, t Standby,
  `--now 23:59` für eine andere Uhrzeit. So lässt sich das Aussehen ohne Pi und ohne
  engine-sim abstimmen und mit der Referenz vergleichen. Die Vorschau zeigt die nicht
  quadratischen Pixel entzerrt, damit sie aussieht wie die Röhre.

## Dateien

### `config.yaml`

Abschnitt `tv` und `drive.hint_steer`, mit Kommentaren direkt in
[config.yaml](../config.yaml). Gegenüber dem ersten Entwurf: kein `tv.fps` (immer 50 Hz über
VSync), Tunnel-`rate` in Durchläufen pro Sekunde bei 100 km/h, `memento_mori.alpha` ist die
Deckkraft oben .. unten, `screensaver.image: null` zeigt den Text „SENDEPAUSE“.

`tv.program` darf fehlen oder kaputt sein: Dann gibt es eine Warnung und den Bildschirmschoner,
das Auto startet trotzdem. Alles unter `tv` außer `program` wird wie bisher streng geprüft.

### `tv.yaml` (neben den Videos)

```yaml
# Pfade relativ zu dieser Datei. Einträge erzeugt tools/tv_video.py.
videos:
  - id: kitt                    # optional, nötig für ID-Listen
    file: kitt-intro.mp4
    title: Knight Rider Intro   # Displayname
    author: NBC                 # optional
    tags: [80er, autos]
    source: https://…           # optional
  - file: mondlandung.mp4
    title: Mondlandung
    tags: [doku]

program:
  - start: "10:00"              # gilt an jedem Tag
    tags: [autos, 80er]
  - start: "14:00"
    day: 2                      # nur an Tag 2
    ids: [kitt]
  - start: "02:00"
    pause: true                 # Sendepause
```

Prüfung (`python -m ferrari.tv.check`, auch beim Start):

| Fehler | Beispiel |
|---|---|
| Lücke in den Tagen | `program: Tag 3 und 4 fehlen (vorhanden: 1, 2, 5)` |
| Programmpunkt mit keinem oder mehreren von `tags`/`ids`/`pause` | |
| unbekannte ID, Tag ohne Video | `program[1].ids: unbekannte ID 'kit'` |
| doppelte ID, doppelte Startzeit am selben Tag | |
| Datei fehlt (Warnung) | Video wird übersprungen |
| Video nicht im Format von `tv_video.py` (Warnung) | andere Größe, mit Ton, über 720p |

Ohne Fehler gibt `check` das Programm der nächsten N Tage mit Datum und Tag-Nummer aus.

**Speicherort:** `/var/lib/ferrari/tv/`, auf der beschreibbaren Partition (das Root-FS wird
schreibgeschützt). Nicht unter `~/ferrari`, denn `deploy.sh` synchronisiert mit `--delete`.
Hochladen per `rsync -av tv/ ferrari@ferrari.local:/var/lib/ferrari/tv/`, Prüfung per SSH.
Eine Beispieldatei liegt als `setup/tv.example.yaml` im Repo.

## Schritte

0. ✓ **Pakete auf dem Pi:** `libegl1 libgles2 librsvg2-bin` installiert, `set_mode` geht,
   VSync mit 50 Hz gemessen. `setup.sh` ergänzt (Pakete, `/var/lib/ferrari/tv` mit
   Beispiel-`tv.yaml`), `av` in `requirements.txt`.
1. (✓) **Display und Testbild:** `display.py`, `testcard.py`. **Offen: am Fernseher einmessen**
   (Overscan, sichtbare Fläche mit dem Lineal, dünne Linien). Bis dahin sind `visible_px` und
   `visible_mm` geschätzt. *Hier musst du auf den Fernseher schauen.*
2. ✓ **pygame-Schleife** in `__main__.py`, `App` mit `Tv`, Fernseher-Relais an, `--window`,
   `--no-tv`. Probelauf als Dienst.
3. ✓ **`tools/tv_video.py`** mit Tests, auch Ende zu Ende mit ffmpeg.
4. ✓ **Assets und Fahranzeige**, `preview.py`. Vorschau mit der Referenz verglichen, Ziffern der
   Geschwindigkeit innerhalb von 5 % der Referenzgröße (Test).
5. ✓ **Tunnel** mit Tests.
6. ✓ **Hochgeschwindigkeit und MEMENTO MORI**, Überblendung, Zeichenzeit gemessen (unten).
7. ✓ **Abwürgen und Konfetti**, `ControlsInStandby` in `Drive` mit Tests.
8. ✓ **Programm:** `catalog.py`, `schedule.py`, `check.py` mit Tests.
9. ✓ **Ablauf:** `channel.py`, `screens.py`, Tests mit Fake-Player.
10. ✓ **Video:** `video.py`, Tests mit einem im Test erzeugten Video (Grauwert = Bildnummer).
11. ✓ **`dash.py`:** zeigt Szene und Zeichenzeit, betreibt den Fernseher mit (`--no-tv` ohne).
    Tastatur am Pi über pygame (`App.key`).
12. **Abnahme** (unten, braucht dich am Auto), dann [decisions.md](decisions.md) und
    [plan.md](../plan.md) fertig machen.

### Stand der Umsetzung (6.12.2026)

- 245 Tests am PC, auf dem Pi 244 (der Ende-zu-Ende-Test von `tv_video.py` wird dort
  übersprungen, weil ffmpeg fehlt).
- **Am Fernseher als Dienst:** bereit nach 3 s (davon 0,3 s Vorbereitung des Fernsehers, der
  Rest ist engine-sim), **konstant 50,0 fps**, Standby mit Videos 0,3 bis 0,9 ms Zeichenzeit.
  Testprogramm mit drei Videos lief durch (Karten, Störbild, ein nicht umgewandeltes
  1280×720 mit Warnung skaliert).
- **Fahranzeige unter Last** (Motor per Zündungsereignis gestartet, engine-sim rechnet, Anzeige
  mit fester Geschwindigkeit, je 5 s):

  | Anzeige | fps | Zeichnen Median / max | längster Durchlauf | Motor-Aussetzer |
  |---|---|---|---|---|
  | 98 km/h | 50,2 | 1,0 / 2,3 ms | 22 ms | 0 |
  | 225 km/h (Überblendung) | 50,2 | 3,3 / 6,9 ms | 20 ms | 0 |
  | 265 km/h (+ MEMENTO MORI) | 50,2 | 7,9 / 9,8 ms | 20 ms | 0 |
  | 300 km/h | 50,2 | 2,4 / 3,0 ms | 20 ms | 0 |

- **Befund: schwarzes Bild.** Alle Messungen liefen fehlerfrei, aber auf dem Fernseher war
  nichts zu sehen. SDL hatte den Renderer „opengl“ (Desktop-GL) gewählt, und der zeigt unter
  KMSDRM auf dem Pi 5 nichts an. Mit `SDL_FRAMEBUFFER_ACCELERATION=opengles2` (setzt
  `open_display`) ist das Bild da, in 720×576@50 und weiterhin 50,0 fps bei 0,3 bis 0,7 ms.
  Die Messwerte oben stammen noch vom alten Renderer. Die Fahranzeige unter Last neu messen.
- **Befund:** Ohne Vorbereitung gab es beim ersten Erreichen jeder Stufe einen Hänger bis
  137 ms (SVGs rastern, MEMENTO MORI rendern). Jetzt wird beim Start alles einmal gezeichnet
  (`Tv.prepare()`).
- Auf dem Pi liegt unter `/var/lib/ferrari/tv/` ein **Testprogramm** mit drei kurzen
  Testvideos. Es wird durch das echte Programm ersetzt.
- Nicht gemacht: Einmessen am Fernseher, Fahren mit echten Pedalen, HDMI-Hotplug, `dash.py`
  interaktiv am Pi (nur Import geprüft).

## Abnahme auf dem Pi

| # | Test | Erwartet |
|---|---|---|
| 1 | Dienst starten | Fernseher-Relais an, Programm läuft, `READY` kommt innerhalb von 5 s |
| 2 | Testbild mit eingemessenen Werten | Rahmen bei 0 mm genau am sichtbaren Rand, Kreis rund |
| 3 | Fahren 0 → 300 km/h | Tunnel beschleunigt sichtbar, Überblendung ab 200, MEMENTO MORI ab 250. Durchgehend 50 fps (keine verpassten Bildwechsel), 0 Aussetzer beim Motor |
| 4 | Lenken beim Fahren | Tunnel verschiebt sich, ohne Zittern |
| 5 | In den Begrenzer drehen, im 6. Gang untertourig fahren | „HOCHSCHALTEN!“ bzw. „RUNTERSCHALTEN!“ blinkt, Rest aus, Tunnel bleibt |
| 6 | Abwürgen (auch Nr. 10 per `state.json`) | Zähler, Konfetti bei 10, danach Programm |
| 7 | Im Standby Gas geben, Lenkrad drehen | Hinweis erscheint, höchstens alle 3 s |
| 8 | Fahren und zurück | Video läuft an der Stelle weiter |
| 9 | Programmpunkt-Wechsel (Startzeit 2 min in die Zukunft) | Störbild, neuer Punkt. Über Mitternacht mit `preview --now 23:59` statt die Uhr des Pi zu verstellen |
| 10 | Sendepause | Bildschirmschoner prallt ab, bleibt im sichtbaren Bereich |
| 11 | `tv.yaml` mit Fehler, Video fehlt | Warnung im Log, Auto läuft, Schoner bzw. nächstes Video |
| 12 | HDMI-Kabel ziehen und wieder stecken | kein Absturz, Bild kommt wieder (sonst: offener Punkt, Neustart des Dienstes) |
| 13 | Mit `tv_video.py` umgewandeltes Video, dazu ein nicht umgewandeltes in 1080p | CPU-Last notieren. Das umgewandelte füllt den sichtbaren Bereich unverzerrt, das andere läuft mit Warnung |

## Für die nächsten Meilensteine

- **M6 (LEDs):** `ferrari/blink.py` (`blink(now, hz)`, Frequenz `tv.blink_hz`) für das Blinken
  bei Warnungen verwenden, damit Fernseher und Streifen gleichzeitig blinken.
- **M7/M8 (Spiele):** Neue Szenen in `Tv`. Der Ladebildschirm braucht dieselben Assets und
  Schriften. Der Standby pausiert das Video wie beim Fahren. Pong bekommt mit 50 fps eine
  flüssige Ballbewegung.
- **M10 (Nitro):** Platz für eine Nitro-Anzeige ist in der Referenz nicht vorgesehen.

## Offene Punkte

- **Hardware-Dekodierung:** Nur nötig, falls die CPU im Standby doch knapp wird (z.B. wenn in
  M7/M8 etwas Rechenintensives parallel läuft). Dann `apt install ffmpeg` (Raspberry-Pi-Build)
  und ein Decoder als Prozess mit `-hwaccel drm`. Die Videos aus `tv_video.py` passen schon
  (HEVC Main 4:2:0).
- **Fehlende Grafiken:** Bild für den Bildschirmschoner, eventuell Abwürg-Bildschirm und
  Hinweis. Bis dahin Text als Platzhalter.
- **Pufferbatterie der RTC:** anschließen, dann `/sys/devices/platform/soc/soc:rpi_rtc/rtc/rtc0`
  prüfen. Laden (`rtc_bbat_vchg` in `config.txt`) nur bei einem Akku, nicht bei einer
  Lithium-Knopfzelle. Bis dahin gilt die Uhr nach einem Stromausfall ohne Netz als
  unzuverlässig. Die App protokolliert die Uhrzeit beim Start.
- **HDMI-Hotplug** unter KMSDRM: ob SDL das Bild nach dem Wiederanstecken zurückholt, zeigt
  Abnahme 12.
