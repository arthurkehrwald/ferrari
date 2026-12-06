# Der Plan

Ein "Auto" für ein Festival. Es ist eine einfache Konstruktion aus Holz und Alurohren. Es hat eine Sitzbank und ein Lenkrad, aber keinen Motor und keine Räder. Man kann sich reinsetzen und Musik hören. Es gibt allerlei Gimmicks. Das Auto steht unter einem Zeltdach.

## Eingabegeräte

- __Lenkrad und Pedale__: Ein Rennsimulator Kit (Thrustmaster T80, PC-Modus, wird unter Linux nicht als Gamepad erkannt, sondern direkt per hidraw ausgelesen, siehe ferrari/devices/wheel.py) dient zur Steuerung des Autos. Pedale: Gas und Bremse, keine Kupplung. Am Lenkrad befinden sich zwei Schaltwippen (hoch-/runterschalten) und zahlreiche weitere Knöpfe (siehe Modusübergreifende Funktionen).
- __Zündschloss__: Ein Schlüsselschalter, der nach dem Drehen in seiner Stellung bleibt. Die Software wertet jeden Wechsel der Schalterstellung (egal in welche Richtung) als eine Betätigung, wie einen kurzen Tastendruck. Die Stellung beim Booten spielt keine Rolle.
- __Mittelkonsole__: Schalter, Taster und Inkrementalgeber, siehe Tabelle unten.
- __CD-Laufwerk__: USB-Laufwerk zum Abspielen handelsüblicher Audio-CDs. Das Laufwerk hat keine eigene Auswurftaste, ausgeworfen wird mit dem Taster an der Mittelkonsole.
- __An/Aus Knopf__: Schaltet den Pi und damit alle anderen Komponenten an und aus. Auf der Unterseite der Tischplatte. Der Pi schaltet über ein Netzrelais das 5-V-Netzteil und den Verstärker; ohne 5 V fallen auch alle Relais ab (Details in docs/power.md).
- __Notaus__: Unterbricht die Stromverbindung für das gesamte Auto. Rechts von der Mittelkonsole.

### Weitere Bedienelemente

| # | Element | Typ | Pins | Funktion |
|---|---|---|---|---|
| 1 | Nächster Track | Taster | 1 | Musik |
| 2 | Vorheriger Track | Taster | 1 | Musik |
| 3 | Auswerfen | Taster | 1 | CD auswerfen |
| 4 | Grüne LED | LED | 1 |Status CD-Laufwerk |
| 5 | Rote LED | LED | 1 | Status CD-Laufwerk |
| 6 | Musik-Lautstärke | Inkrementalgeber (A/B) | 2 | Lautstärke der Musik |
| 7 | Effekt-Lautstärke | Inkrementalgeber (A/B) | 2 | Lautstärke von allem außer Musik |
| 8 | Nitro | Taster | 1 | Fahrtmodus |
| 9 | Truthahn-Kicker | Taster | 1 | Startet das Spiel |
| 10 | Ventilatoren An-Aus | Schalter | 1 | Schaltet Ventilatoren aus |
| 11 | Zündschloss | Schlüsselschalter | 1 | Modus |
| 12 | Pong-Schieberegler | 2x Schiebepotentiometer | 2 (Analog) | Pong |
| 13 | Pong-Start/Stop | Taster | 1 | Pong |
| 14 | Nitro-LED (optional) | LED | 1 (Ausgang) | Zeigt an, dass Nitro bereit ist |
| | __Summe__ | | __17__ | 14 Eingänge (davon 2 analog), 3 Ausgänge |
| 15 | *später:* Strobo-Modus | Schalter, 3 Stellungen | 2 | Aus / An / Strobo |
| 16 | *später:* Diskokugel | Kippschalter | 1 | An / Aus |
| | __Summe mit späteren Elementen__ | | __20__ | |

Pinverteilung (Details in docs/pins.md, maßgeblich ist config.yaml): Die Mittelkonsole und die LED-Streifen hängen an einem Raspberry Pi Pico, der per USB-Seriell mit dem Pi verbunden ist. Der Pico hat 26 nutzbare GPIOs: 20 für die Mittelkonsole (inklusive Nitro-LED und der späteren Elemente), 5 für die Datenleitungen der LED-Streifen (je zwei Streifen parallel an einer Leitung). Die Relais hängen an einem Arduino Pro Micro, ebenfalls per USB. Die GPIOs des Pi 5 belegen nur der DAC-HAT und die LED-Matrix (SPI) und sind von der Konsolenverkabelung getrennt.

## Ausgabegeräte

- Bis zu vier __Ventilatoren__ erzeugen Fahrtwind. Sie blasen alle geradeaus. Jeder Ventilator kann aus sein oder auf einer von drei Stufen laufen. Gesteuert werden sie über ein Relaisboard mit 16 Relais, das an einem Arduino Pro Micro hängt (USB-Seriell zum Pi). Bis zu 12 Relais sind für die Ventilatoren, eins für den Fernseher, mindestens drei bleiben frei für Strobos, Nebelmaschine und Diskokugel. Sicherheitsregeln:
    - Pro Ventilator darf nie mehr als eine Leitung Strom gleichzeitig verbunden sein (Kurzschluss zwischen den Wicklungen). Das wird durch folgende Schaltung garantiert: Relais eins entscheidet zwischen an und Relais zwei. Relais zwei zwischen Stufe eins und Relais drei. Relais drei zwischen Stufe zwei und drei.
    - Beim Start schaltet der Arduino alle Relais aus. Bei Verbindungsverlust zum Pi (1 s kein Heartbeat) schaltet er alle Relais aus außer dem Fernseher. Der behält seinen Zustand, damit er bei einem Neustart der Software nicht ausgeht.
    - Eine Stufe bleibt für eine Mindestdauer eingeschaltet, damit die Relais nicht klappern.
- __Lautsprecher__: Standard 2.1 System
- Ein monochromer __Röhrenfernseher__ mit 6 Zoll Bilddiagonale, angeschlossen über einen HDMI-HF-Adapter. Wegen der geringen Größe und des Zeilensprungs: große Schrift, dicke Linien, keine dünnen waagerechten Linien.
- 10 __LED-Streifen__ mit je 60 einzeln steuerbaren LEDs (WS2812B, 5 V, 1 m) hängen über der Motorhaube im rechten Winkel zur Sitzbank. Je zwei sind Rücken an Rücken verklebt und zeigen dasselbe. Sie leuchten nur rot. Sie werden vom Pi Pico über dessen PIO-Hardware gesteuert, sodass das Auslesen der Mittelkonsole nicht gestört wird. Weil der Pico mit 3,3 V arbeitet, kommt ein Pegelwandler (z.B. 74HCT245, 8 Kanäle) zwischen Pico und Datenleitungen. Die maximale Helligkeit ist in der Konfiguration begrenzt.
- Eine __LED-Matrix__ mit 64×8 roten Pixeln (zwei verkettete MAX7219-Module 4-in-1) am SPI des Pi, über einen Pegelwandler (74AHCT125). Sie zeigt Künstler und Titel des laufenden Tracks aus dem CD-Text, sonst die Tracknummer. Ohne Musik läuft ein Lauflicht wie beim Auto KITT aus Knight Rider.
- *Später:* Eine __Nebelmaschine__, als Auspuff getarnt
- *Später:* Vier __Stroboskope__, zwei vorne in weiß, zwei hinten in rot
- *Später:* Eine __Diskokugel__, motorisiert und beleuchtet

## Audio

### Routing

DAC-HAT → Verstärker → 2x Mitteltöner, 1x Subwoofer

- Der Regler __Musik-Lautstärke__ steuert die Musik vom CD-Spieler, der Regler __Effekt-Lautstärke__ alles andere.
- Beide Lautstärken werden gespeichert und gelten auch nach einem Neustart.
- Mischen und Routen übernimmt PipeWire.

### CD-Spieler

- Das Laufwerk ist ein Apple SuperDrive. Es hat keinen eigenen Knopf zum Auswerfen und keine "Schublade". Man steckt die CD in einen Schlitz.
- Beim Einlegen einer CD startet die Wiedergabe automatisch.
- Am Ende der CD wird sie ausgeworfen.
- Die Bedienung ist so konzipiert, dass nie eine CD im Laufwerk ist, wenn sie nicht auch gespielt wird. Es soll vermieden werden, dass betrunkene oder dumme Nutzer mit Gewalt eine weitere CD in das Laufwerk stopfen.
- Bedienelemente:
    - __Nächster/Vorheriger Track__: Track wechseln
    - __Auswerfen__: CD wird ausgeworfen
    - __Status-LED__: Grün wenn keine CD im Laufwerk. Rot wenn CD im Laufwerk. Blinkt kurz rot, wenn CD entnommen werden soll. Ich denke nicht, dass man ohne zusätzliche Sensoren feststellen kann, ob die CD entnommen wurde. Entweder eine grüne und eine rote oder eine RGB-LED. Je nachdem was ich in der Werkstatt finde.


## Steuerung

Die zentrale Kontrolleinheit des Autos ist ein Raspberry Pi 5 mit 4 GB RAM. Der Pi hat einen Audio DAC Hat für besseren Sound. An den Pi sind alle Eingabe- und Ausgabegeräte direkt oder indirekt angeschlossen. Eine Software auf dem Pi liest die Eingabegeräte, simuliert ein rudimentäres virtuelles Auto (Geschwindigkeit, Drehzahl) und steuert dementsprechend die Ausgabegeräte. Die Software hat mehrere Modi.

### Software-Stack

- __Python__ als Programmiersprache
- __pygame__ für die Bildschirmausgabe
- __PipeWire__ zum Mischen und Routen des Audios
- __Motorsound__ aus der Motorsimulation [engine-sim](https://github.com/arthurkehrwald/engine-sim) (Fork mit headless-Build für den Pi 5), die auch die Fahrphysik übernimmt (docs/meilenstein3.md)
- __Mikrocontroller__: Pi Pico (Mittelkonsole und LEDs, MicroPython) und Arduino Pro Micro (Relais, C++) sind per USB-Seriell angebunden, mit einem einfachen Zeilenprotokoll und Heartbeat (docs/protocol.md). Beide Firmwares lassen sich vom Pi aus aufspielen (tools/flash_pico.sh, tools/flash_relay.sh). Der Arduino Uno bleibt als Ersatzteil übrig.

### Konfiguration

Alle Einstellungen stehen in einer YAML-Datei. Dazu gehören:
- Timings und Timeouts
- Fahrphysik: Beschleunigung, Bremsen, Luftwiderstand, Übersetzungen, Drehzahlgrenzen, Nitro-Dauer und -Leistung
- Geschwindigkeitsschwellen für die Ventilatorstufen
- LED-Helligkeit und Impulsgeschwindigkeit
- Spieldauer, Tritte pro Truthahn und Schwellwerte der Pedale
- Soundlisten der Lenkradknöpfe
- Pin-Belegung
- Dateipfade zu allen Bildern, Videos, Soundeffekten, Schriftarten

### Persistente Daten

Folgendes wird gespeichert:
- der Abwürg-Zähler
- der Truthahn-Highscore (nur die Zahl)
- die beiden Lautstärken

Zurücksetzen lassen sich die Zähler nur über SSH oder mit Maus und Tastatur, nicht am Auto selbst.

### Robustheit

- Schreibgeschütztes Root-Dateisystem (Overlay-FS), damit Stromausfälle die SD-Karte nicht beschädigen. Persistente Daten liegen auf einer separaten beschreibbaren Partition und werden atomar geschrieben.
- Autostart per systemd als Benutzerdienst (startet nach PipeWire), automatischer Neustart bei Absturz, Watchdog.
- Lenkrad, Pico, Pro Micro, CD-Laufwerk und Soundkarte werden wieder erkannt, wenn sie ab- und wieder angesteckt werden.
- Wartungszugang per SSH über einen WLAN-Hotspot des Pi.

### Standbymodus

- Keine Motorengeräusche, die Ventilatoren drehen nicht.
- Musik läuft weiterhin, die Mittelkonsole und das CD-Laufwerk bleiben aktiv.
- Die LED-Streifen zeigen dieselben Lichtimpulse wie beim Fahren, nur sehr langsam.

#### Fernseher
Auf dem Röhrenfernseher laufen konfigurierbare Videos. Die Videos sind lokal gespeichert und werden in YAML mit Dateipfad, Displayname und Ersteller (optional) dokumentiert. Jedes Video kann einem oder mehreren Tags zugeordnet werden und optional einen Link zur Quelle und eine ID haben. Aus diesen Tags und IDs lässt sich ebenfalls in YAML ein "Fernsehprogramm" erstellen. Jeder Programmpunkt hat eine Startzeit und optional einen Tag. Mit Tag ist das deutsche Wort gemeint. Der Wert ist eine ganze Zahl >0. Sollten durch die Nummerierung der Tage in den Programmpunkten Lücken entstehen (z.B. Tag 1, Tag 2, Tag 5), muss das bei der Validierung der config gemeldet werden. Dem aktuellen Datum wird ein Tag in der Spanne zwischen dem kleinsten und dem größten Wert zugewiesen. Dabei ist der 1. Januar 1970 Tag 1. Alle darauffolgenden Tage haben jeweils aufsteigende Indices. Nach dem letzten Tag in der Spanne geht es wieder mit Tag 1 weiter (Modulo). Wenn ein Programmpunkt keinen Tag-Wert hat, gilt er für alle Tage. Wenn die Systemuhr die Startzeit eines am aktuellen Datum geltenden Programmpunkts erreicht, beginnt der entsprechende Programmpunkt. Ein Programmpunkt endet, wenn der nächste anfängt (auch über 0 Uhr hinaus). Wenn der Standbymodus startet, wird der Programmpunkt ausgewählt, dessen Startzeitpunkt am kürzesten zurückliegt. Welche Videos abgespielt werden, bestimmt entweder eine Liste aus Tags, aus denen in zufälliger Reihenfolge Videos ausgewählt werden, oder eine Liste aus IDs, die in der angegeben Reihenfolge in Dauerschleife abgespielt werden. Wenn im ersten Fall alle Videos mit den genannten Tags abgespielt wurden, wird eine neue zufällige Reihenfolge generiert und die Videos erneut abgespielt. Es gibt einen besonderen Programmpunkt ohne die üblichen Einträge: Die Sendepause. Während einer Sendepause werden keine Videos abgespielt sondern es wird ein Bildschirmschoner angezeigt. Es ist der klassische DVD-Spieler Bildschirmschoner, bei dem ein konfigurierbares kleines Bild vor schwarzem Hintergrund mit konstanter Geschwindigkeit diagonal über den Bildschirm wandert und an den Bildschirmrändern abprallt. Beim Übergang zwischen zwei Videos oder Programmpunkten wird kurz ein rauschendes Störbild angezeigt. Nach jedem Video wird in großen Buchstaben vor schwarzem Hintergrund in vier Zeilen "Das war\n\<Displayname>\nvon\n\<Ersteller>" angezeigt. Vor jedem Video dann "Es folgt\n\<Displayname>\nvon\n\<Ersteller>". Dabei sind Displayname und Ersteller in deutlich größerer Schrift. Wenn kein Ersteller angegeben wurde, sind es nur die ersten zwei Zeilen. Für jedes Video lassen sich "Es folgt", "Das war" und das Störbild davor einzeln abschalten. Videos haben keinen Ton. Nach einer Fahrt läuft das Video an derselben Stelle weiter. Videos werden mit tools/tv_video.py für den Fernseher umgewandelt (Ausschnitt, Bildrate, Graustufen, ohne Ton, Anfang und Ende abschneiden, HEVC). Wenn die Pedale betätigt werden oder das Lenkrad gedreht wird, informiert der Fernseher, dass der Motor mit dem Schlüssel gestartet werden muss.

Dieser Modus wird aktiviert:

- Nach dem Start des Pis
- Wenn die Pedale im Fahrtmodus 1 Minute lang nicht betätigt werden. Dann ist ein Abstellgeräusch zu hören.
- Wenn das Zündschloss im Fahrtmodus betätigt wird. Dann ist ein Abstellgeräusch zu hören.
- Wenn der Motor abgewürgt wurde

### Fahrtmodus

Dieser Modus wird aktiviert, wenn das Zündschloss im Standbymodus betätigt wird. Dabei ist ein Anlassgeräusch zu hören. Das Auto startet im Leerlauf.

Auf Basis der Eingabegeräte wird ein virtueller Ferrari mit Verbrennungsmotor und manueller Gangschaltung rudimentär simuliert. Realitätsgetreues Fahrverhalten oder authentischer Motorsound sind unwichtig. Es sollte dennoch eindrucksvoll sein.

__Gänge__: N (Leerlauf), dann 1 bis 6. Es gibt keinen Rückwärtsgang. Mit den Schaltwippen wird sequenziell hoch- und runtergeschaltet.

__Simulation__:
- Das Gaspedal erhöht die Geschwindigkeit, das Bremspedal verringert sie. Ohne Gas wird das Auto durch Roll- und Luftwiderstand langsam langsamer.
- Im Leerlauf folgt die Drehzahl frei dem Gaspedal (Hochdrehen im Stand), mindestens aber der Leerlaufdrehzahl.
- Im Gang ergibt sich die Drehzahl aus Geschwindigkeit und Übersetzung.
- Im 1. Gang gibt es unterhalb einer Geschwindigkeitsschwelle eine automatische "schleifende Kupplung": Die Drehzahl fällt nicht unter die Leerlaufdrehzahl, sodass man anfahren kann.
- __Drehzahlbegrenzer__: Bei maximaler Drehzahl wird die Leistung kurz unterbrochen. Der Motorsound stottert und auf dem Fernseher steht "HOCHSCHALTEN!".
- Die Reifen können bei abrupten Lenkmanövern, starker Beschleunigung oder starkem Bremsen die Haftung verlieren. Dann sind Quietschgeräusche zu hören.

__Abwürgen__:
- Wenn in einem Gang (nicht im Leerlauf) die Drehzahl gefährlich niedrig ist, blinken die LED-Streifen und der Röhrenfernseher. Auf dem Fernseher wird außerdem fett "RUNTERSCHALTEN!" angezeigt.
- Fällt die Drehzahl unter die Abwürgschwelle, wird der Motor abgewürgt.
- Die Software zählt mit und zeigt auf dem Bildschirm an, zum wievielten Mal das jetzt schon passiert ist.
- Bei einer runden Anzahl (10·x) wird ein Konfettieffekt eingeblendet und eine Partytröte ist zu hören.
- Dann geht der Motor aus und das Auto wechselt in den Standbymodus.

__Nitro__:
- Mit zurückgelegter Distanz füllt sich ein Nitro-Meter. Während Nitro aktiv ist, füllt es sich nicht.
- Wenn das Nitro voll ist, kann man es mit dem Nitro-Taster aktivieren. Dann ist die Leistung des Motors für kurze Zeit erhöht.
- *Später*: Solange Nitro aktiv ist, läuft die Nebelmaschine im Auspuff.

__Ton__: Die Lautsprecher erzeugen Fahrtgeräusche basierend auf Geschwindigkeit, Gang, Drehzahl und Reifenhaftung. Dazu gehören _nicht_ Fahrtwindgeräusche, dafür sind die Ventilatoren da.

__Ventilatoren__: Sie drehen sich je nach Geschwindigkeit schneller oder langsamer. Die Schwellen für die Stufen stehen in der Konfiguration.

__Röhrenfernseher__:
- Schwarzer Hintergrund, alle Elemente in einem Rechteck mit ca. 2 cm Abstand zu allen Bildschirmrändern
- Layout nach der Referenzgrafik images/fahrtanzeige-referenz.svg
- Geschwindigkeit in km/h als dreistellige Zahl in der Mitte, so groß wie in der Referenz. Font: Share Tech Mono
- Darunter die Drehzahl nur als Balken mit 14 Segmenten (ohne Zahl)
- Eingelegter Gang, Text "N123456", aktueller Gang in wesentlich größerer Schrift, andere Gänge ausgegraut, Font: Share Tech Mono
- Ventilatorgeschwindigkeit mit einem Ventilatorsymbol und drei Balken
- Warnungen ("RUNTERSCHALTEN!", "HOCHSCHALTEN!") blinken. Die restlichen Anzeigeelemente verschwinden. Font: Share Tech Mono
- An den Rändern wird die Bewegung des Autos anhand von Rechtecken (nur die Seitenlinien, nicht gefüllt) visualisiert. Die Rechtecke erscheinen ca. 3 cm von den Bildschirmrändern entfernt und umrahmen die restlichen Elemente. (ca. 1 cm überlappung) Sie bewegen sich passend zur Geschwindigkeit auf die Bildschirmränder zu, sodass ein visueller Effekt wie in einem Tunnel entsteht. Die Deckkraft der Rechtecke erhöht sich zum Rand hin, sodass die innersten Rechtecke trotz überlappung die Lesbarkeit nicht behindern. Beim Lenken verschieben sich die Rechtecke von links nach rechts und neigen sich, als würde man im Tunnel um eine Kurve fahren.
- Alle Grafiken gestalte ich selbst
- Zwischen 200 und 250 (konfigurierbar) Überblendung von der üblichen Anzeige (inkl. Warnungen und Rechtecke) zur Hochgeschwindigkeits-Anzeige: erst wird die übliche Anzeige ganz ausgeblendet, dann die Hochgeschwindigkeits-Anzeige eingeblendet (beide Spannen konfigurierbar)
    - Statisches Bild in Vollbild ohne Verzerrung, mit Transparenz, Pfad konfigurierbar
    - Oben mittig die Geschwindigkeitsanzeige in kleinerer Schrift, hinter dem Bild
- Zwischen 250 und 280 (konfigurierbar) graduelles Einblenden eines kontinuierlich von rechts nach links scrollenden Texts "MEMENTO MORI •" hinter dem ersten Bild und hinter der Geschwindigkeitsanzeige. Der Text taucht immer mit dem ersten Buchstaben zuerst auf (läuft von rechts herein). Es werden zwei Kopien des Textes dargestellt, sodass der linke Rand direkt auf den rechten Rand folgt und der ganze Bildschirm gefüllt ist. Der Text ist unten voll deckend und oben zu 60 % deckend. Font: Noto Serif

__LED-Streifen__:
- Lichtimpulse laufen von vorne zum Fahrer hin, ihre Geschwindigkeit hängt von der virtuellen Geschwindigkeit ab.
- Bei Nitro wird invertiert, welche LEDs an und welche aus sind, damit es insgesamt deutlich heller wird. Bei Nitro blinkt nichts, damit es nicht mit der Drehzahlwarnung verwechselt wird.
- Beim Lenken bewegen sich die Lichtimpulse diagonal. Sie sollten daher warscheinlich über LED Streifen hinweg ein einheitliches Koordinatensystem haben. Eine Mögliche Umsetzung wären zufällig angeordnete Kreise auf einer Fläche, in der jeder LED Streifen eine festgelegte Position einnimmt.
- Während Warnungen zum Hoch- oder Runterschalten blinken die Streifen. Die Lichtimpulse gehen dabei weiter. Die Streifen gehen nur immer wieder kurz aus.

### Mini-Spiele

#### Gemeinsamkeiten

__Aktivierung__:
Die Spiele werden aus dem Standby- oder Fahrtmodus mit einem Taster gestartet. Der Fahrtmodus wird dabei abgebrochen: Motorsound stumm, Ventilatoren aus.

__Ladebildschirm__:
- Schwarzer Hintergrund
- Logo (konfigurierbares Bild, transparent)
- Fake-Ladebalken (ca. 3s)
    - Unter Logo
    - Horizontal zentriert
    - Schlichtes weißes Rechteck außenrum
    - Füllt sich mit unregelmäßiger Geschwindigkeit weiß

__Abbruch:__
Nach 30 Sekunden ohne relevanten Input wird das Mini-Spiel automatisch beendet. Das Spiel kann jederzeit mit dem Start-Taster abgebrochen werden. Nach dem ersten Druck wird auf dem Bildschirm gefragt ob man wirklich abbrechen will (Nochmal drücken). Dafür hat man 5s Zeit (Countdown wird angezeigt). Währenddessen wird das Spiel pausiert. Nach einer vollendeten Partie wird das Spiel automatisch beendet. Nach dem Spiel kehrt das Auto in den Standby-Modus zurück.

#### Super-Turbo-Truthahn-Kicker

Eine Hommage an das Easter-Egg aus __DOOM__. Alle Grafiken und Sounds werden selbst gemacht.

- Es handelt sich um ein primitives 2D-Arcadespiel, bei dem man mit den Pedalen Truthähne treten muss.
- Auf dem Bildschirm erscheinen ein Truthahn, eine Punktzahl und ein Balken, der die verbleibende Zeit anzeigt (ca. 30 Sekunden). Davor ein Paar gebeugte Beine.
- Wenn man fest genug in eins der Pedale tritt (obere Schwelle), streckt sich das entsprechende Bein aus und der Truthahn wird getreten.
- Ein neuer Tritt mit diesem Pedal zählt erst, nachdem es losgelassen wurde (untere Schwelle).
- Bis zum ersten erfolgreichen Tritt werden als Tutorial wechselnd zwei Piktogramme von den Pedalen (einmal locker, einmal durchgedrückt) angezeigt.
- Nach x Tritten stirbt der Truthahn und ein neuer erscheint.
- Ziel ist es, den Highscore zu knacken, bevor die Zeit ausläuft.
- Die LED-Streifen blinken bei jedem Tritt.

Die Grafik und der Ton sind sehr einfach gehalten:
- Zwei Sprites für die Beine (ausgestreckt, gebeugt). Für die andere Seite gespiegelt.
- Drei Sprites für den Truthahn (normal, getreten, tot). Bei einem Tritt wird kurz das Getreten-Sprite angezeigt. Außerdem fliegen Federn. (Ein Sprite für die Feder)
- Kurzer 8-Bit-Loop im Hintergrund. Er läuft nur, wenn gerade keine Musik spielt.
- Soundeffekte: Treten, Truthahngeschrei, Punkte bekommen, Game Over, Highscore geknackt

#### Pong

Vor dem Fernseher ist eine Acrlyglasplatte (hauptsächlich als Schutz). An dieser Platte sind zwei Schiebepotentiometer und ein Start-Taster befestigt. Die Schiebepotentiometer bewegen die beiden "Schläger" an den Bildschirmrändern. Die Position der Potentiometer wird direkt auf die virtuellen Schläger übertragen. Möglicherweise muss der analoge Input geglättet werden, damit die Schläger nicht zittern. Ansonsten entsprechen die Regeln und auch Bild und Ton dem Original:

#### Grundprinzip

Es spielen zwei Spieler gegeneinander. Das Spiel ähnelt Tischtennis in der Draufsicht. Jeder steuert mit einem Schieberegler einen Schläger, der sich nur senkrecht am linken bzw. rechten Bildschirmrand bewegen lässt. Ein Ball (ein Quadrat) fliegt zwischen den Spielern hin und her. Am oberen und unteren Rand prallt er ab.

#### Punkte

Verpasst ein Spieler den Ball und dieser fliegt am Schläger vorbei, bekommt der Gegner einen Punkt. Die LED Streifen blinken kurz. Danach wird der Ball neu aufgeschlagen. Wer zuerst 11 Punkte hat, gewinnt.

#### Ballphysik

Der Abprallwinkel hängt davon ab, wo der Ball den Schläger trifft. Treffer in der Mitte schicken den Ball flach zurück, Treffer am Rand lenken ihn steiler ab. Der Ball wird im Laufe eines Ballwechsels schneller. Nach einer bestimmten Anzahl an Treffern in Folge zieht das Tempo an, bis es kaum noch zu halten ist.

#### Eigenheit der Original-Hardware

Die Schläger reichen nicht ganz bis zum oberen Bildrand. Dadurch entsteht eine kleine Lücke, in der ein Ball nicht zu erreichen ist. Das gilt als bekannter Quirk des Originals, weil es lange Ballwechsel begrenzt.

#### Sound
Einfache, prozedurale Piep-Effekte wie beim Original.

### Modusübergreifende Funktionen

- Am Lenkrad sind zahlreiche Knöpfe, die keine sinnvolle Funktion haben. Jedem Knopf wird eine Liste aus Soundeffekten zugeordnet, die bei wiederholtem Drücken nacheinander abgespielt werden. Die Zuordnung steht in der Konfiguration.
- Musiksteuerung funktioniert in allen Modi.
- *Später:* Die Strobo-Scheinwerfer kennen drei Betriebsarten, die per Mittelkonsole umgeschaltet werden:
    - Aus
    - An: Konstante Helligkeit
    - Strobo: An und aus im Takt zur Musik (Beat-Erkennung in der Software)
- *Später:* Die Diskokugel macht einfach ihr Ding und kann nur an- und ausgeschaltet werden.

## Meilensteine

0. Grundgerüst: Konfiguration (YAML), Pin-Plan, Protokoll zu Pico und Pro Micro, Audio-Routing in PipeWire.
1. Fahrsimulation ohne Ton mit Pedal und Lenkrad
2. Ventilatoren
3. Fahrtgeräusche
4. Musik per CD-Laufwerk abspielen und mit Buttons steuern, Künstler und Titel auf der LED-Matrix
5. Röhrenfernseher (Fahrmodus, Standby-Video)
6. LED-Streifen
7. Pong
8. Super-Turbo-Truthahn-Kicker
9. Lenkrad-Soundeffekte
10. Nitro und Nebelmaschine
11. Stroboskope
12. Diskokugel

## Offene Fragen

- Führen Vibrationen zu Lesefehlern beim CD-Laufwerk? Die CD wird ohnehin komplett in den RAM eingelesen (docs/meilenstein4.md), betroffen wäre also nur das Einlesen. Test steht aus.
- Soll der Nitro-Taster eine LED haben, die anzeigt, dass Nitro verfügbar ist? Ein Pin ist dafür reserviert.
- Was für Stroboskope kommen zum Einsatz und wie werden sie gesteuert? LED-Stroboskope lassen sich oft farblich einstellen und es gibt welche mit integriertem Mikrofon, die zwischen Strobo und konstanter Beleuchtung umgeschaltet werden können. Allerdings mit einer Infrarot-Fernbedienung. Muss ich die Fernbedienung mit einer Infrarot-LED imitieren oder gibt es eine bessere Alternative?
- Was für eine Nebelmaschine und wie wird sie gesteuert? (Aufheizzeit, heiße Düse, Rauchmelder im Zelt beachten)
- Wie werden Motor und Beleuchtung der Diskokugel an- und ausgeschaltet?
