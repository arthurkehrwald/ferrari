"""Layout der Fahranzeige in mm, abgelesen aus images/fahrtanzeige-referenz.svg (Seite
120 x 100 mm, inkscape --query-all). Rechtecke sind (x, y, Breite, Höhe) der sichtbaren Tinte.
Screen.ref_rect() legt sie unverzerrt in den sichtbaren Bereich.
"""

# Ebene "Normal layer"
SPEED = (35.4, 19.3, 49.2, 23.9)        # "098", Share Tech Mono, Ziffernhöhe 23,9
SPEED_CENTER_X = 60.0
RPM = (17.7, 49.8, 84.6, 7.9)           # 14 Segmente inklusive Kontur
RPM_SEGMENT = (4.87, 7.85)              # rpm-rect-*.svg
GEARS_X = 19.0                          # "N123456", linke Kante
GEARS_BASELINE = 81.5
GEAR_CAP = 6.3                          # Ziffernhöhe der anderen Gänge
GEAR_CAP_ACTIVE = 12.6                  # Ziffernhöhe des eingelegten Gangs
FANS = (76.2, 62.3, 24.8, 19.5)         # fans-<stufe>.svg

# Ebene "Schalten"
WARN_TEXT_TOP = 65.1                    # "RUNTERSCHALTEN!" / "HOCHSCHALTEN!"
WARN_TEXT_CAP = 9.9
WARN_TEXT_W = 110.2
ARROW = (35.2, 20.5, 49.6, 34.3)        # downarrow.png, für "hoch" um 180° gedreht

# Ebene "High speed layer"
HS_SPEED_TOP = 3.2                      # Geschwindigkeit oben, klein
HS_SPEED_CAP = 17.9
HS_IMAGE = (6.4, -5.6, 105.7, 105.7)    # skull-mono.png, quadratisch, ragt oben hinaus
MEMENTO_TOP = 1.2                       # "MEMENTO MORI •", Noto Serif
MEMENTO_CAP = 99.3
