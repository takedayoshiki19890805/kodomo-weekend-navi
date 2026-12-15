from datetime import date

from src.pipeline import messages
from src.schedule import actual_dates, enrich


def test_weekly_exclusions():
    e = {'start': '2026-12-01', 'end': '2027-01-10'}
    enrich(e, {'schedule_type': 'weekly', 'weekdays': [5, 6], 'excluded_dates': ['2026-12-19']})
    assert actual_dates(e, date(2026, 12, 19), date(2026, 12, 20)) == [date(2026, 12, 20)]


def test_weekend_and_booking_keep_original_period():
    e = {'title': '体験', 'source_url': 'https://example.com', 'start': '2026-12-01',
         'end': '2027-01-10', 'booking_end': '2026-12-25', 'status': 'open'}
    enrich(e, {'schedule_type': 'selected', 'event_dates': ['2026-12-19', '2026-12-20']})
    result = messages([e], date(2026, 12, 16))
    assert result[1]['contents']['contents'][0]['header']['contents'][1]['text'] == '12/19（土）・12/20（日）'
    body = result[2]['contents']['contents'][0]['body']['contents']
    assert any('12/1' in t['text'] and '1/10' in t['text'] for t in body)
    assert any(t['text'] == '指定日開催' for t in body)
    assert e['start'] == '2026-12-01'


def test_unknown_schedule():
    e = {'start': '2026-12-01', 'end': '2027-01-10'}
    enrich(e, {'schedule_type': 'unknown'})
    assert not actual_dates(e, date(2026, 12, 19), date(2026, 12, 20))
