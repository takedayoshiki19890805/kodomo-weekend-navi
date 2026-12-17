from datetime import date

from src.open_import import convert, valid_date


def test_sentinel():
    assert valid_date('9999-12-31') is None


def test_location_and_schedule():
    row = {'イベント名': '工作', '場所名称': '会館', '開始日': '2026-12-19', '終了日': '2026-12-20', '対象者': '親子'}
    today = date(2026, 12, 16)
    assert convert(row, today)[0] is None
    row['所在地_市区町村'] = '吹田市'
    event, reason = convert(row, today)
    assert reason == 'accepted'
    assert event['schedule_type'] == 'unknown'
    assert event['booking_start'] is None
