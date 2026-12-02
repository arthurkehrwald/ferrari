# Meilenstein 4: CD-Spieler

Plan für die Umsetzung. Grundlage: [plan.md](../plan.md) (Abschnitt CD-Spieler),
[decisions.md](decisions.md), [pins.md](pins.md).

## Umfang

Dazu gehört:
- Apple SuperDrive betriebsbereit machen (Aufweckbefehl), auch nach dem Abstecken
- CD einlesen und abspielen auf den Sink `ferrari-music`, Start automatisch beim Einlegen
- Nächster/Vorheriger Track, Auswerfen, Auswerfen am Ende der CD
- Unbrauchbare Scheiben (Daten-CD, DVD, unlesbar) sofort wieder auswerfen
- Status-LED grün/rot mit Blinken nach dem Auswerfen (über Pico-Ausgänge, vorerst nur
  im Log und in der Testanzeige zu sehen)
- **LED-Matrix (64×8) zeigt Künstler und Songtitel** des laufenden Tracks, Anschluss und
  Treiber (Planänderung, siehe unten)
- **Ersatz für die Mittelkonsole:** Tasten in `tools/dash.py` (per SSH) erzeugen dieselben
  Ereignisse wie der Pico, für die CD-Taster und beide Lautstärkeregler
- Hauptschleife in ein `App`-Objekt auslagern, das Dienst und `tools/dash.py` gemeinsam nutzen
- Aufräumen nach der Planänderung: Play/Pause und Stopp entfallen, dafür zwei LED-Ausgänge

Nicht dazu gehören: Anzeige auf dem Fernseher (M5), der 8-Bit-Loop des Truthahn-Spiels,
der nur ohne Musik läuft (M8, braucht aber `player.playing` aus diesem Meilenstein), die
Verdrahtung der echten Taster und LEDs (sobald der Pico an der Konsole hängt).

## Ausgangslage (geprüft am 2.12.2026)

Am Pi hängt nur das SuperDrive (USB, `05ac:1500`), Lenkrad, Pico und Pro Micro sind
abgesteckt. Raspberry Pi OS auf Debian 13 (trixie), Kernel 6.18.

| Prüfung | Ergebnis |
|---|---|
| Erkennung | `/dev/sr0` und `/dev/sg0`, Gruppe `cdrom`, der Benutzer ist Mitglied |
| Aufweckbefehl `EA 00 00 00 00 00 01` per `SG_IO` | geht ohne root, über `sr0` und `sg0`, aber **nur mit `O_RDWR`**. Nur lesend geöffnet lehnt der Kernel den Befehl mit `EPERM` ab (Filter für unbekannte SCSI-Befehle). `READ TOC` geht auch nur lesend. |
| Einlegen | CD wird eingezogen, danach `CDS_DISC_OK`, `CDS_AUDIO`, TOC mit 15 Tracks lesbar |
| Lesen per `CDROMREADAUDIO` aus Python | **5,7-fach** am Innenrand (120 s Audio in 21 s), 0 Fehler |
| Wiedergabe | `pw-play --target=ferrari-music` mit s16/44,1 kHz/Stereo landet am richtigen Sink. Gehört hat es niemand (Kopfhörer lag nicht auf), der Hörtest fehlt noch. |
| Auswerfen per `CDROMEJECT` bei offenem Gerät | wird **ignoriert**, solange der Kernel die Schublade sperrt (`/proc/sys/dev/cdrom/lock` = 1) |
| `CDROM_LOCKDOOR 0`, dann `CDROMEJECT` | wirft aus, Zustand danach `CDS_TRAY_OPEN` |
| Wieder einlegen nach dem Auswerfen | wird ohne erneuten Aufweckbefehl eingezogen |
| Ohne CD | Zustand `CDS_TRAY_OPEN` (ein Schlitzlaufwerk ohne Schublade meldet so „leer“) |
| Stromversorgung | Beim Booten flackerte die Power-LED, als das Laufwerk anlief. `vcgencmd get_throttled` = `0x0` nach dem Neustart und nach allen Tests, `EXT5V` 5,13 V, `usb_max_current_enable=1` |
| CD-Text per `SG_IO` (`READ TOC`, Format 5) | geht ohne root. Die Test-CD hat **keinen CD-Text**. Die Abfrage dauerte 6,4 s (Laufwerk war gerade aufgewacht). |
| SPI | aus (`#dtparam=spi=on` in `config.txt`), kein `/dev/spidev*` |
| Pakete | Kein cdparanoia, libcdio, mpv, sg3-utils. Es wird auch keins gebraucht (siehe unten). `sudo` braucht ein Passwort. |

**Weitere CDs (2.12.2026, Prüfskript):** vier handelsübliche Audio-CDs, darunter eine mit nur
einem Track (38 min).

| CD | Tracks | Länge | bereit nach | erster Audioblock nach | CD-Text | Stichproben (Anfang jedes Tracks, Ende der CD) |
|---|---|---|---|---|---|---|
| 1 | 15 | 52 min | (steckte schon) | 2,6 s (Motor stand) | keiner | 50 s, 0 Fehler |
| 2 | 18 | 64 min | 7,5 s | 8,1 s | keiner | 59 s, 0 Fehler |
| 3 | 20 | 49 min | 7,8 s | 8,3 s | keiner | 65 s, 0 Fehler |
| 4 | 1 | 38 min | 7,3 s | 7,7 s | keiner | 8 s, 0 Fehler |

- **Vom Einlegen bis zum Ton etwa 8 s.** Das ist das Einziehen und Anlaufen, das Einlesen
  kostet fast nichts. Damit man trotzdem sofort sieht, dass etwas passiert, wird die LED schon
  beim ersten Statuswechsel (`CDS_DRIVE_NOT_READY`) rot.
- **Die CD-Text-Abfrage dauert 6,4 s, wenn es keinen CD-Text gibt** (Laufwerk sucht und gibt
  auf), mit CD-Text 0,4 s. Sie kommt trotzdem erst nach dem Start der Wiedergabe.
- **Keine der vier CDs hat CD-Text.** Gekaufte CDs zeigen also fast immer „Track n“. Am
  Laufwerk liegt es nicht: Im SuperDrive steckt ein HL-DT-ST GX40N (Firmware RQ00), und das
  meldet per `GET CONFIGURATION` (Merkmal 0x001E „CD Read“) ausdrücklich, dass es CD-Text
  lesen kann. Die Antworten auf `READ TOC` Format 5 waren gültig, nur leer. Ein Fehler im Parser
  scheidet aus, weil gar keine Daten kamen.
- **Bestätigt mit einer gebrannten Playlist** (9 Tracks, gebrannt am PC): 27 Packs, Zeichensatz
  ISO-8859-1, Album „Cabrio fahren“ / Interpret „Playlist“ (Track 0), alle Titel und
  Interpreten richtig, auch „Angèle“. Mehrere Interpreten stehen kommagetrennt in einem Feld
  („Dua Lipa, Angèle“). Hinter dem letzten Eintrag folgen leere Felder (Auffüllung der Packs),
  der Parser schneidet sie nach der Trackzahl ab.
- Das Laufwerk meldet auch **C2-Fehlerzeiger**. Damit ließen sich Lesefehler in einem Sektor
  erkennen, die das Laufwerk sonst still „repariert“ ausliefert. Für den Anfang nicht nötig.
- **Auswerfen kann mit `EBUSY` scheitern**, wenn kurz nach dem Einlegen ein anderer Prozess das
  Gerät offen hat (CD 4; udisks läuft nicht, vermutlich die Prüfung durch udev). Unlock und
  Eject verlangen, dass nur ein Prozess das Gerät geöffnet hat. Deshalb: bei `EBUSY` bis zu
  5 s lang alle 0,2 s erneut versuchen. Der Auswurf selbst blockiert bis zu 5 s (gemessen
  4,8 s) und läuft deshalb im Thread des Players.

**Der Aufweckbefehl ist nötig** (bestätigt am 2.12.2026): Nach dem Ab- und Wiederanstecken
nahm das Laufwerk keine CD mehr an, bis der Befehl erneut gesendet wurde. Der Player sendet
ihn deshalb nach jedem Öffnen des Geräts, also auch nach jedem Neuverbinden.

## Entscheidung: Eigener Leser statt externem Player

Die CD wird **in Python per ioctl gelesen und komplett in den RAM eingelesen**, gespielt wird
aus dem RAM über `pw-play`.

- **Keine neuen Pakete:** `fcntl.ioctl` und `ctypes` reichen für Status, TOC, Lesen, Auswerfen
  und den Aufweckbefehl. Das funktioniert so schon auf dem Pi.
- **Beantwortet die offene Frage zu Vibrationen vorab:** Das Laufwerk liest mit mindestens
  5,7-facher Geschwindigkeit, die Wiedergabe holt den Leser also nicht ein. Eine CD mit 74 min
  ist nach etwa 8 bis 10 min komplett im RAM. Danach steht das Laufwerk still, Erschütterungen
  können nicht mehr stören, und es ist leiser und spart Strom.
- **Sofortiges Springen** zu bereits gelesenen Tracks, lückenlose Übergänge von selbst (der
  Puffer ist durchgehend vom ersten Sektor bis zum Lead-out).
- **Volle Kontrolle** über das, was der Plan verlangt (Auswerfen am Ende, unbrauchbare Scheiben
  auswerfen, LED-Zustände). Mit mpv o.ä. müsste man das über eine IPC-Schnittstelle nachbauen,
  und mpv liest selbst vom Laufwerk.
- **RAM:** höchstens 80 min × 176 400 B/s ≈ 850 MB. Frei sind 3,8 GB. Mit engine-sim, pygame und
  Videos (M5) bleibt genug. Der Puffer wird beim Auswerfen freigegeben.
- **Keine spürbare Startverzögerung:** Die Wiedergabe wartet nicht auf das komplette
  Einlesen. Sie beginnt, sobald der erste Block gelesen ist (1 s Audio in etwa 0,2 s), der
  Leser läuft parallel voraus. Die Zeit bis zum ersten Ton bestimmen das Anlaufen und die TOC,
  und die hätte jeder andere Player genauso. Damit nichts anderes den Start verzögert, kommt
  die CD-Text-Abfrage (6,4 s gemessen) erst nach den ersten Sekunden Audio. Bis dahin zeigt
  die Matrix „Track 1“.
- **Motor nach dem Einlesen anhalten** (`CDROMSTOP`, getestet). Das schont das Laufwerk und
  spart Strom. Die Lautstärke des Laufwerks ist kein Problem (Hörtest, Schritt 0).
- **Nachteil:** Keine Fehlerkorrektur wie bei cdparanoia. Für zerkratzte Festival-CDs gibt es
  stattdessen Wiederholversuche und Stille bei endgültigen Lesefehlern (siehe unten). Reicht
  das nicht, kann man später `cd-paranoia` als Leseprozess einsetzen, der Rest bleibt gleich.

## Aufbau

```
ferrari/devices/cdrom.py   Laufwerk: öffnen, aufwecken, Status, TOC, CD-Text, Sektoren lesen,
                           auswerfen
                           (nur ioctl, ohne Logik, über eine Klasse austauschbar für Tests)
ferrari/cdplayer.py        CdPlayer: Zustandsautomat, Lese-Thread, Ausgabe-Thread (pw-play),
                           Befehle next/prev/eject, Zustand für Anzeige und LEDs
ferrari/scanner.py         Leerlauf-Animation der Matrix (Lauflicht, rein rechnerisch)
ferrari/devices/matrix.py  LED-Matrix: Thread, sendet Frames über luma.led_matrix
ferrari/marquee.py         Text → 64×8-Frames, Lauftext (rein rechnerisch, testbar)
ferrari/app.py             App: alles, was bisher in der Hauptschleife von __main__ steht
ferrari/__main__.py        nur noch Argumente, Signale, Takt, Watchdog
ferrari/config.py          CdConfig, Pico-Ausgänge für die LEDs
tools/dash.py              nutzt App, Tasten als Ersatz für die Konsole, CD-Zeile
tests/test_cdplayer.py     gegen ein Fake-Laufwerk und eine Fake-Ausgabe
tests/test_cdrom.py        TOC-Umrechnung und CD-Text (ohne Hardware)
tests/test_matrix.py       Schrift, Lauftext, Lauflicht, Umrechnung für die Matrix
setup/udev/99-ferrari.rules  /dev/ferrari-cd
```

### `devices/cdrom.py`

- `CdDrive(path)`: `open()` (`O_RDWR | O_NONBLOCK`, nötig für den Aufweckbefehl), `wake()` (SG_IO mit `EA 00 00 00 00 00 01`,
  Fehler nur protokollieren), `status()` (`CDROM_DRIVE_STATUS`), `disc_type()`
  (`CDROM_DISC_STATUS`), `toc()`, `read(lba, frames, buf)` (`CDROMREADAUDIO`), `eject()`
  (`CDROM_LOCKDOOR 0`, dann `CDROMEJECT`, bei `EBUSY` wiederholen), `stop()` (`CDROMSTOP`),
  `close()`.
- **TOC:** Liste von Tracks mit Start-LBA, Länge und Audio/Daten (Bit 0x4 in `ctrl`). Nur
  Audiotracks zählen. Folgt auf einen Audiotrack ein Datentrack (Enhanced CD), endet der
  Audiotrack 11 400 Sektoren vor dessen Start (Session-Lücke).
- Ein Sektor sind 2352 Byte = 1/75 s, s16 little-endian, Stereo, 44,1 kHz.
- Die Aufrufe blockieren (Anlaufen bis zu einigen Sekunden, Lesen, Auswerfen). Deshalb nur aus
  den Threads des Players, nie aus der Hauptschleife. `fcntl.ioctl` gibt das GIL dabei frei.

### `CdPlayer`

Ein Gerätethread wie Lenkrad und Pico: verbindet sich selbst neu, wenn `/dev/ferrari-cd`
fehlt oder verschwindet, und sendet nach jedem Öffnen den Aufweckbefehl.

**Zustände:**

| Zustand | Bedeutung | LED |
|---|---|---|
| `absent` | kein Laufwerk | aus |
| `empty` | keine CD | grün |
| `loading` | CD wird eingezogen oder läuft an, TOC wird gelesen (etwa 8 s) | rot |
| `playing` | Wiedergabe läuft | rot |
| `ejected` | gerade ausgeworfen, CD soll entnommen werden | rot blinkend für `eject_blink_s`, dann grün |

```
empty ──CD erkannt──> loading ──TOC mit Audiotracks──> playing
  ^                      │ keine Audiotracks / Fehler / Zeitlimit     │ Ende der CD, Auswerfen,
  │                      v                                            │ Laufwerk weg
  └──── nach eject_blink_s ──── ejected <─────────────────────────────┘
```

- **Erkennen:** Der Thread fragt `CDROM_DRIVE_STATUS` alle `poll_s` ab. `CDS_DRIVE_NOT_READY`
  heißt „CD wird eingezogen“ (Zustand `loading`, LED rot), `CDS_DISC_OK` heißt „bereit“, dann
  TOC lesen und spielen. Steckt beim Start schon eine CD drin (Neustart des Dienstes,
  Stromausfall), wird sie wie eine neu eingelegte behandelt und von vorne gespielt.
- **Lese-Thread:** Liest ab dem gerade gespielten Track bis zum Ende, danach den Anfang. Springt
  man auf einen noch nicht gelesenen Track, liest er dort weiter. Gelesen wird in Blöcken
  von `read_frames` Sektoren in einen `bytearray` pro CD. Ein Bitfeld merkt sich, welche
  Blöcke fertig sind.
- **Lesefehler:** bis zu `read_retries` Wiederholungen, dann einzeln Sektor für Sektor. Was
  dann noch fehlt, wird Stille, und es geht weiter. Fehler werden gezählt (Anzeige, Log).
  Ist ein Track insgesamt unlesbar, wird er übersprungen (bestätigt: einzelne
  unlesbare Stellen werden Stille). Ist die ganze CD unlesbar, wird
  ausgeworfen.
- **Ausgabe-Thread:** `pw-play --raw --format=s16 --rate=44100 --channels=2
  --target=ferrari-music --latency=<audio_latency> -`, gespeist in Blöcken von 20 ms. Neustart
  nach 1 s, wenn pw-play endet (wie beim Motor). Holt der Abspielpunkt den Leser ein (nur bei
  vielen Lesefehlern), wartet die Ausgabe und schreibt Stille, damit pw-play nicht knackt.
- **Kleiner Puffer zwischen Python und pw-play** (Pipe-Größe auf wenige Blöcke begrenzt),
  damit ein Trackwechsel nach etwa 0,1 bis 0,2 s hörbar ist, ohne pw-play neu zu starten. An
  Schnittstellen (Sprung, Auswerfen) 10 ms aus- und einblenden gegen Knacken.
- **Befehle** (`next()`, `prev()`, `eject()`) sind threadsicher und kehren sofort zurück, wie
  `relay.set_fan()`. Der Thread führt sie aus.
- **Zustand** als unveränderlicher Schnappschuss `player.state` (Zustand, Track, Anzahl Tracks,
  Position im Track, Länge, Anteil gelesen, Lesefehler), wie `wheel.state`.
- **Ereignisse** in die gemeinsame Queue: `CdInserted(tracks)`, `CdTrack(number)`,
  `CdEjected(reason)` mit `button`, `end`, `unplayable`, `lost`. Die Hauptschleife protokolliert
  sie. Später reagieren Fernseher (M5) und Truthahn-Spiel (M8) darauf.

**Bedienung:**

| Eingabe | Verhalten |
|---|---|
| Nächster Track | nächster Track. Auf dem letzten Track: Ende der CD, also auswerfen. |
| Vorheriger Track | mehr als `prev_restart_s` im Track: zurück an den Anfang des Tracks, sonst vorheriger Track. Auf Track 1: Anfang. (bestätigt) |
| Mehrfach schnell drücken | zählt jeden Druck. Der Track wechselt sofort, die Wiedergabe folgt. |
| Auswerfen | auswerfen, Zustand `ejected` |
| Taster ohne CD | nichts |
| Ende des letzten Tracks | auswerfen |

Musik läuft in allen Modi und unabhängig von Fahrt, Standby und später den Spielen.

### LEDs

- Zwei neue Pico-Ausgänge `cd_green` und `cd_red`. Die Hauptschleife setzt sie aus
  `player.state` und der Uhr über `pico.set_output()`. Das sendet nur bei Änderungen und
  stellt den Zustand nach einem Neuverbinden selbst wieder her.
- Mit einer RGB-LED (gemeinsame Kathode) bleibt es dasselbe: Rot und Grün an die zwei Pins,
  Blau bleibt offen.
- Die Logik ist eine reine Funktion `cd_leds(state, now) -> (grün, rot)`, damit sie testbar ist.
- Ob die CD wirklich entnommen wurde, kann man nicht sehen. Nach `eject_blink_s` gilt das
  Laufwerk als leer und wird grün. Schiebt jemand die ausgeworfene CD wieder hinein, wird sie
  eingezogen und spielt von vorne. Das passt zur Regel „nie eine CD im Laufwerk, die nicht
  gespielt wird“.

### LED-Matrix: Künstler und Titel

Planänderung: Die beiden MAX7219-Module (64×8, rot) zeigen Künstler und Titel des laufenden
Tracks. Das klärt, was die Matrix anzeigt. Sie kommt damit in diesen Meilenstein.

#### Woher Künstler und Titel kommen

Eine Audio-CD enthält nur die TOC (Tracklängen). Namen stehen höchstens im **CD-Text**.
Den haben viele handelsübliche CDs nicht, auch die Test-CD nicht. **Es wird nichts
nachgeschlagen** (kein Internet, keine Offline-Datenbank). Gekaufte CDs sind die Ausnahme, die
eigenen gebrannten Playlists bekommen CD-Text (siehe „CDs brennen“).

- CD-Text per `READ TOC` Format 5 über `SG_IO`, geht ohne root. Das SuperDrive versteht den
  Befehl (die Test-CD lieferte eine gültige, leere Antwort). Ausgewertet werden Titel (`0x80`)
  und Interpret (`0x81`) pro Track, Zeichensatz aus dem Größenblock (`0x8F`), meist
  ISO-8859-1. Fehlt der Interpret eines Tracks, gilt der des Albums (Track 0).
- Ohne CD-Text: „Track 3“.

#### CDs brennen

Damit Künstler und Titel auf der Matrix erscheinen:

- **CD-Text muss beim Brennen eingeschaltet sein** und im Modus **Disc-at-Once (DAO)**
  gebrannt werden. Track-at-Once schreibt keinen CD-Text. Die meisten Programme stellen bei
  aktivem CD-Text selbst auf DAO um.
- **Brenner** muss CD-Text schreiben können. Die meisten neueren Brenner können das, sonst
  meldet das Brennprogramm, dass die Option fehlt.
- **Programme:** Linux: K3b (übernimmt die Tags der Audiodateien, Option „CD-Text schreiben“)
  oder `cdrdao` mit TOC-Datei. Windows: ImgBurn (Cue-Datei mit `TITLE`/`PERFORMER`, CD-Text
  einschalten) oder CDBurnerXP. macOS: Musik-App, Option „CD-Text einschließen“.
- **Tags der Dateien** (Interpret, Titel) sauber pflegen. Die Programme lesen sie von dort.
- **Zeichen:** Nur ISO-8859-1. Umlaute und ß gehen, Emoji, Kyrillisch und ähnliches nicht.
  Kurz halten, die Matrix zeigt ohnehin Lauftext.
- **Rohlinge:** CD-R statt CD-RW. CD-RW reflektiert schwächer und wird von manchen Laufwerken schlechter gelesen.
- **Prüfen:** Die erste gebrannte CD einlegen. `python -m ferrari.devices.cdrom` zeigt den
  gelesenen CD-Text.

#### Anzeige

- Text „Künstler – Titel“. Passt er in 64 Pixel (etwa 10 bis 12 Zeichen mit einer
  6–8 Pixel breiten Schrift), steht er still, sonst läuft er von rechts nach links durch, mit
  kurzer Pause am Anfang. Geschwindigkeit in der Konfiguration.
- Bei einem Trackwechsel sofort der neue Text. Bis der CD-Text gelesen ist, „Track n“.
- **Ohne Musik: Lauflicht wie bei KITT aus der Serie „Knight Rider“.** Ein heller Balken
  läuft hin und her, und ein Schweif zieht hinter ihm her und verblasst. Bei einer CD ohne
  CD-Text steht „Track 3“.
  - **Problem:** Der MAX7219 kennt nur eine Helligkeit für den ganzen Chip, keine Graustufen
    pro Pixel. Der Schweif kann also nicht verblassen wie beim Original.
  - **Lösung 1 (Vorschlag):** Der Schweif wird nach hinten niedriger und lückenhafter: der Kopf
    volle 8 Zeilen hoch, dahinter 6, 4, 2 Zeilen, mittig, zum Ende hin mit Lücken im Muster.
    Das sieht auf 8 Pixeln Höhe wie Verblassen aus und braucht keine besondere Bildrate.
  - **Lösung 2:** Zeitliches Dithering (Pixel des Schweifs nur in jedem 2. oder 4. Bild an) mit
    etwa 200 Bildern pro Sekunde. Pro Bild sind das 8 × 8 × 16 Bit über SPI, das ginge. Aus
    einem Python-Thread mit unruhigem Takt flackert es aber wahrscheinlich. Höchstens als
    Versuch.
  - Breite, Geschwindigkeit und Schweiflänge stehen in der Konfiguration. Optional am Ende kurz
    anhalten wie beim Original.
- Schrift mit Umlauten und ß. Zeichen, die sie nicht kennt, werden ersetzt (ASCII-Umschrift).
- Gerendert wird in der Hauptschleife in einen 64×8-Puffer, gesendet nur bei Änderungen.
  Die Übertragung läuft in einem eigenen Thread, damit SPI die Schleife nie blockiert.
- Beim Beenden wird die Matrix gelöscht, weil der MAX7219 sein Bild hält.

#### Anschluss: verketten

**Empfehlung: Die Module hintereinanderschalten** (DOUT des ersten an DIN des zweiten, CLK und
CS parallel). So sind die Module gebaut: Jedes 4-in-1-Modul ist schon eine Kette aus vier
MAX7219, und zwei Module sind dann einfach eine Kette aus acht.

| | Verkettet | Getrennt |
|---|---|---|
| Leitungen vom Pi | MOSI, SCLK, CE0 | MOSI, SCLK, CE0, CE1 |
| Kanäle am 74AHCT125 | 3 von 4, einer bleibt frei | alle 4 |
| Software | eine Kette mit 8 Geräten, ein 64×8-Bild | zwei Geräte, Bild aufteilen |
| Lauftext über beide Module | ergibt sich von selbst | muss man selbst aufteilen |
| Fällt ein Modul aus | das dahinter zeigt Unsinn | das andere läuft weiter |

Getrennt bringt nur beim Ausfall eines Moduls etwas, und das ist auf dem Festival ohnehin ein
Werkstattfall.

- **Verdrahtung:** Pi MOSI (GPIO 10), SCLK (GPIO 11), CE0 (GPIO 8) über den 74AHCT125 an DIN,
  CLK und CS des ersten Moduls. Vom Ausgang des ersten Moduls (DOUT, CLK, CS) an den Eingang
  des zweiten. DOUT hat schon 5-V-Pegel, zwischen den Modulen braucht es keinen Pegelwandler.
  Die Pins des DAC (I2S an GPIO 18–21, I2C an GPIO 2/3) kollidieren nicht mit SPI0.
- **Strom:** Beide Module direkt vom 5-V-Netzteil versorgen, nicht über die Steckleiste
  durchschleifen. Im schlimmsten Fall (alle Pixel an, volle Helligkeit) ziehen acht MAX7219
  etwa 2,5 A, bei Laufschrift mit geringer Helligkeit weit weniger. GND gemeinsam mit dem Pi.
  Ein Elko (z.B. 100 µF) pro Modul an 5 V.
- **Reihenfolge und Drehung:** Welches Modul links hängt und wie die 8×8-Blöcke ausgerichtet
  sind, steht in der Konfiguration (`reverse_order`, `rotate`). Das wird beim ersten Test
  einmal eingestellt.

#### Treiber

`luma.led_matrix` (pip, nutzt das installierte `python3-spidev`, dazu Pillow). Es kann
verkettete MAX7219, die Ausrichtung der Blöcke, Helligkeit und Schriften. Ein eigener
Treiber mit `spidev` wäre nur wenige Register groß, aber Schrift und Lauftext müsste man dann
selbst bauen. `setup.sh` bekommt `dtparam=spi=on`. Fehlt `/dev/spidev0.0` oder hängt keine
Matrix dran, läuft alles andere normal weiter (der MAX7219 meldet nichts zurück, ein fehlendes
Modul bemerkt die Software also nicht).

### `App` statt doppelter Hauptschleife

`tools/dash.py` hat heute eine eigene Kopie der Hauptschleife, ohne Lautstärkeregler. Die
Ersatztasten für die Konsole brauchen aber genau die Logik des Dienstes. Deshalb:

- `ferrari/app.py`: `App(cfg)` baut Store, Mixer, Engine, Sounds, Drive, Fans, Geräte und
  CdPlayer. Dazu kommen `handle(event)` (Lautstärke, CD-Taster, `drive.handle`), `tick(dt)`
  (Drive, Sounds, Fans, LEDs, Store) und `close()` (sauberes Beenden wie bisher).
- `__main__.py` behält nur Argumente, Logging, Signale, Takt und Watchdog.
- `tools/dash.py` ruft dieselbe `App` auf und legt Tastendrücke als Ereignisse in `app.events`.
- Das bereitet auch M5 vor: Dort wird die Schleife zur pygame-Schleife, und `App` bleibt gleich.

### Ersatz für die Konsole: Tasten in `tools/dash.py`

```
ssh -t ferrari@ferrari.local 'cd ferrari && .venv/bin/python -m tools.dash'
```

Der Dienst muss dafür gestoppt sein, wie bisher. Tasten erzeugen exakt die Ereignisse des
Pico, damit sich beim Anschließen der echten Konsole nichts ändert:

| Taste | Ereignis | Ersatz für |
|---|---|---|
| `n` oder → | `ButtonPressed("next")` | Nächster Track |
| `p` oder ← | `ButtonPressed("prev")` | Vorheriger Track |
| `e` | `ButtonPressed("eject")` | Auswerfen |
| `+` / `-` | `EncoderTurned("music_volume", ±encoder_steps_per_detent)` | Musik-Lautstärke, eine Raststufe |
| `.` / `,` | `EncoderTurned("effects_volume", ±…)` | Effekt-Lautstärke, eine Raststufe |
| `i` | `SwitchChanged("ignition", …)` | Zündschloss (zusätzlich zu `dpad_up`) |
| `q` | Beenden | |

Nur zum Testen:

| Taste | Wirkung |
|---|---|
| `E` | springt 10 s vor das Ende der CD (prüft das Auswerfen am Ende ohne 70 min Warten) |

Die Belegung steht als Tabelle in `dash.py`, nicht in `config.yaml`, weil sie nur ein
Werkzeug ist. Neue Zeile in der Anzeige:

```
CD  Track 3/15  1:23 / 3:59   gelesen 45 %   Fehler 0   LED ● rot
Lautstärke  Musik 50 %   Effekte 50 %
```

## Konfiguration

```yaml
cd:
  device: /dev/ferrari-cd
  poll_s: 0.5               # so oft wird nach einer neuen CD gefragt
  load_timeout_s: 20        # Anlaufen + TOC, danach gilt die Scheibe als unbrauchbar
  read_frames: 75           # Sektoren pro Lesevorgang (75 = 1 s Audio)
  read_retries: 3
  audio_latency: 0.1        # s, Puffer von pw-play
  prev_restart_s: 3.0       # "Vorheriger Track" springt erst an den Anfang des Tracks
  eject_blink_s: 5.0        # so lange blinkt Rot nach dem Auswerfen
  blink_hz: 2.0

pico:
  buttons:
    # play (GP0) und stop (GP3) entfallen
    next: GP1
    prev: GP2
    eject: GP4
    ...
  outputs:
    cd_green: GP0           # Vorschlag: die frei gewordenen Pins
    cd_red: GP3
    nitro_led: GP28
```

`cd.device` wird nicht beim Start auf Existenz geprüft (das Laufwerk darf fehlen). Die Prüfung
verlangt, dass die Ausgänge `cd_green` und `cd_red` in `pico.outputs` stehen, wenn es einen
Abschnitt `cd` gibt.

udev, damit der Name nicht von der Reihenfolge der Laufwerke abhängt:

```
SUBSYSTEM=="block", KERNEL=="sr*", ATTRS{idVendor}=="05ac", ATTRS{idProduct}=="1500", SYMLINK+="ferrari-cd"
```

```yaml
matrix:
  spi: {port: 0, device: 0}
  cascaded: 8               # zwei 4-in-1-Module, verkettet
  rotate: 0
  block_orientation: -90    # typisch für 4-in-1-Module, beim ersten Test prüfen
  reverse_order: false
  brightness: 0.2           # 0..1
  scroll_px_s: 20
  scroll_pause_s: 1.5

  scanner:                  # Lauflicht ohne Musik
    width_px: 6
    tail_px: 18
    speed_px_s: 60
    end_pause_s: 0.1

```

Dazu bei `cd`:

```yaml
  stop_after_read: true     # Motor anhalten, sobald die CD im RAM ist
```

Gruppe `cdrom` setzt `setup.sh` schon, `spi` auch. Für den CD-Spieler braucht es keine neuen
Pakete. Für die Matrix kommt `luma.led_matrix` dazu.

## Schritte

0. ✓ **Hörtest Lesegeschwindigkeit** (2.12.2026). Je 20 s mit `CDROM_SELECT_SPEED` 1, 2, 4,
   8 und voll gelesen: gemessen 3,8 / 5,4 / 6,4 / 7,2 / 6,9-fach, klingt überall gleich laut.
   Der Anstieg kommt von der Position auf der CD (außen schneller), nicht von der Einstellung.
   `SET STREAMING` (Mt. Fuji) mit 2- und 4-fach: Status ok, aber 4,2-fach gemessen, also auch
   ignoriert. **Das SuperDrive lässt sich nicht bremsen**, ist aber leise genug, das stört
   nicht. Laut war es nur kurz beim ersten Test am Vortag. `CDROMSTOP` hält den Motor an
   (kurzes Geräusch von etwa 1 s). Keine Lesefehler, keine Unterspannung. Folge: voll lesen,
   dann anhalten.
1. ✓ **`devices/cdrom.py`** mit den ioctls aus den Vorversuchen, `test_cdrom.py` (Packen und
   Entpacken der Strukturen, TOC-Umrechnung inklusive Enhanced CD). Kleines Prüfskript
   `python -m ferrari.devices.cdrom` zeigt Status und TOC. Auf dem Pi gegen die echte CD.
2. ✓ **udev-Regel** und Hinweis in `setup.sh`. Auf dem Pi von Hand installieren (sudo).
3. ✓ **`CdPlayer`** mit Zustandsautomat, Lese- und Ausgabe-Thread. `test_cdplayer.py` gegen ein
   Fake-Laufwerk (TOC, Statusfolge, eingestreute Lesefehler, Verschwinden) und eine Fake-Ausgabe,
   die die Bytes sammelt:
   - Einlegen spielt Track 1 ab Sektor 0. Ende des letzten Tracks wirft aus.
   - next/prev inklusive `prev_restart_s`, Track 1, letzter Track.
   - Sprung auf einen ungelesenen Track lenkt den Leser um.
   - Daten-CD, leere TOC, Zeitlimit wirft aus.
   - Lesefehler werden Stille, die Wiedergabe läuft weiter.
   - Laufwerk weg während der Wiedergabe → `absent`, danach wieder `empty`.
   - `cd_leds()` über die Zeit.
4. ✓ **`CdConfig`**, Pico-Ausgänge, Entfernen von `play`/`stop`, Tests in `test_config.py`.
   Anpassen von [pins.md](pins.md), [parts.md](parts.md) (6 statt 8 Taster, 2 LEDs oder eine RGB-LED) und
   der Summenzeile in `plan.md` (jetzt 14 Eingänge, davon 2 analog, und 3 Ausgänge).
5. ✓ **`App` auslagern**, `__main__.py` und `dash.py` darauf umstellen. Die bestehenden Tests
   müssen weiter laufen. Kurzer Probelauf des Dienstes auf dem Pi (Start, Beenden, Watchdog).
6. ✓ **Tasten und CD-Zeile in `dash.py`.** Die Zeile zeigt auch den Text der Matrix.
7. ✓ **CD-Text:** lesen und parsen (`cdtext.py`), Anzeige in `python -m ferrari.devices.cdrom`.
   Tests mit aufgezeichneten Antworten (eine eigene gebrannte CD mitschneiden).
8. (✓) **Matrix:** `marquee.py` und `scanner.py` mit Tests (Text passt / läuft, Umlaute,
   Trackwechsel, Lauflicht an den Enden), `devices/matrix.py`, `dtparam=spi=on`, Verdrahtung,
   Ausrichtung einstellen. Lauflicht auf der echten Matrix ansehen und Schweif abstimmen.
9. (✓) **Hörtest und Abnahme auf dem Pi** (siehe unten).

### Stand der Umsetzung (2.12.2026)

- Code: `devices/cdrom.py` (CD-Text steckt mit drin, kein eigenes `cdtext.py`), `cdplayer.py`,
  `marquee.py`, `scanner.py`, `devices/matrix.py`, `app.py`, `dash.py` mit Tasten.
  157 Tests am PC und auf dem Pi.
- `luma.led_matrix` steht in `requirements.txt` und ist auf dem Pi installiert.
- **Auf dem Pi noch von Hand (sudo):** udev-Regel installieren (`setup.sh` oder
  `sudo install -m 644 setup/udev/99-ferrari.rules /etc/udev/rules.d/ && sudo udevadm control
  --reload && sudo udevadm trigger`) und `dtparam=spi=on` in `/boot/firmware/config.txt`, dann
  Neustart. Bis dahin nimmt der Player `/dev/sr0`, und die Matrix meldet „nicht verfügbar“.
- Matrix ist noch nicht verdrahtet: Ausrichtung, Helligkeit und Lauflicht an der echten
  Hardware prüfen.
- **Erster Durchlauf mit dem echten Player** (gebrannte Playlist, Skript bedient den Player):
  Start 7,7 s nach dem Einlegen, nächster/vorheriger Track wie geplant (inklusive Sprung an den
  Trackanfang nach mehr als 3 s), CD-Text nach 13 s (1,1 s), Sprung ans Ende auf einen noch
  nicht gelesenen Bereich lenkt den Leser um, am Ende wird ausgeworfen. 0 Lesefehler,
  0 Neustarts von pw-play, keine Unterspannung. Einlesen etwa 4,5-fach.
- **Befund:** Der Auswurf blockiert bis zu 5 s (Laufwerk bremst die CD ab). Der Zustand
  wechselt deshalb jetzt vor dem Auswurf auf „ausgeworfen“: Musik aus, LED blinkt sofort.

10. ✓ **decisions.md** ergänzen (Abschnitt „CD-Spieler (Meilenstein 4)“), offene Frage zu
   Vibrationen in `plan.md` als erledigt markieren oder mit Messwerten aktualisieren.

## Abnahme auf dem Pi

| # | Test | Erwartet |
|---|---|---|
| 1 | Hörtest: CD einlegen | Musik klingt sauber, kein Knacken, nicht zu schnell oder zu langsam (44,1 → 48 kHz), richtige Kanäle. Zeit vom Einlegen bis zum Ton messen. |
| 2 | `n`, `p` (innerhalb und nach 3 s), `n` auf dem letzten Track | wie in der Tabelle oben, Wechsel in unter 0,3 s |
| 3 | `e` | CD kommt heraus, LED blinkt 5 s rot, dann grün |
| 4 | `E` (10 s vor Schluss) | wirft nach dem letzten Track aus |
| 5 | Ausgeworfene CD wieder hineinschieben | wird eingezogen und spielt von vorne |
| 6 | Daten-CD oder DVD einlegen | wird nach dem Erkennen ausgeworfen, keine Wiedergabe |
| 7 | Dienst mit eingelegter CD neu starten | spielt von vorne |
| 8 | Laufwerk während der Wiedergabe abstecken und wieder anstecken | kein Absturz, danach `empty`. Eine CD im Laufwerk wird wieder gespielt. |
| 9 | Lautstärke mit `+`/`-` und `.`/`,`, danach Neustart | Pegel ändert sich hörbar, Werte bleiben erhalten |
| 10 | Tisch anstoßen, während gelesen wird, und danach | Lesefehler zählen. Wiedergabe aus dem RAM bleibt sauber. Zeit für das komplette Einlesen notieren. |
| 11 | Musik und Fahren mit engine-sim gleichzeitig (Lenkrad anstecken) | 0 Aussetzer beim Motor, CPU-Last notieren |
| 12a | Gebrannte CD mit CD-Text, CD ohne CD-Text, keine CD | Künstler – Titel, „Track n“ bzw. Lauflicht, Wechsel beim Trackwechsel, Umlaute lesbar. Zeit bis zum ersten Ton ändert sich durch CD-Text nicht. |
| 12b | Matrix nach dem Beenden des Dienstes | dunkel |
| 12 | Strom: alle USB-Geräte angesteckt, CD einlegen, mehrmals anlaufen lassen | `vcgencmd get_throttled` bleibt `0x0` |

Zu 12: Das SuperDrive ist für MacBook-Ports gedacht, die beim Anlaufen mehr als 500 mA liefern.
Der Pi 5 liefert mit dem 27-W-Netzteil zusammen 1,6 A an allen USB-Ports. Lenkrad, Pico und Pro
Micro brauchen wenig. Zeigt `get_throttled` doch Unterspannung (Bit 0 oder 16) oder trennt
sich ein Gerät beim Anlaufen, braucht das Laufwerk einen aktiven Hub oder ein Y-Kabel mit
eigener Versorgung. Das Flackern beim Booten wurde bisher nicht als Unterspannung gemessen.

## Für die nächsten Meilensteine

- **M5 (Fernseher):** Mit pygame wird `App.tick` aus der pygame-Schleife aufgerufen. Die
  Tasten aus `dash.py` können dann auch als pygame-Tastaturereignisse kommen, wenn eine
  Tastatur am Pi hängt.
- **M8 (Truthahn):** Der 8-Bit-Loop läuft nur bei `player.state.playing == False`.
- **Pico an der Konsole:** Die Tasten in `dash.py` bleiben als Werkzeug. Beim ersten Test der
  echten Taster prüfen, dass sie dieselben Ereignisse erzeugen (`tools/monitor.py`).

## Entscheidungen

- „Vorheriger Track“ springt nach mehr als `prev_restart_s` im Track erst an dessen Anfang.
- Unlesbare Stellen werden Stille. Übersprungen wird nur ein komplett unlesbarer Track.
- Die LED-Matrix zeigt Künstler und Titel. Die Module werden verkettet angeschlossen
  (Empfehlung, siehe oben).
- Kein Internet, keine Datenbank: Namen nur aus CD-Text, sonst „Track n“. Eigene Playlists
  werden mit CD-Text gebrannt.
- Ohne Musik zeigt die Matrix ein Lauflicht wie KITT aus „Knight Rider“.
- Voll einlesen, dann Motor anhalten. Die Lautstärke des Laufwerks stört nicht.

## Offene Punkte

- Schweif des Lauflichts: Höhe und Lücken (Lösung 1) reichen, oder Dithering versuchen?
