from datetime import date

from src.discovery import ranked_links, save_attempt
from src.navi import connect
from src.v1 import planned_queries


def test_rank():
    html = '<div><a href="/old">ポイント還元</a></div><div>12/19 <a href="/new">親子工作</a></div>'
    assert ranked_links(html, {'url':'https://example.org/'}, date(2026,12,17), lambda u,s: True)[0].endswith('/new')


def test_attempt(tmp_path):
    with connect(tmp_path/'db') as db:
        save_attempt(db, 'https://example.org/', 'text')
        assert db.execute('SELECT body FROM page_attempts').fetchone()[0] == 'text'


def test_queries():
    q = planned_queries(date(2026,12,20), 10)
    assert '2026-12-26' in q[0]
    assert any('現在予約受付中' in x for x in q)
