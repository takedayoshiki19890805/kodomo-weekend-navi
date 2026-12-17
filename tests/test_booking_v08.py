from datetime import date, datetime

from src.booking import JST, booking_status
from src.pipeline import messages


def test_booking_time_boundaries():
    e = {'booking_start': '2026-12-16', 'booking_end': '2026-12-16',
         'booking_start_time': '10:00', 'booking_end_time': '17:00'}
    assert booking_status(e, datetime(2026, 12, 16, 9, 59, tzinfo=JST)) == 'upcoming'
    assert booking_status(e, datetime(2026, 12, 16, 10, tzinfo=JST)) == 'open'
    assert booking_status(e, datetime(2026, 12, 16, 17, tzinfo=JST)) == 'ended'


def test_booking_card():
    e = {'title': '正式名称', 'display_title': '工作', 'summary': '親子工作',
         'source_url': 'https://example.com', 'start': '2027-01-10', 'end': '2027-01-10',
         'booking_start': '2026-12-21', 'booking_start_time': '10:00', 'status': 'upcoming',
         'booking_method': 'lottery', 'time_slots': [{'start': '13:00', 'end': '14:00'}]}
    card = messages([e], date(2026, 12, 16))[1]['contents']['contents'][0]
    assert '10:00' in card['header']['contents'][1]['text']
    assert any(t['text'] == '工作' for t in card['body']['contents'])
    assert any('13:00' in t['text'] for t in card['body']['contents'])
    assert e['title'] == '正式名称'
