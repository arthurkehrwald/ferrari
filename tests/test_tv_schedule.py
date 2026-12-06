import datetime as dt

from ferrari.tv import schedule
from ferrari.tv.catalog import ProgramItem


def item(i, hhmm, day=None, pause=False):
    h, m = map(int, hhmm.split(":"))
    return ProgramItem(i, h * 3600 + m * 60, day, None if pause else ("x",), None, pause)


def at(y, mo, d, h=0, mi=0, s=0):
    return dt.datetime(y, mo, d, h, mi, s)


def test_day_number_starts_at_epoch():
    assert schedule.day_number(dt.date(1970, 1, 1), 3) == 1
    assert schedule.day_number(dt.date(1970, 1, 2), 3) == 2
    assert schedule.day_number(dt.date(1970, 1, 3), 3) == 3
    assert schedule.day_number(dt.date(1970, 1, 4), 3) == 1
    assert schedule.day_number(dt.date(2026, 12, 6), 1) == 1
    # 6.12.2026 ist Tag 20793 seit 1970
    assert schedule.day_number(dt.date(2026, 12, 6), 5) == (dt.date(2026, 12, 6)
                                                            - dt.date(1970, 1, 1)).days % 5 + 1


def test_current_is_latest_started():
    p = [item(0, "06:00"), item(1, "22:00"), item(2, "02:00", pause=True)]
    assert schedule.current(p, 1, at(2026, 12, 6, 12))[0].index == 0
    assert schedule.current(p, 1, at(2026, 12, 6, 22))[0].index == 1     # genau zur Startzeit
    assert schedule.current(p, 1, at(2026, 12, 6, 21, 59, 59))[0].index == 0


def test_current_continues_over_midnight():
    p = [item(0, "06:00"), item(1, "22:00")]
    it, start = schedule.current(p, 1, at(2026, 12, 7, 1, 30))
    assert it.index == 1 and start == at(2026, 12, 6, 22)


def test_days_cycle_and_items_without_day():
    p = [item(0, "08:00"), item(1, "12:00", day=1), item(2, "12:00", day=2)]
    d1 = dt.date(1970, 1, 1) + dt.timedelta(days=100)      # 100 % 2 = 0 -> Tag 1
    noon = dt.datetime.combine(d1, dt.time(13))
    assert schedule.current(p, 2, noon)[0].index == 1
    assert schedule.current(p, 2, noon + dt.timedelta(days=1))[0].index == 2
    assert schedule.current(p, 2, noon + dt.timedelta(days=2))[0].index == 1
    assert schedule.current(p, 2, dt.datetime.combine(d1, dt.time(9)))[0].index == 0


def test_search_goes_back_over_days_without_items():
    # Tag 2 hat keinen eigenen Punkt: Dort läuft der von Tag 1 weiter
    p = [item(0, "10:00", day=1), item(1, "00:00", day=3)]
    d1 = dt.date(1970, 1, 1) + dt.timedelta(days=99)    # 99 % 3 = 0 -> Tag 1
    assert schedule.day_number(d1, 3) == 1
    t = dt.datetime.combine(d1 + dt.timedelta(days=1), dt.time(15))   # Tag 2
    assert schedule.current(p, 3, t)[0].index == 0


def test_empty_program():
    assert schedule.current([], 1, at(2026, 1, 1)) is None
    assert schedule.next_change([], 1, at(2026, 1, 1)) is None


def test_next_change():
    p = [item(0, "06:00"), item(1, "22:00")]
    t, it = schedule.next_change(p, 1, at(2026, 12, 6, 23))
    assert it.index == 0 and t == at(2026, 12, 7, 6)


def test_listing():
    p = [item(0, "06:00"), item(1, "12:00", day=2)]
    rows = schedule.listing(p, 2, dt.date(1970, 1, 1), 2)
    assert [(num, [it.index for _, it in items]) for _, num, items in rows] == \
        [(1, [0]), (2, [0, 1])]
