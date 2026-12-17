from src.efficiency import batches, correct_dates


def test_year_and_waitlist():
    e = correct_dates({'booking_start': '2026-01-05', 'booking_end': '2026-01-19', 'booking_note': 'キャンセル待ち', 'field_evidence': {'booking_start': 'R9.1/5'}})
    assert e['booking_start'] == '2027-01-05'
    assert e['booking_end'] is None


def test_batch_bounds():
    rows = [{'site': str(i % 2), 'score': i, 'body': 'a' * 1000} for i in range(9)]
    result = list(batches(rows))
    assert [len(b) for b in result] == [4, 4, 1]
