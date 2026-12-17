from src.discovery import relevance
from src.dynamic_audit import evaluate


def test_child_priority():
    assert relevance('いばらき冬あそび') > relevance('古文書教室講座')
    assert relevance('親子工作') > relevance('シニア英語講座')


def test_dynamic_audit():
    snapshot = {'search': [{'query': 'q', 'tool_calls': 2, 'candidates': [{'url': 'https://example.org/event'}]}], 'extraction': []}
    result = evaluate(snapshot, [])
    assert result['unique_candidates'] == 1
    assert result['review_domains'] == {'example.org': 1}
