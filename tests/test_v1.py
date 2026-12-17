from datetime import date, datetime

from src import v1
from src.navi import connect


def test_integrated(tmp_path, monkeypatch):
    today = date(2026, 12, 16)
    def event(i, url):
        return {'id': str(i), 'title': '親子工作'+str(i), 'city': '吹田市', 'venue': '会場', 'start': '2026-12-19', 'end': '2026-12-19', 'age': '3歳', 'status': 'not_required', 'reservation_type': 'none', 'source_url': url}
    url = 'https://www.city.suita.osaka.jp/event/123.html'
    monkeypatch.setattr(v1, 'collect_open', lambda *a: ([event(1, v1.CATALOG)], {'accepted': 1}))
    monkeypatch.setattr(v1, 'run', lambda *a, **k: ([], []))
    monkeypatch.setattr(v1, 'search', lambda q, *a: {'query': q, 'tool_calls': 1, 'candidates': [{'url': url}]})
    monkeypatch.setattr(v1, 'collect', lambda db, candidates, registry, *a, **k: ([event(2, url)] if candidates else [], [{'url': c['url']} for c in candidates]))
    with connect(tmp_path/'db.sqlite3') as db:
        result = v1.collect_all(db, today, [], 'test', 'test', pilot=True, max_queries=1, folder=tmp_path)
    assert len(result['events']) == 2
    assert result['coverage']['groups']['weekend'] == 2
    assert 'CC BY' in result['messages'][0]['text']
    result['created_at'] = '2026-12-16T12:00:00+09:00'
    monkeypatch.setenv('LINE_USER_ID', 'Utest')
    monkeypatch.setenv('LINE_CHANNEL_ACCESS_TOKEN', 'test')
    calls = []
    monkeypatch.setattr(v1, 'send', lambda *a, **k: calls.append(k) or 200)
    v1.deliver_snapshot(result, datetime(2026, 12, 17, 7, tzinfo=v1.JST), tmp_path, push=True, scheduled=True)
    assert len(calls) == 2


def test_unknown_host_not_approved():
    assert not v1.dynamic_registry([{'url': 'https://example.org/event'}], [], True)
