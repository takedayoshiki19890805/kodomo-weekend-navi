import pytest

from src.integrated import chunks
from src.review import inventory


def test_chunks_cover_text_with_overlap():
    body = 'a' * 12000 + 'b' * 1000
    parts = chunks(body)
    assert len(parts) == 2
    assert parts[0][-1000:] == parts[1][:1000]
    assert parts[0] + parts[1][1000:] == body


def test_empty_chunks():
    with pytest.raises(ValueError):
        chunks(' ')


def test_review_does_not_approve():
    assert inventory([{'approved': False}], [])['approved_count'] == 0
