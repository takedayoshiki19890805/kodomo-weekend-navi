from datetime import date

from src.run import plan


def test_plan_prioritizes_missing_cities():
    queries = plan(date(2026, 12, 16), [{'city': '吹田市'}])
    assert '摂津市' in queries[4]
    assert '吹田市' in queries[-1]
    assert '2026-12-19' in queries[0]
