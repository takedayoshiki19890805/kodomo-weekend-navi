from src.audit import candidates


def test_audit_candidates_without_pattern():
    source = {'url': 'https://example.org/', 'detail_pattern': ''}
    rows = candidates('<a href="/event/a">親子工作</a><a href="/coupon">クーポン</a><a href="https://other.org/">イベント</a>', source)
    assert len(rows) == 2
    assert rows[0]['url'] == 'https://example.org/event/a'
    assert rows[1]['score'] < 0


def test_audit_saves_without_ai(tmp_path, monkeypatch):
    from src import audit
    from src.navi import connect

    class Response:
        status_code = 404
        text = ''

    monkeypatch.setattr(audit.requests, 'get', lambda *a, **k: Response())
    monkeypatch.setattr(audit, 'fetch', lambda url, robots: b'<a href="/event/a">event</a>')
    source = {'id': 'x', 'name': 'x', 'url': 'https://example.org/', 'detail_pattern': '/event/.*'}
    with connect(tmp_path / 'test.sqlite3') as db:
        rows = audit.audit(db, [source], tmp_path, 1)
        assert len(rows[0]['pages']) == 2
        assert db.execute('SELECT COUNT(*) FROM page_attempts').fetchone()[0] == 2
    assert (tmp_path / 'audit-report.json').exists()
