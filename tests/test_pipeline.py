from datetime import date

import pytest

from src.navi import connect, store_snapshot
from src.pipeline import messages, normalize, pending, replace_events

URL = 'https://example.com/event'


@pytest.mark.parametrize('field', ['start', 'end', 'booking_start', 'booking_end'])
def test_invalid_date(field):
    with pytest.raises(ValueError):
        normalize({'title': 'event', field: 'invalid'}, URL)


@pytest.mark.parametrize('status', ['full', 'cancelled', 'ended'])
def test_excluded(status):
    e = normalize({'title': 'event', 'start': '2026-12-19', 'status': status}, URL)
    assert len(messages([e], date(2026, 12, 17))) == 1


def test_carousel_limit():
    events = [normalize({'title': str(i), 'start': '2026-12-19'}, URL) for i in range(20)]
    result = messages(events, date(2026, 12, 17))
    assert len(result[1]['contents']['contents']) == 12
    assert '20件（12件表示）' in result[0]['text']


def test_pending_and_replace():
    db = connect(':memory:')
    store_snapshot(db, URL, 'a')
    url, digest, _ = pending(db)[0]
    e = normalize({'title': 'event'}, URL)
    replace_events(db, url, digest, [e, e])
    assert not pending(db)
    assert db.execute('SELECT count(*) FROM events').fetchone()[0] == 1
    store_snapshot(db, URL, 'b')
    url, digest, _ = pending(db)[0]
    replace_events(db, url, digest, [])
    assert db.execute('SELECT count(*) FROM events').fetchone()[0] == 0
