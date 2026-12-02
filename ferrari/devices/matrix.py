"""LED-Matrix 64x8 aus verketteten MAX7219 am SPI des Pi (Meilenstein 4).

Ein eigener Thread überträgt das jeweils neueste Bild, damit SPI die Hauptschleife nie
blockiert. Gesendet wird nur bei Änderungen. Der MAX7219 meldet nichts zurück: Ob wirklich
eine Matrix dranhängt, merkt die Software nicht. Fehlt SPI (/dev/spidev*) oder luma,
wird einmal gewarnt und die Anzeige fällt weg.

Ein Bild ist bytes mit einer Spalte pro Byte, Bit 0 oben (siehe ferrari/marquee.py).
"""
from __future__ import annotations

import logging
import threading

from ..config import MatrixConfig

log = logging.getLogger("ferrari.matrix")


def to_rows(frame: bytes, width: int) -> bytes:
    """Spalten-Bytes in Zeilen für PIL-Modus "1" (je Zeile width/8 Byte, MSB links)."""
    out = bytearray(8 * ((width + 7) // 8))
    stride = (width + 7) // 8
    for x, col in enumerate(frame[:width]):
        if not col:
            continue
        bit = 0x80 >> (x & 7)
        for y in range(8):
            if col >> y & 1:
                out[y * stride + (x >> 3)] |= bit
    return bytes(out)


class Matrix(threading.Thread):
    def __init__(self, cfg: MatrixConfig):
        super().__init__(name="matrix", daemon=True)
        self.cfg = cfg
        self._cv = threading.Condition()
        self._frame: bytes | None = None
        self._sent: bytes | None = None
        self._quit = False
        self.available = False

    def show(self, frame: bytes):
        with self._cv:
            if frame != self._frame:
                self._frame = frame
                self._cv.notify()

    def _open(self):
        from luma.core.interface.serial import noop, spi
        from luma.led_matrix.device import max7219
        c = self.cfg
        serial = spi(port=c.spi_port, device=c.spi_device, gpio=noop())
        dev = max7219(serial, cascaded=c.cascaded, block_orientation=c.block_orientation,
                      rotate=c.rotate, blocks_arranged_in_reverse_order=c.reverse_order)
        dev.contrast(round(c.brightness * 255))
        return dev

    def run(self):
        try:
            dev = self._open()
        except Exception as e:      # ImportError, FileNotFoundError (kein SPI), ...
            log.warning("LED-Matrix nicht verfügbar: %s", e)
            return
        from PIL import Image
        self.available = True
        log.info("LED-Matrix bereit (%d Blöcke)", self.cfg.cascaded)
        w = self.cfg.width
        try:
            while True:
                with self._cv:
                    while not self._quit and self._frame == self._sent:
                        self._cv.wait()
                    if self._quit:
                        break
                    frame = self._frame
                img = Image.frombytes("1", (w, 8), to_rows(frame, w))
                try:
                    dev.display(img)
                except OSError as e:
                    log.warning("LED-Matrix: %s", e)
                self._sent = frame
        finally:
            try:
                dev.clear()     # der MAX7219 hält sein Bild sonst
            except OSError:
                pass

    def stop(self):
        with self._cv:
            self._quit = True
            self._cv.notify()

    def close(self):
        self.stop()
        if self.is_alive():
            self.join(timeout=1)
