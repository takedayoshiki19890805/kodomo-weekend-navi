from datetime import date

import pytest

from src.live import verified_events
from src.navi import classify
from src.schedule import eligible, enrich


def test_selected():
    e = {'start': '2026-12-01', 'end': '2026-12-30'}
    enrich(e, {'schedule_type': 'selected', 'event_dates': ['2026-12-25']})
    assert not classify([e], date(2026, 12, 16))['weekend']
    assert classify([e], date(2026, 12, 23))['weekend'] == []


def test_selected_weekend():
    e = {'start': '2026-12-01', 'end': '2026-12-30'}
    enrich(e, {'schedule_type': 'selected', 'event_dates': ['2026-12-19']})
    assert classify([e], date(2026, 12, 16))['weekend'] == [e]


def test_unknown():
    e = {'start': '2026-12-01', 'end': '2026-12-30', 'schedule_type': 'unknown'}
    assert not classify([e], date(2026, 12, 16))['weekend']


def test_age():
    assert not eligible({'age': '高校生'})
    assert eligible({'age': '小学生以上'})


def test_whitespace():
    assert verified_events([{'title': '工作', 'evidence': '工作 教室'}], '工作\n教室', 'https://example.com')


def test_outside():
    with pytest.raises(ValueError):
        enrich({'start': '2026-12-01', 'end': '2026-12-30'}, {'schedule_type': 'selected', 'event_dates': ['2027-01-01']})
