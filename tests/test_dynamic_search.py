from datetime import date

from src.dynamic_search import citations, queries


def test_queries_cross_year():
    assert '2027-01-02' in queries(date(2026, 12, 30))[0]


def test_citations_only():
    a = {'type': 'url_citation', 'url': 'https://example.org/event'}
    result = {'output': [{'content': [{'annotations': [a, a, {'url': 'https://other.org'}]}]}]}
    assert len(citations(result)) == 1
    assert citations(result)[0]['status'] == 'review_required'


def test_region_groups():
    planned = queries(date(2026, 12, 16))
    assert len(planned) == 6
    assert '豊能町 能勢町' in planned[3]
    assert '民間企業' in planned[4]


def test_merge_tracking_and_pdf():
    from src.dynamic_search import merge_candidates

    reports = [
        {'query': 'a', 'candidates': [{'url': 'https://example.org/a.pdf?utm_source=openai#page=1'}]},
        {'query': 'b', 'candidates': [{'url': 'https://example.org/a.pdf#page=2'}]},
    ]
    merged = merge_candidates(reports)
    assert len(merged) == 1
    assert merged[0]['kind'] == 'pdf'
    assert merged[0]['queries'] == ['a', 'b']
