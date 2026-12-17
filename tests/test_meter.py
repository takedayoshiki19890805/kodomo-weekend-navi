import sqlite3

from src.meter import Meter, estimate


def test_meter():
    db = sqlite3.connect(':memory:')
    m = Meter(db, '2026-12', 800, 150)
    assert m.reserve('search', 30)
    usage = {'input_tokens': 10000, 'output_tokens': 1000}
    m.settle(usage, 2)
    assert m.reserved == round(150 + estimate(usage, 2), 3)
    assert Meter(db, '2026-12', 800, 0).reserved == m.reserved
    assert Meter(db, '2027-01', 800).reserve('search', 30)


def test_compact():
    from src.efficiency import compact_text, date_signals

    assert compact_text('ホーム\n\n親子工作\n12月19日') == '親子工作\n12月19日'
    assert len(date_signals('R9.1/5 と 12月19日')) == 2
