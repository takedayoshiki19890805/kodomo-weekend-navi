import json
from datetime import date, datetime

import pytest

from src.booking import JST, booking_status
from src.extraction_cache import fingerprint, matches
from src.live import extract_page, verified_events
from src.navi import classify, connect
from src.pipeline import replace_events
from src.structure import EVENT_SCHEMA, VERSION, booking_issues, delivery_quality

URL = 'https://example.org/event'


def record(event_date='2027-01-10', quote='2027年1月10日（日）', **kwargs):
    e = {}
    for k, schema in EVENT_SCHEMA['properties'].items():
        if isinstance(schema['type'], list):
            e[k] = None
        elif 'enum' in schema:
            e[k] = 'unknown' if 'unknown' in schema['enum'] else 'unspecified'
        elif schema['type'] == 'array':
            e[k] = []
        elif schema['type'] == 'object':
            e[k] = dict.fromkeys(schema['properties'])
        elif schema['type'] == 'integer':
            e[k] = 0
        else:
            e[k] = ''
    e.update(title='親子工作', evidence='親子工作', start=event_date, end=event_date,
             city='吹田市', audience_type='family', schedule_type='selected', event_dates=[event_date],
             _contract=VERSION)
    e['field_evidence'].update(title='親子工作', start=quote, end=quote, event_dates=quote,
                               city='吹田市', audience_type='親子工作')
    e.update(kwargs)
    return e


def body(e):
    return '\n'.join(dict.fromkeys(v for v in e['field_evidence'].values() if v))


def booking(e, quote, start, end):
    e.update(booking_start=start, booking_end=end, reservation_type='advance',
             booking_start_kind='fixed' if start else 'unspecified', booking_end_kind='fixed' if end else 'unspecified')
    e['field_evidence'].update(booking=quote, booking_start=quote if start else None,
                               booking_end=quote if end else None)
    return e


@pytest.mark.parametrize('quote,start,end,context', [
    ('募集期間:2026年12月1日～2026年12月25日', '2026-12-01', '2026-12-25', None),
    ('募集期間:令和8年12月21日（月）9時から25日（金）17時まで', '2026-12-21', '2026-12-25', None),
    ('募集期間:12/21〜12/25', '2026-12-21', '2026-12-25', '2026年12月号'),
    ('令和8年12月28日～令和9年1月5日 申込', '2026-12-28', '2027-01-05', None),
    ('募集期間:2026年12月28日～1月5日', '2026-12-28', '2027-01-05', None),
    ('2026年12月21日より受付', '2026-12-21', None, None),
    ('2026年12月25日必着', None, '2026-12-25', None),
    ('開催日の7日前から受付', '2027-01-03', None, None),
])
def test_normalized_dates(quote, start, end, context):
    e = booking(record(), quote, start, end)
    e['field_evidence']['date_context'] = context
    out = verified_events([e], body(e), URL)[0]
    assert (out['booking_start'], out['booking_end']) == (start, end)
    assert delivery_quality(out)


def test_missing_endpoint_rejected():
    e = booking(record(), '募集期間:2026年12月1日～2026年12月25日', '2026-12-01', None)
    assert booking_issues(e)
    with pytest.raises(ValueError, match='booking_end'):
        verified_events([e], body(e), URL)


def test_wrong_weekday_rejected():
    e = record(quote='2027年1月10日（木）')
    with pytest.raises(ValueError, match='weekday'):
        verified_events([e], body(e), URL)


def test_wrong_year_rejected():
    e = record(quote='令和8年1月10日')
    with pytest.raises(ValueError, match='date or weekday'):
        verified_events([e], body(e), URL)


def test_unknown_year_rejected():
    e = record(quote='1月10日')
    with pytest.raises(ValueError, match='year context'):
        verified_events([e], body(e), URL)


def test_source_evidence_must_exist():
    e = record()
    with pytest.raises(ValueError, match='evidence'):
        verified_events([e], '親子工作', URL)


def test_capacity_not_deadline():
    e = booking(record(), '2026年12月21日から定員に達するまで受付', '2026-12-21', None)
    e['booking_end_kind'] = 'capacity'
    assert verified_events([e], body(e), URL)[0]['booking_end'] is None


def test_open_not_inferred():
    e = booking(record(), '2026年12月1日より受付', '2026-12-01', None)
    e['status'] = 'open'
    e['field_evidence']['status'] = e['field_evidence']['booking']
    with pytest.raises(ValueError, match='availability'):
        verified_events([e], body(e), URL)


def test_canonical_db_and_classification():
    e = booking(record(), '募集期間:2026年12月21日～2026年12月25日', '2026-12-21', '2026-12-25')
    verified = verified_events([e], body(e), URL)[0]
    db = connect(':memory:')
    replace_events(db, URL, fingerprint(body(e), 'model'), [verified])
    stored = json.loads(db.execute('SELECT payload FROM events').fetchone()[0])
    assert stored['booking_end'] == '2026-12-25'
    groups = classify([stored], date(2026, 12, 17))
    assert groups['booking_start'] == groups['booking_end'] == [stored]
    assert matches(db, URL, body(e), 'model')
    assert not matches(db, URL, body(e)+'changed', 'model')
    assert not delivery_quality({'schema_version': 2})


def test_strict_api_contract(monkeypatch):
    e = record()
    e.pop('_contract')
    def post(*args, **kwargs):
        fmt = kwargs['json']['text']['format']
        assert fmt['strict'] and fmt['type'] == 'json_schema'
        class Response:
            def raise_for_status(self):
                pass
            def json(self):
                return {'status': 'completed', 'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps({'events': [e], 'completed_sources': [0]})}]}], 'usage': {}}
        return Response()
    monkeypatch.setattr('src.live.requests.post', post)
    raw, _ = extract_page(body(e), 'test')
    assert raw[0]['_contract'] == VERSION
    assert verified_events(raw, body(e), URL)[0]['quality_state'] == 'verified'


def test_24h_deadline():
    e = {'booking_start': '2026-12-01', 'booking_end': '2026-12-17', 'booking_end_time': '24:00'}
    assert booking_status(e, datetime(2026, 12, 17, 23, 59, tzinfo=JST)) == 'open'
    assert booking_status(e, datetime(2026, 12, 18, 0, 0, tzinfo=JST)) == 'ended'


def test_separate_booking_rounds_same_event_date():
    a = booking(record(), '募集期間:2026年12月1日～2026年12月10日', '2026-12-01', '2026-12-10')
    b = booking(record(), '募集期間:2026年12月21日～2026年12月25日', '2026-12-21', '2026-12-25')
    assert len(verified_events([a, b], body(a)+'\n'+body(b), URL)) == 2


def test_old_fingerprint_is_not_current():
    db = connect(':memory:')
    replace_events(db, URL, 'legacy-digest', [])
    assert not matches(db, URL, 'old text', 'model')


def test_benchmark_counts_missing_and_extra():
    from src.benchmark_structure import evaluate
    result = evaluate([{'title': 'A', 'start': '2027-01-10', 'booking_end': '2026-12-25'}, {'title': 'B', 'start': '2027-01-11'}],
                      [{'title': 'A', 'start': '2027-01-10', 'booking_end': None}, {'title': 'C'}])
    assert (result['matched'], result['field_correct'], result['field_total']) == (1, 1, 3)
    assert result['extra_titles'] == ['C']


def test_cached_reanalysis_feedback_and_no_false_refresh(monkeypatch):
    from src.meter import Meter
    from src.operations import checked, freshness
    from src.unified import run_cached
    e = booking(record(), '募集期間:2026年12月1日～2026年12月25日', '2026-12-01', '2026-12-25')
    invalid = {**e, 'booking_end': None, 'booking_end_kind': 'unspecified'}
    calls = []
    def fake(*args, **kwargs):
        calls.append(kwargs)
        return [invalid if len(calls) == 1 else e], {'input_tokens': 50, 'output_tokens': 50}
    monkeypatch.setattr('src.unified.extract_page', fake)
    db = connect(':memory:')
    stamp = datetime(2026, 12, 16, 12, tzinfo=JST)
    checked(db, URL, stamp)
    rows = [{'url': URL, 'body': body(e), 'site': 'a', 'score': 1}]
    result = run_cached(db, rows, 'test', 'model', Meter(db, '2026-12', 100), 2)
    assert result[0]['status'] == 'extracted'
    assert 'booking_end' in calls[1]['feedback']
    stored = json.loads(db.execute('SELECT payload FROM events').fetchone()[0])
    assert freshness(db, [stored], datetime(2026, 12, 17, 12, tzinfo=JST))[0]['last_checked'] == stamp.isoformat()
    assert stored['booking_end'] == '2026-12-25'


def test_failed_validation_keeps_previous_record(monkeypatch):
    from src.meter import Meter
    from src.unified import run_cached
    e = booking(record(), '募集期間:2026年12月1日～2026年12月25日', '2026-12-01', None)
    db = connect(':memory:')
    old = {'id': 'old', 'title': '旧データ', 'source_url': URL}
    replace_events(db, URL, 'old', [old])
    monkeypatch.setattr('src.unified.extract_page', lambda *a, **kw: ([e], {'input_tokens': 50, 'output_tokens': 50}))
    result = run_cached(db, [{'url': URL, 'body': body(e), 'site': 'a', 'score': 1}], 'test', 'model', Meter(db, '2026-12', 100), 1)
    assert result[0]['status'] == 'retry_required'
    assert json.loads(db.execute('SELECT payload FROM events').fetchone()[0]) == old
    assert not matches(db, URL, body(e), 'model')
