from src.source_inspect import candidate_links


def test_candidate_links():
    html = '<a href="/event/1">event</a><a href="https://other.org/a">outside</a>'
    assert candidate_links(html, 'https://example.org/') == {'https://example.org/event/1': 'event'}
