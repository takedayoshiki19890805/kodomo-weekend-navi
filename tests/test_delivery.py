from datetime import date
from unittest.mock import patch

import pytest

from src.delivery import payload, send


@pytest.fixture
def events():
    return [{'title': 'test', 'start': '2026-12-19', 'status': 'not_required', 'source_url': 'https://example.com/'}]


def test_payload(events):
    data = payload(events, date(2026, 12, 17), 'Utest')
    assert data['to'] == 'Utest'
    assert len(data['messages']) == 2
    assert data['messages'][1]['contents']['type'] == 'carousel'


@pytest.mark.parametrize('recipient', ['', 'bad'])
def test_recipient(events, recipient):
    with pytest.raises(ValueError):
        payload(events, date.today(), recipient)


def test_empty():
    with pytest.raises(ValueError):
        payload([], date.today(), 'Utest')


def test_validate(events):
    data = payload(events, date.today(), 'Utest')
    with patch('src.delivery.requests.post') as post:
        post.return_value.status_code = 200
        assert send(data, 'test') == 200
        assert post.call_args.args[0].endswith('/validate/push')
        assert 'to' not in post.call_args.kwargs['json']


def test_send(events):
    data = payload(events, date.today(), 'Utest')
    with patch('src.delivery.requests.post') as post:
        post.return_value.status_code = 200
        assert send(data, 'test', validate_only=False) == 200
        assert post.call_args.kwargs['json'] == data


def test_no_token():
    with pytest.raises(ValueError):
        send({}, '')
