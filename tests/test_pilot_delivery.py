from datetime import date

from src.pilot_delivery import prepare


def event(**kw):
    return dict({'title': '親', 'source_url': 'https://www.expo70-park.jp/event/123/',
                 'start': '2026-12-19', 'end': '2026-12-20', 'status': 'unknown',
                 'schedule_type': 'daily', 'reservation_type': 'none'}, **kw)


def test_group_and_age():
    parent = event()
    child = event(title='子', parent_title='親')
    ticket = event(title='整理券', parent_title='親', reservation_type='ticket')
    assert [e['title'] for e in prepare([parent, child, ticket, event(age='高校生')], date(2026, 12, 16))] == ['親', '整理券']


def test_ambiguous_range():
    e = event(start='2026-12-11', end='2026-12-30', schedule_type='selected',
              event_dates=['2026-12-11', '2026-12-30'])
    assert prepare([e], date(2026, 12, 16))[0]['schedule_type'] == 'unknown'
