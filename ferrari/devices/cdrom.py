"""CD-Laufwerk (Apple SuperDrive) über Linux-ioctls, ohne Programmlogik.

Alles läuft über fcntl.ioctl und SG_IO, es braucht keine Pakete und kein root, nur die Gruppe
cdrom. Die Aufrufe blockieren (Anlaufen, Lesen, Auswerfen bis zu einigen Sekunden) und
gehören deshalb in den Thread des CD-Spielers (ferrari/cdplayer.py), nie in die Hauptschleife.

    python -m ferrari.devices.cdrom [GERÄT]     zeigt Status, TOC und CD-Text
"""
from __future__ import annotations

import ctypes
import errno
import fcntl
import os
import struct
import time
from dataclasses import dataclass

# linux/cdrom.h
CDROMSTOP = 0x5308
CDROMEJECT = 0x5309
CDROMREADTOCHDR = 0x5305
CDROMREADTOCENTRY = 0x5306
CDROMREADAUDIO = 0x530E
CDROM_DRIVE_STATUS = 0x5326
CDROM_DISC_STATUS = 0x5327
CDROM_LOCKDOOR = 0x5329
CDSL_CURRENT = 0x7FFFFFFF
CDROM_LBA = 0x01
CDROM_LEADOUT = 0xAA

# Laufwerksstatus (CDROM_DRIVE_STATUS)
CDS_NO_INFO, CDS_NO_DISC, CDS_TRAY_OPEN, CDS_DRIVE_NOT_READY, CDS_DISC_OK = range(5)
STATUS_NAMES = {0: "keine Info", 1: "keine CD", 2: "leer", 3: "zieht ein", 4: "bereit"}
# Art der CD (CDROM_DISC_STATUS)
CDS_AUDIO, CDS_MIXED = 100, 105
DISC_NAMES = {100: "Audio", 101: "Daten", 102: "Daten", 103: "XA", 104: "XA", 105: "gemischt"}

SG_IO = 0x2285
SG_DXFER_NONE = -1
SG_DXFER_FROM_DEV = -3

FRAME_BYTES = 2352          # ein Sektor: 588 Stereo-Samples, s16le, 44,1 kHz
FRAMES_PER_S = 75
SESSION_GAP = 11400         # Sektoren zwischen Audio- und Daten-Session (Enhanced CD)
CTRL_DATA = 0x4             # Bit im Control-Feld der TOC: Datentrack

# Apple SuperDrive: nimmt an fremden Rechnern erst nach diesem Befehl CDs an, und das nach
# jedem Anstecken wieder (geprüft in Meilenstein 4)
SUPERDRIVE_WAKE = bytes([0xEA, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0])

# Fehler, nach denen das Gerät weg ist (abgesteckt) und neu geöffnet werden muss
GONE_ERRNOS = {errno.ENODEV, errno.ENXIO, errno.ENOENT, errno.EBADF}


class _SgIoHdr(ctypes.Structure):
    _fields_ = [
        ("interface_id", ctypes.c_int), ("dxfer_direction", ctypes.c_int),
        ("cmd_len", ctypes.c_ubyte), ("mx_sb_len", ctypes.c_ubyte),
        ("iovec_count", ctypes.c_ushort), ("dxfer_len", ctypes.c_uint),
        ("dxferp", ctypes.c_void_p), ("cmdp", ctypes.c_void_p), ("sbp", ctypes.c_void_p),
        ("timeout", ctypes.c_uint), ("flags", ctypes.c_uint), ("pack_id", ctypes.c_int),
        ("usr_ptr", ctypes.c_void_p), ("status", ctypes.c_ubyte),
        ("masked_status", ctypes.c_ubyte), ("msg_status", ctypes.c_ubyte),
        ("sb_len_wr", ctypes.c_ubyte), ("host_status", ctypes.c_ushort),
        ("driver_status", ctypes.c_ushort), ("resid", ctypes.c_int),
        ("duration", ctypes.c_uint), ("info", ctypes.c_uint),
    ]


class _ReadAudio(ctypes.Structure):
    # struct cdrom_read_audio: union addr (int lba), addr_format, nframes, buf
    _fields_ = [("lba", ctypes.c_int), ("addr_format", ctypes.c_ubyte),
                ("nframes", ctypes.c_int), ("buf", ctypes.c_void_p)]


# struct cdrom_tocentry: track, adr:4|ctrl:4, format, union addr (int lba), datamode
_TOCENTRY = struct.Struct("BBBxiB3x")


@dataclass(frozen=True)
class Track:
    number: int     # Tracknummer auf der CD (1..99)
    start: int      # erster Sektor (LBA)
    length: int     # Sektoren

    @property
    def end(self) -> int:
        return self.start + self.length


@dataclass(frozen=True)
class TocEntry:
    number: int
    start: int
    data: bool


def audio_tracks(entries: list[TocEntry], leadout: int) -> list[Track]:
    """Audiotracks aus der TOC. Ein Track endet beim nächsten Eintrag, vor einem Datentrack
    (Enhanced CD, zweite Session) um die Session-Lücke früher."""
    tracks = []
    for i, e in enumerate(entries):
        if e.data:
            continue
        if i + 1 < len(entries):
            nxt = entries[i + 1]
            end = nxt.start - SESSION_GAP if nxt.data else nxt.start
        else:
            end = leadout
        if end > e.start:
            tracks.append(Track(e.number, e.start, end - e.start))
    return tracks


@dataclass(frozen=True)
class CdText:
    """CD-Text, Index 0 = Album, 1..n = Tracks."""
    titles: list[str]
    performers: list[str]

    def track(self, n: int) -> tuple[str, str]:
        """(Interpret, Titel) für Track n. Fehlt der Interpret, gilt der des Albums."""
        title = self.titles[n] if n < len(self.titles) else ""
        perf = self.performers[n] if n < len(self.performers) else ""
        if not perf and self.performers:
            perf = self.performers[0]
        return perf, title


PACK_TITLE, PACK_PERFORMER, PACK_SIZE_INFO = 0x80, 0x81, 0x8F


def parse_cdtext(data: bytes, tracks: int) -> CdText | None:
    """Antwort auf READ TOC Format 5 (4 Byte Kopf, dann Packs zu 18 Byte). Nur Block 0
    (erste Sprache). Zeichensatz meist ISO-8859-1, ASCII ist eine Teilmenge davon; MS-JIS
    (0x80) wird nicht unterstützt. Gibt None zurück, wenn es keinen CD-Text gibt."""
    fields: dict[int, bytearray] = {}
    charset = 0
    for i in range(4, len(data) - 17, 18):
        p = data[i:i + 18]
        if (p[3] >> 4) & 0x07:          # Blocknummer > 0: weitere Sprachen
            continue
        if p[3] & 0x80:                 # Doppelbyte-Zeichen
            continue
        if p[0] == PACK_SIZE_INFO and p[1] == 0:
            charset = p[4]
        fields.setdefault(p[0], bytearray()).extend(p[4:16])
    if PACK_TITLE not in fields and PACK_PERFORMER not in fields or charset == 0x80:
        return None

    def split(key):
        raw = bytes(fields.get(key, b""))
        parts = [s.decode("latin-1") for s in raw.split(b"\0")]
        # Ein Tab steht für "wie der vorige Eintrag"
        for k in range(1, len(parts)):
            if parts[k] == "\t":
                parts[k] = parts[k - 1]
        parts = [s.strip() for s in parts]
        parts = parts[: tracks + 1]
        return parts + [""] * (tracks + 1 - len(parts))

    return CdText(split(PACK_TITLE), split(PACK_PERFORMER))


class CdDrive:
    """Ein geöffnetes Laufwerk. Alle Methoden können OSError werfen."""

    def __init__(self, path: str):
        self.path = path
        # O_RDWR ist nötig: Nur lesend lehnt der Kernel den Aufweckbefehl ab (EPERM)
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
        self._buf = ctypes.create_string_buffer(FRAME_BYTES * 75)

    def close(self):
        if self.fd is not None:
            try:
                os.close(self.fd)
            except OSError:
                pass
            self.fd = None

    def _sg(self, cdb: bytes, n: int = 0, timeout_ms: int = 15000) -> tuple[int, bytes]:
        cmd = (ctypes.c_ubyte * len(cdb)).from_buffer_copy(cdb)
        buf = ctypes.create_string_buffer(max(n, 1))
        sense = (ctypes.c_ubyte * 32)()
        h = _SgIoHdr(interface_id=ord("S"),
                     dxfer_direction=SG_DXFER_FROM_DEV if n else SG_DXFER_NONE,
                     cmd_len=len(cdb), mx_sb_len=32, dxfer_len=n,
                     dxferp=ctypes.addressof(buf), cmdp=ctypes.addressof(cmd),
                     sbp=ctypes.addressof(sense), timeout=timeout_ms)
        fcntl.ioctl(self.fd, SG_IO, h)
        return h.status, (buf.raw[: n - h.resid] if n else b"")

    def wake(self) -> bool:
        """Aufweckbefehl des SuperDrive. Andere Laufwerke lehnen ihn ab, das schadet nicht."""
        status, _ = self._sg(SUPERDRIVE_WAKE)
        return status == 0

    def status(self) -> int:
        return fcntl.ioctl(self.fd, CDROM_DRIVE_STATUS, CDSL_CURRENT)

    def disc_type(self) -> int:
        return fcntl.ioctl(self.fd, CDROM_DISC_STATUS, 0)

    def toc(self) -> tuple[list[TocEntry], int]:
        first, last = fcntl.ioctl(self.fd, CDROMREADTOCHDR, bytes(2))[:2]

        def entry(t):
            r = fcntl.ioctl(self.fd, CDROMREADTOCENTRY, _TOCENTRY.pack(t, 0, CDROM_LBA, 0, 0))
            _, adr_ctrl, _, lba, _ = _TOCENTRY.unpack(r)
            return lba, adr_ctrl >> 4      # adr in den unteren, ctrl in den oberen 4 Bit

        entries = []
        for t in range(first, last + 1):
            lba, ctrl = entry(t)
            entries.append(TocEntry(t, lba, bool(ctrl & CTRL_DATA)))
        return entries, entry(CDROM_LEADOUT)[0]

    def tracks(self) -> list[Track]:
        return audio_tracks(*self.toc())

    def read(self, lba: int, frames: int, out: memoryview) -> None:
        """Liest frames Sektoren Audio ab lba nach out (frames * 2352 Byte)."""
        if frames > 75:
            raise ValueError("höchstens 75 Sektoren pro Aufruf")
        ra = _ReadAudio(lba, CDROM_LBA, frames, ctypes.addressof(self._buf))
        fcntl.ioctl(self.fd, CDROMREADAUDIO, ra)   # gibt das GIL frei
        out[: frames * FRAME_BYTES] = self._buf.raw[: frames * FRAME_BYTES]

    def cdtext(self, tracks: int) -> CdText | None:
        """CD-Text per READ TOC Format 5. Ohne CD-Text braucht das SuperDrive 6,4 s."""
        status, head = self._sg(bytes([0x43, 0, 5, 0, 0, 0, 0, 0, 4, 0]), 4)
        if status or len(head) < 2:
            return None
        n = min(int.from_bytes(head[:2], "big") + 2, 0xFFFF)
        if n <= 4:
            return None
        status, data = self._sg(bytes([0x43, 0, 5, 0, 0, 0, 0, n >> 8, n & 0xFF, 0]), n)
        return parse_cdtext(data, tracks) if status == 0 else None

    def stop(self) -> None:
        """Motor anhalten (nach dem Einlesen). Beim nächsten Lesen läuft er wieder an."""
        fcntl.ioctl(self.fd, CDROMSTOP)

    def eject(self, busy_timeout_s: float = 5.0) -> None:
        """Entsperren und auswerfen. Beides geht nur, wenn kein anderer Prozess das Gerät
        offen hat (sonst EBUSY, z.B. kurz nach dem Einlegen durch udev). Dann wiederholen."""
        deadline = time.monotonic() + busy_timeout_s
        while True:
            try:
                fcntl.ioctl(self.fd, CDROM_LOCKDOOR, 0)
                fcntl.ioctl(self.fd, CDROMEJECT)
                return
            except OSError as e:
                if e.errno != errno.EBUSY or time.monotonic() > deadline:
                    raise
                time.sleep(0.2)


def main():
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "/dev/ferrari-cd"
    if not os.path.exists(path):
        path = "/dev/sr0"
    d = CdDrive(path)
    print(f"Gerät {path}, Aufweckbefehl {'ok' if d.wake() else 'abgelehnt'}")
    st = d.status()
    print("Status:", STATUS_NAMES.get(st, st))
    if st != CDS_DISC_OK:
        return
    print("Art:", DISC_NAMES.get(d.disc_type(), d.disc_type()))
    tracks = d.tracks()
    total = sum(t.length for t in tracks)
    print(f"{len(tracks)} Audiotracks, {total / FRAMES_PER_S / 60:.1f} min")
    t0 = time.monotonic()
    text = d.cdtext(len(tracks))
    print(f"CD-Text ({time.monotonic() - t0:.1f} s): {'keiner' if text is None else ''}")
    for t in tracks:
        perf, title = text.track(t.number) if text else ("", "")
        print(f"  {t.number:2d}  {t.length / FRAMES_PER_S / 60:5.2f} min  {perf} – {title}"
              if text else f"  {t.number:2d}  {t.length / FRAMES_PER_S / 60:5.2f} min")
    d.close()


if __name__ == "__main__":
    main()
