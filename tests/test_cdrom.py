from ferrari.devices.cdrom import (SESSION_GAP, TocEntry, Track, audio_tracks,
                                   parse_cdtext)


def test_audio_tracks_plain():
    entries = [TocEntry(1, 0, False), TocEntry(2, 1000, False), TocEntry(3, 2500, False)]
    assert audio_tracks(entries, 4000) == [Track(1, 0, 1000), Track(2, 1000, 1500),
                                           Track(3, 2500, 1500)]


def test_audio_tracks_enhanced_cd_skips_data_and_session_gap():
    entries = [TocEntry(1, 0, False), TocEntry(2, 1000, False),
               TocEntry(3, 1000 + 5000 + SESSION_GAP, True)]
    tracks = audio_tracks(entries, 90000)
    assert tracks == [Track(1, 0, 1000), Track(2, 1000, 5000)]


def test_audio_tracks_mixed_mode_data_first():
    entries = [TocEntry(1, 0, True), TocEntry(2, 3000, False)]
    assert audio_tracks(entries, 9000) == [Track(2, 3000, 6000)]


def packs(kind: int, text: bytes, block: int = 0) -> bytes:
    """CD-Text-Packs zu 12 Zeichen wie vom Laufwerk (CRC wird nicht geprüft)."""
    out = b""
    for seq, i in enumerate(range(0, len(text), 12)):
        chunk = text[i:i + 12].ljust(12, b"\0")
        out += bytes([kind, 0, seq, block << 4]) + chunk + b"\0\0"
    return out


def cdtext_response(titles, performers, extra=b"") -> bytes:
    body = (packs(0x80, b"\0".join(t.encode("latin-1") for t in titles) + b"\0")
            + packs(0x81, b"\0".join(p.encode("latin-1") for p in performers) + b"\0")
            + bytes([0x8F, 0, 0, 0, 0x00]) + bytes(13) + extra)
    return (len(body) + 2).to_bytes(2, "big") + b"\0\0" + body


def test_parse_cdtext_burned_playlist():
    # Wie die gebrannte Testplaylist (Meilenstein 4): Album, dann Tracks
    data = cdtext_response(["Cabrio fahren", "The Back Seat of My Car", "Fever"],
                           ["Playlist", "I Monster", "Dua Lipa, Angèle"])
    text = parse_cdtext(data, 2)
    assert text.titles == ["Cabrio fahren", "The Back Seat of My Car", "Fever"]
    assert text.track(2) == ("Dua Lipa, Angèle", "Fever")


def test_parse_cdtext_pads_missing_and_uses_album_performer():
    data = cdtext_response(["Album", "Eins"], ["Band"])
    text = parse_cdtext(data, 3)
    assert text.track(1) == ("Band", "Eins")
    assert text.track(3) == ("Band", "")


def test_parse_cdtext_ignores_other_blocks():
    other = packs(0x80, b"Japanisch\0", block=1)
    data = cdtext_response(["A", "T1"], ["P", "Q"], extra=other)
    assert parse_cdtext(data, 1).titles == ["A", "T1"]


def test_parse_cdtext_empty():
    assert parse_cdtext(b"\x00\x02\x00\x00", 5) is None


def test_cdtext_tab_means_same_as_previous():
    data = cdtext_response(["A", "x", "y"], ["P", "Band", "\t"])
    assert parse_cdtext(data, 2).track(2) == ("Band", "y")
