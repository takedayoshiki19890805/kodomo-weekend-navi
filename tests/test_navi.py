from datetime import date

from src.navi import classify, connect, store_snapshot


def test_snapshot():
    db = connect(':memory:')
    assert store_snapshot(db,'https://example.com','a') == 'changed'
    assert store_snapshot(db,'https://example.com','a') == 'unchanged'
    assert store_snapshot(db,'https://example.com','b') == 'changed'


def test_classify():
    e = {'start':'2026-12-19','booking_start':'2026-12-21','booking_end':'2026-12-27'}
    r = classify([e],date(2026,12,17))
    assert r['weekend'] == [e]
    assert r['booking_start'] == [e]
    assert r['booking_end'] == [e]
    assert not r['open']


def test_closed():
    assert not classify([{'status':'full','start':'2026-12-19'}],date(2026,12,17))['weekend']
