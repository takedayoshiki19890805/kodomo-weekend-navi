import json
from datetime import date

from src.history import scores
from src.run import plan


def test_history_prioritizes_yield_only_with_equal_coverage(tmp_path):
    path = tmp_path / 'history.jsonl'
    path.write_text(json.dumps({'date': '2026-12-10', 'query': '池田市 old',
                                'verified_events': 4, 'tool_calls': 2}) + '\ninvalid\n')
    today = date(2026, 12, 16)
    history = scores(path, today)
    assert history == {'池田市': 2}
    assert plan(today, [], history)[4].startswith('池田市')
    assert plan(today, [{'city': '池田市'}], history)[-1].startswith('池田市')


def test_sunday_targets_next_weekend():
    assert '2026-12-26' in plan(date(2026, 12, 20), [])[0]
