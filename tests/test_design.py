from datetime import date, timedelta

import pytest

from src.delivery import payload
from src.demo import demo_events
from src.pipeline import COLORS, LIMITS


@pytest.mark.parametrize('offset', range(7))
def test_demo_every_weekday(offset):
    today = date(2026, 12, 14) + timedelta(days=offset)
    result = payload(demo_events(today), today, 'Utest')['messages']
    assert len(result) == 5
    for message, group in zip(result[1:], LIMITS, strict=True):
        cards = message['contents']['contents']
        assert 1 <= len(cards) <= (10 if group == "urgent" else LIMITS[group])
        assert all(c['header']['backgroundColor'] == COLORS[group] for c in cards)
        assert all('架空' in c['body']['contents'][0]['text'] for c in cards)
    assert all(len(m['contents']['contents']) >= 3 for m in result[1:4])


def test_compact_cards():
    today = date(2026, 12, 17)
    result = payload(demo_events(today), today, 'Utest')['messages']
    for message in result[1:]:
        for card in message['contents']['contents']:
            assert card['size'] == 'micro'
            assert card['body']['paddingAll'] == '8px'
            assert card['footer']['contents'][0]['action']['type'] == 'uri'
    assert not any(t['text'].startswith('開催：') for t in result[1]['contents']['contents'][0]['body']['contents'])
