import pytest

from src.live import verified_events

URL = 'https://example.com/event'


def test_exact_evidence():
    raw = {'title': '工作', 'evidence': '工作教室', 'start': '2026-12-19'}
    assert len(verified_events([raw, raw], '工作教室', URL)) == 1


@pytest.mark.parametrize('evidence', [None, '', 'not present'])
def test_missing_evidence(evidence):
    with pytest.raises(ValueError):
        verified_events([{'title': '工作', 'evidence': evidence}], '工作教室', URL)


def test_empty():
    assert verified_events([], 'text', URL) == []
