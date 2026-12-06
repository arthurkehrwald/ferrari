from pathlib import Path

import pytest
import yaml

from ferrari.tv.catalog import CatalogError, load, parse, parse_time

REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def base(tmp_path):
    for name in ("a.mp4", "b.mp4", "c.mp4"):
        (tmp_path / name).write_bytes(b"")
    return tmp_path


def raw(text):
    return yaml.safe_load(text)


VALID = """
videos:
  - {id: a, file: a.mp4, title: A, author: X, tags: [t1]}
  - {id: b, file: b.mp4, title: B, tags: [t1, t2]}
  - {file: c.mp4, title: C, tags: [t2]}
program:
  - {start: "06:00", tags: [t2]}
  - {start: "12:00", day: 1, ids: [b, a]}
  - {start: "12:00", day: 2, tags: [t1]}
  - {start: 02:00, pause: true}
"""


def errors(text, base):
    with pytest.raises(CatalogError) as e:
        parse(raw(text), base)
    return e.value.errors


def test_valid(base):
    c = parse(raw(VALID), base)
    assert c.days == 2 and not c.warnings
    assert [v.title for v in c.videos_for(c.program[0])] == ["B", "C"]
    assert [v.title for v in c.videos_for(c.program[1])] == ["B", "A"]
    assert c.videos_for(c.program[3]) == []
    assert c.program[3].start_s == 2 * 3600          # 02:00 ohne Anführungszeichen
    assert c.videos[0].file == base / "a.mp4"


def test_parse_time():
    assert parse_time("14:30") == 14 * 3600 + 30 * 60
    assert parse_time("00:00:05") == 5
    assert parse_time(870) == 14 * 3600 + 30 * 60     # YAML: 14:30 -> 870
    for bad in ("24:00", "12:60", "12", "x", 99999, True, None):
        assert parse_time(bad) is None


def test_day_gaps(base):
    text = VALID.replace("day: 2", "day: 5")
    assert any("Tag 2, 3, 4 fehlen" in e for e in errors(text, base))
    text = VALID.replace("day: 1", "day: 3").replace("day: 2", "day: 2")
    assert any("Tag 1 fehlt" in e for e in errors(text, base))


def test_item_needs_exactly_one_kind(base):
    errs = errors("""
videos: [{id: a, file: a.mp4, title: A, tags: [t]}]
program:
  - {start: "01:00", tags: [t], ids: [a]}
  - {start: "02:00"}
  - {start: "03:00", pause: false}
""", base)
    assert sum("genau eins" in e for e in errs) == 3


def test_unknown_references(base):
    errs = errors("""
videos: [{id: a, file: a.mp4, title: A, tags: [t]}]
program:
  - {start: "01:00", tags: [nix]}
  - {start: "02:00", ids: [a, b]}
""", base)
    assert any("kein Video hat den Tag 'nix'" in e for e in errs)
    assert any("unbekannte ID 'b'" in e for e in errs)


def test_duplicates(base):
    errs = errors("""
videos:
  - {id: a, file: a.mp4, title: A, tags: [t]}
  - {id: a, file: b.mp4, title: B, tags: [t]}
program:
  - {start: "01:00", tags: [t]}
  - {start: "01:00", day: 1, tags: [t]}
""", base)
    assert any("'a' gibt es schon" in e for e in errs)
    assert any("selben Zeit" in e for e in errs)


def test_same_time_on_different_days_is_fine(base):
    c = parse(raw(VALID), base)
    assert c.program[1].start_s == c.program[2].start_s


def test_missing_file_is_warning(base):
    c = parse(raw(VALID.replace("c.mp4", "fehlt.mp4")), base)
    assert any("fehlt.mp4" in w for w in c.warnings)
    assert [v.title for v in c.videos_for(c.program[0])] == ["B"]


def test_unknown_keys_and_bad_types(base):
    errs = errors("""
videos: [{file: a.mp4, title: A, tags: t, colour: red}]
program: [{start: "1:00", tags: [x], when: now}]
extra: 1
""", base)
    assert any("colour" in e for e in errs)
    assert any("when" in e for e in errs)
    assert any("extra" in e for e in errs)
    assert any("tags: erwartet" in e for e in errs)


def test_load_errors(tmp_path):
    with pytest.raises(CatalogError):
        load(tmp_path / "gibtsnicht.yaml")
    (tmp_path / "x.yaml").write_text("videos: [")
    with pytest.raises(CatalogError):
        load(tmp_path / "x.yaml")


def test_example_file_is_valid():
    c = load(REPO / "setup" / "tv.example.yaml")
    assert c.program[0].pause


def test_video_flags(base):
    from ferrari.tv.catalog import parse
    raw = {"videos": [{"file": "a.mp4", "title": "A", "tags": ["t"], "es_folgt": False,
                       "rauschen": False},
                      {"file": "b.mp4", "title": "B", "tags": ["t"], "das_war": "nein"}],
           "program": [{"start": "00:00", "tags": ["t"]}]}
    with pytest.raises(CatalogError) as e:
        parse(raw, base, check_files=False)
    assert "videos[1].das_war: erwartet true oder false" in str(e.value)
    raw["videos"][1]["das_war"] = False
    a, b = parse(raw, base, check_files=False).videos
    assert (a.es_folgt, a.das_war, a.rauschen) == (False, True, False)
    assert (b.es_folgt, b.das_war, b.rauschen) == (True, False, True)
