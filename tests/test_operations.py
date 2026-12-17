import sqlite3
from datetime import UTC, date, datetime, timedelta

from src.operations import checked, freshness, location, metrics
from src.quality_v109 import gap_query


def test_location():
    e = {'source_url': 'https://www.expo70-park.jp/event/78102/', 'venue': '自然観察学習館 moricara', 'city': '茨木市'}
    assert location(e)['city'] == '吹田市'
    assert e['city'] == '茨木市'


def test_freshness():
    db = sqlite3.connect(':memory:')
    e = {'source_url': 'https://example.org/event'}
    now = datetime.now(UTC)
    assert freshness(db, [e], now)[0]['freshness'] == 'unknown'
    checked(db, e['source_url'])
    assert freshness(db, [e], now)[0]['freshness'] == 'fresh'
    assert freshness(db, [e], now + timedelta(days=9))[0]['freshness'] == 'stale'


def test_metrics():
    assert metrics([{'status': 'extracted', 'events': 2}], [{'tool_calls': 3}])['extracted_records'] == 2


def test_regional_booking():
    seen = set()
    for _ in range(8):
        seen.add(gap_query(date(2026, 12, 17), [], seen))
    assert any('申込開始' in q and '2026-12-21' in q for q in seen)
