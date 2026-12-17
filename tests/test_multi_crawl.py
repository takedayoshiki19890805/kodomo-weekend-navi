from src.multi_crawl import deduplicate, discover, run
from src.navi import connect


def test_discover():
    source = {'url': 'https://example.org/', 'detail_pattern': r'/event/\d+/'}
    html = '<a href="/event/1/">a</a><a href="https://other.org/event/2/">b</a><a href="/event/1/">c</a>'
    assert discover(html, source) == ['https://example.org/event/1/']


def test_deduplicate():
    a = {'id': 'a', 'title': 'test', 'city': 'city', 'venue': 'venue', 'start': '2026-12-19',
         'end': '2026-12-20', 'source_url': 'https://example.org/a'}
    b = dict(a, id='b', source_url='https://example.org/b')
    assert len(deduplicate([a, b])) == 1
    assert len(deduplicate([a, dict(b, booking_end='2026-12-18')])) == 2
    assert len(deduplicate([a, dict(b, venue=None)])) == 2


def test_site_failure_isolated(monkeypatch):
    def fail(*args, **kwargs):
        raise ValueError('offline')
    monkeypatch.setattr('src.multi_crawl.requests.get', fail)
    sites = [{'name': name, 'url': 'https://example.org/'} for name in ('a', 'b')]
    with connect(':memory:') as db:
        events, report = run(db, sites, False, None, 'test', 1, 1, 1)
    assert not events
    assert len(report) == 2
    assert all(row['errors'] for row in report)
