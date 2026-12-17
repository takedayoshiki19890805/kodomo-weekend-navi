import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from src.navi import connect
from src.simple_pilot import (
    EVENT,
    EXTRACT_SCHEMA,
    api_json,
    canonical,
    execute,
    init,
    pack,
    select_candidates,
)
from src.v1 import JST

NOW = datetime(2026, 12, 17, 7, tzinfo=JST)
URL = 'https://www.city.suita.osaka.jp/event/test.html'
REGISTRY = [{'id': 'suita', 'url': URL, 'approved': True, 'approved_urls': [URL]}]


def record(**changes):
    e = {}
    for k, schema in EVENT['properties'].items():
        if isinstance(schema['type'], list):
            e[k] = None
        elif schema['type'] == 'array':
            e[k] = []
        elif 'enum' in schema:
            e[k] = 'unknown'
        else:
            e[k] = ''
    e.update(title='親子工作', city='吹田市', start='2027-01-05', end='2027-01-05',
             booking_start='2026-12-21', booking_end='2026-12-25',
             audience_type='family', reservation_type='advance', age='3歳以上',
             schedule_type='selected', event_dates=['2027-01-05'])
    e.update(changes)
    return e


def args(**kwargs):
    values = {'personal_pilot': True, 'url': [URL], 'max_pages': 8,
              'max_extract_calls': 3, 'max_verify_calls': 4, 'run_limit_yen': 60,
              'fresh_extract': False, 'force': False}
    values.update(kwargs)
    return SimpleNamespace(**values)


def database(tmp_path):
    db = connect(tmp_path/'crawl.sqlite3')
    db.execute('CREATE TABLE page_attempts(url TEXT PRIMARY KEY, body TEXT NOT NULL)')
    db.execute('INSERT INTO page_attempts VALUES (?,?)', (URL, '親子工作\n令和9年1月5日\n申込期間12月21日〜25日'))
    db.commit()
    return db


def fake_ai(calls, *, decision='corrected', updated=None):
    def ask(db, meter, key, model, prompt, data, schema, kind):
        calls.append((kind, data))
        assert meter.reserve(kind, 12)
        meter.settle({'input_tokens': 1000, 'output_tokens': 1000})
        if kind == 'simple_extract':
            return {'completed_sources': [0], 'events': [{'source_index': 0, **record()}]}
        return {'checks': [{'candidate_index': 0, 'decision': decision, 'event': updated or record(booking_end='2026-12-24'), 'reason': '確認'}]}
    return ask


def test_simple_normalization_without_evidence():
    e = canonical(record(venue=None, price=None), URL, NOW)
    assert e['booking_start'] == '2026-12-21'
    assert e['booking_end'] == '2026-12-25'
    assert e['venue'] is None
    assert e['quality_state'] == 'candidate'
    assert 'field_evidence' not in e
    assert len(select_candidates([e], NOW.date())) == 1


def test_bad_optional_dates_do_not_discard_event():
    e = canonical(record(booking_end='2026-12-99'), URL, NOW)
    assert e['booking_end'] is None
    assert e['title'] == '親子工作'
    assert e['format_issues']


def test_pack_multiple_sources():
    rows = [{'body': 'a'*1000} for _ in range(8)]
    assert [len(b) for b in pack(rows)] == [4, 4]


def test_extract_verify_correct_database_and_preview(tmp_path):
    db = database(tmp_path)
    calls = []
    fetched = []

    def fresh(url, registry, pilot):
        fetched.append(url)
        return '親子工作\n令和9年1月5日\n申込期間12月21日〜24日'

    result = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW, ask=fake_ai(calls), fetch_text=fresh)
    assert result['calls'] == {'extract': 1, 'verify': 1}
    assert fetched == [URL]
    assert calls[1][1]['latest_text'].endswith('24日')
    assert result['coverage']['groups']['booking_start'] == 1
    assert result['coverage']['groups']['booking_end'] == 1
    assert result['deliverable_events'][0]['booking_end'] == '2026-12-24'
    assert result['before_verification'][0]['booking_end'] == '2026-12-25'
    assert json.loads(db.execute('SELECT payload FROM simple_events').fetchone()[0])['booking_end'] == '2026-12-24'
    assert db.execute('SELECT COUNT(*) FROM events').fetchone()[0] == 0
    assert not result['scheduled_ready']
    assert (tmp_path/'simple-preview.json').exists()
    assert not (tmp_path/'v1-preview.json').exists()
    # Same source hash: no paid extraction on the next run, but verify again.
    again = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW, ask=fake_ai(calls), fetch_text=fresh)
    assert again['calls'] == {'extract': 0, 'verify': 1}


def test_uncertain_is_not_delivered(tmp_path):
    db = database(tmp_path)
    result = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW,
                     ask=fake_ai([], decision='uncertain'), fetch_text=lambda *_: '原文')
    assert result['inventory_count'] == 1
    assert result['deliverable_count'] == 0
    assert len(result['messages']) == 1


def test_live_fetch_failure_no_paid_verification(tmp_path):
    db = database(tmp_path)

    def fail(*_):
        raise ValueError('HTTP 404')

    result = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW, ask=fake_ai([]), fetch_text=fail)
    assert result['calls'] == {'extract': 1, 'verify': 0}
    assert result['deliverable_count'] == 0
    assert result['verification'][0]['status'] == 'fetch_failed'


def test_correction_can_remove_from_booking_group(tmp_path):
    db = database(tmp_path)
    result = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW,
                     ask=fake_ai([], updated=record(booking_start='2027-01-01', booking_end='2027-01-04')),
                     fetch_text=lambda *_: '原文')
    assert result['verified_count'] == 1
    assert result['deliverable_count'] == 0


def test_budget_blocks_paid_calls(tmp_path):
    db = database(tmp_path)
    init(db)
    db.execute('CREATE TABLE meter_base(month TEXT PRIMARY KEY, yen REAL)')
    db.execute('INSERT INTO meter_base VALUES (?,?)', ('2026-12', 795))
    db.commit()
    calls = []
    result = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW, ask=fake_ai(calls), fetch_text=lambda *_: '原文')
    assert not calls
    assert result['deliverable_count'] == 0


def test_api_request_uses_schema_and_settles(monkeypatch, tmp_path):
    from src.meter import Meter
    db = database(tmp_path)
    meter = Meter(db, '2026-12', 800)
    payload = {'completed_sources': [0], 'events': [{'source_index': 0, **record()}]}

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {'status': 'completed', 'usage': {'input_tokens': 100, 'output_tokens': 100},
                    'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': json.dumps(payload)}]}]}

    def post(url, **kw):
        assert url.endswith('/responses')
        assert kw['json']['store'] is False
        assert kw['json']['text']['format']['strict'] is True
        return Response()

    monkeypatch.setattr('src.simple_pilot.requests.post', post)
    assert api_json(db, meter, 'test', 'gpt-5.4-mini', 'prompt', {}, EXTRACT_SCHEMA, 'simple_extract') == payload
    assert 0 < meter.reserved < 12


@pytest.mark.parametrize('status', ['cancelled', 'full', 'ended'])
def test_closed_event_excluded(status):
    e = canonical(record(status=status), URL, NOW)
    assert not select_candidates([e], NOW.date())


def test_incomplete_extraction_not_retried(tmp_path):
    db = database(tmp_path)
    calls = []

    def incomplete(*params):
        calls.append(params[-1])
        return {'completed_sources': [], 'events': []}

    result = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW,
                     ask=incomplete, fetch_text=lambda *_: '原文')
    assert calls == ['simple_extract']
    assert result['extraction'][0]['status'] == 'failed'
    assert result['deliverable_count'] == 0


def test_no_stale_delivery_after_failed_recheck(tmp_path):
    db = database(tmp_path)
    first = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW,
                    ask=fake_ai([]), fetch_text=lambda *_: '原文')
    assert first['deliverable_count'] == 1

    def fail(*_):
        raise ValueError('site unavailable')

    second = execute(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW,
                     ask=fake_ai([]), fetch_text=fail)
    assert second['calls'] == {'extract': 0, 'verify': 0}
    assert second['deliverable_count'] == 0
    assert json.loads((tmp_path/'simple-preview.json').read_text())['deliverable_events'] == []


def test_unknown_text_and_daily_schedule_compact():
    e = canonical(record(age='unknown', schedule_type='daily', event_dates=['2027-01-05']), URL, NOW)
    assert e['age'] is None
    assert e['event_dates'] == []


def test_dense_calendar_isolated_from_detail_pages():
    rows = [{'url': URL, 'body': 'a'*1000},
            {'url': 'https://www.city.suita.osaka.jp/calendar/', 'body': 'b'*1000},
            {'url': URL, 'body': 'c'*11000},
            {'url': URL, 'body': 'd'*1000}]
    assert [len(batch) for batch in pack(rows)] == [1, 1, 1, 1]


def test_onsite_registration_not_in_open_booking_group():
    from src.navi import classify
    from src.pipeline import bubble
    e = canonical(record(start='2026-12-19', end='2026-12-19', event_dates=['2026-12-19'],
                         booking_start=None, booking_end=None, reservation_type='none',
                         booking_method='first_come', status='not_required', booking_note='当日受付'), URL, NOW)
    groups = classify([e], NOW.date())
    assert groups['weekend'] == [e]
    assert not groups['open']
    assert '事前予約不要（当日受付）' in json.dumps(bubble(e, 'weekend'), ensure_ascii=False)


def test_incomplete_api_reports_reason_and_usage(monkeypatch, tmp_path):
    from src.meter import Meter
    db = database(tmp_path)
    meter = Meter(db, '2026-12', 800)

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {'status': 'incomplete', 'incomplete_details': {'reason': 'max_output_tokens'},
                    'usage': {'input_tokens': 100, 'output_tokens': 12000}}

    def post(url, **kw):
        assert kw['json']['max_output_tokens'] == 12000
        return Response()

    monkeypatch.setattr('src.simple_pilot.requests.post', post)
    with pytest.raises(ValueError, match='reason=max_output_tokens, output_tokens=12000'):
        api_json(db, meter, 'test', 'gpt-5.4-mini', 'prompt', {}, EXTRACT_SCHEMA, 'simple_extract')
    assert meter.reserved > 0


def test_failed_batch_does_not_block_next_batch_and_inventory_accumulates(tmp_path):
    db = database(tmp_path)
    calendar = 'https://www.city.suita.osaka.jp/calendar/'
    other = 'https://www.city.suita.osaka.jp/event/other.html'
    db.executemany('INSERT INTO page_attempts VALUES (?,?)', [(calendar, 'カレンダー'), (other, '親子工作')])
    db.commit()
    registry = [{**REGISTRY[0], 'approved_urls': [URL, calendar, other]}]
    first = execute(db, tmp_path, registry, args(), 'test', 'gpt-5.4-mini', NOW,
                    ask=fake_ai([]), fetch_text=lambda *_: '原文')
    assert first['inventory_count'] == 1
    calls = []
    base_ask = fake_ai(calls)

    def ask(*params):
        if params[-1] == 'simple_extract' and params[5]['sources'][0]['url'] == calendar:
            raise ValueError('incomplete AI response: reason=max_output_tokens')
        return base_ask(*params)

    second = execute(db, tmp_path, registry, args(url=[calendar, other]), 'test', 'gpt-5.4-mini', NOW,
                     ask=ask, fetch_text=lambda *_: '原文')
    assert second['calls']['extract'] == 2
    assert second['extraction'][0]['status'] == 'failed'
    assert second['extraction'][1]['status'] == 'extracted'
    assert second['inventory_count'] == 2
    assert {e['source_url'] for e in second['events']} == {URL, other}


def test_calendar_detail_link_is_unique_and_same_host():
    from src.simple_pilot import detail_url
    calendar = 'https://www.city.suita.osaka.jp/calendar/'
    detail = 'https://www.city.suita.osaka.jp/event/123.html'
    e = canonical(record(title='親子工作（3歳以上）'), calendar, NOW)
    link = {'url': detail, 'label': '親子工作 (3歳以上)（公民館）'}
    report = {'sites': [{'links': [link, {**link, 'url': 'https://other.example/123.html'}]}]}
    assert detail_url(e, report, REGISTRY, True) == detail
    report['sites'][0]['links'].append({**link, 'url': 'https://www.city.suita.osaka.jp/event/456.html'})
    assert detail_url(e, report, REGISTRY, True) == calendar


def test_collect_only_prioritizes_missing_calendar_detail(tmp_path):
    from src.simple_pilot import queue, store_page
    db = database(tmp_path)
    init(db)
    calendar = 'https://www.city.suita.osaka.jp/calendar/'
    detail = 'https://www.city.suita.osaka.jp/event/123.html'
    e = canonical(record(booking_start=None, booking_end=None, status='unknown'), calendar, NOW)
    store_page(db, calendar, 'old', [e], NOW)
    (tmp_path/'audit-report.json').write_text(json.dumps({'sites': [{'site': 'suita', 'links': [
        {'url': detail, 'label': '親子工作', 'score': 1}], 'pages': []}]}))
    assert queue(db, tmp_path, REGISTRY, True, NOW, [])[0]['url'] == detail
    calls = []
    result = execute(db, tmp_path, REGISTRY, args(url=[], max_pages=1, max_verify_calls=0), 'test', 'gpt-5.4-mini', NOW,
                     ask=fake_ai(calls), fetch_text=lambda *_: '詳細本文')
    assert result['calls'] == {'extract': 1, 'verify': 0}
    assert result['phase'] == 'collect_only'
    assert result['inventory_count'] == 2
    assert result['deliverable_count'] == 0
    assert result['extraction'][0]['url'] == detail


def test_verify_only_uses_calendar_detail_and_updates_source(tmp_path):
    from src.simple_pilot import store_page
    db = database(tmp_path)
    init(db)
    calendar = 'https://www.city.suita.osaka.jp/calendar/'
    detail = 'https://www.city.suita.osaka.jp/event/123.html'
    e = canonical(record(), calendar, NOW)
    store_page(db, calendar, 'old', [e], NOW)
    (tmp_path/'audit-report.json').write_text(json.dumps({'sites': [{'site': 'suita', 'links': [
        {'url': detail, 'label': '親子工作', 'score': 1}], 'pages': []}]}))
    fetched = []

    def fresh(url, *_):
        fetched.append(url)
        return '詳細本文'

    result = execute(db, tmp_path, REGISTRY, args(max_extract_calls=0), 'test', 'gpt-5.4-mini', NOW,
                     ask=fake_ai([]), fetch_text=fresh)
    assert result['phase'] == 'verify_only'
    assert result['calls'] == {'extract': 0, 'verify': 1}
    assert fetched == [detail]
    assert result['deliverable_events'][0]['source_url'] == detail
    assert result['deliverable_events'][0]['source_urls'] == [detail, calendar]


def test_calendar_without_booking_details_not_verified(tmp_path):
    from src.simple_pilot import store_page
    db = database(tmp_path)
    init(db)
    calendar = 'https://www.city.suita.osaka.jp/calendar/'
    raw = record(start='2026-12-19', end='2026-12-19', event_dates=['2026-12-19'],
                 booking_start=None, booking_end=None, reservation_type='unknown', status='open')
    store_page(db, calendar, 'old', [canonical(raw, calendar, NOW)], NOW)
    result = execute(db, tmp_path, REGISTRY, args(max_extract_calls=0), 'test', 'gpt-5.4-mini', NOW,
                     ask=fake_ai([], updated=raw), fetch_text=lambda *_: 'カレンダー')
    assert result['verification'][0]['status'] == 'detail_required'
    assert result['deliverable_count'] == 0
