import json
from datetime import date, datetime
from types import SimpleNamespace

from src.booking import booking_status
from src.extraction_cache import fingerprint
from src.live import Extraction, verified_events
from src.meter import Meter
from src.navi import classify, connect
from src.open_import import resolve_city
from src.operations import checked, freshness, unverified
from src.pipeline import messages, replace_events
from src.quality import relevant
from src.quality_v109 import clean_events, gap_query
from src.schedule import eligible
from src.strategy import dynamic_queue, merge_queue
from src.unified import paid_run, run_cached
from src.v1 import JST, dynamic_registry

TODAY = date(2026, 12, 17)
URL = 'https://www.city.suita.osaka.jp/event/a.html'


def event(**kw):
    return {'id': 'e', 'title': '親子工作', 'city': '吹田市', 'venue': '会場',
            'start': '2027-01-03', 'end': '2027-01-03', 'source_url': URL,
            'status': 'open', **kw}


def test_open_without_end():
    assert booking_status(event(booking_start='2026-12-01'), TODAY) == 'open'
    assert booking_status(event(status='unknown', booking_start='2026-12-01'), TODAY) == 'unknown'


def test_open_has_card_and_soon_has_card():
    soon = event(id='soon', status='upcoming', booking_start='2026-12-19')
    future = event(id='future', status='upcoming', booking_start='2026-12-21')
    result = messages([event(), soon, future], TODAY)
    assert len(result) == 3
    assert classify([soon], TODAY)['booking_soon'] == [soon]
    labels = [c['header']['contents'][0]['text'] for r in result[1:] for c in r['contents']['contents']]
    assert '予約受付中' in labels and '直近の予約開始' in labels and '来週の予約開始' in labels


def test_suitability():
    assert not eligible(event(age='１８歳以上'))
    assert not eligible(event(age='中学生以上'))
    assert eligible(event(age='5歳から小学生'))
    assert not relevant(event(title='ABC 新春！福袋プレゼント'))
    assert not relevant(event(title='元気の会 鳥飼東 将棋の日'))
    assert relevant(event(title='親子将棋体験'))


def test_booking_range_evidence():
    e = event(booking_start='2026-12-01', booking_end='2026-12-01',
              field_evidence={'booking_end': '令和8年12月1日（火曜日）から12月7日（月曜日）まで'})
    assert clean_events([e])[0]['booking_end'] == '2026-12-07'


def test_separate_booking_end_not_overwritten():
    e = event(booking_start='2026-12-03', booking_end='2026-12-25',
              booking_note='12月3日午前10時から12月25日まで',
              field_evidence={'booking_start': '12月3日午前10時から', 'booking_end': '12月25日まで'})
    assert clean_events([e])[0]['booking_end'] == '2026-12-25'


def test_no_overlap_session_dedup():
    a = event(event_times='10:00')
    b = event(id='b', event_times='14:00')
    assert len(clean_events([a, b])) == 2


def test_optional_evidence_no_false_claim():
    raw = event(evidence='親子工作', field_evidence={'title': '親子工作', 'price': '無料', 'booking_end': '不存在'}, price='無料', booking_end='2026-12-21')
    e = verified_events([raw], '親子工作', URL)[0]
    assert e['price'] is None and e['booking_end'] is None


def test_normalized_evidence():
    assert verified_events([{'title': '工作', 'evidence': '３歳 工作'}], '3歳\n工作', URL)


def test_scope_blocks_other_facility():
    registry = [{'url': 'https://mall.example/ibaraki/event/', 'scope': '/ibaraki/', 'city': '茨木市', 'approved': True}]
    accepted = dynamic_registry([{'url': 'https://mall.example/ibaraki/event/1'}], registry, True)
    assert len(accepted) == 2
    assert len(dynamic_registry([{'url': 'https://mall.example/tokyo/event/1'}], registry, True)) == 1


def test_csv_location():
    assert resolve_city({'場所名称': '万博記念公園'}) == '吹田市'
    assert resolve_city({'住所': '大阪府茨木市駅前3丁目'}) == '茨木市'
    assert not resolve_city({'所在地_市区町村': '堺市', '場所名称': '万博記念公園'})


def test_unverified_not_fresh():
    db = connect(':memory:')
    now = datetime.now(JST)
    checked(db, URL, now)
    unverified(db, URL, 'changed')
    assert freshness(db, [event()], now)[0]['freshness'] == 'unverified'
    checked(db, URL, now)
    assert freshness(db, [event()], now)[0]['freshness'] == 'fresh'


def test_empty_sources_confirmed_without_split(monkeypatch):
    db = connect(':memory:')
    calls = []
    def fake(*args):
        calls.append(args)
        return Extraction([], [0, 1]), {'input_tokens': 30, 'output_tokens': 10}
    monkeypatch.setattr('src.unified.extract_page', fake)
    rows = [{'url': f'https://example.org/{i}', 'body': 'test', 'site': 'a', 'score': 1} for i in range(2)]
    result = run_cached(db, rows, 'key', 'model', Meter(db, '2026-12', 100), 3)
    assert len(calls) == 1 and all(r['status'] == 'extracted' for r in result)


def test_successful_unchanged_page_free():
    db = connect(':memory:')
    replace_events(db, URL, fingerprint('text', 'model'), [event()])
    meter = Meter(db, '2026-12', 100)
    result = run_cached(db, [{'url': URL, 'body': 'text', 'site': 'a', 'score': 1}], 'key', 'model', meter, 1, refreshed=True)
    assert meter.reserved == 0 and result[0]['status'] == 'cached'


def test_adaptive_queue_and_query():
    url = 'https://example.org/event'
    queue = merge_queue([], [{'url': url, 'title': '親子工作', 'queries': ['a']}], TODAY)
    queue = merge_queue(queue, [{'url': url, 'queries': ['b']}], TODAY)
    assert queue[0]['queries'] == ['a', 'b']
    assert dynamic_queue(queue, TODAY, [], {url}) == []
    q = gap_query(TODAY, [], set())
    assert '2027年1月' in q and '予約受付開始' in q


def test_paid_run_immediate_extraction_and_cap(tmp_path, monkeypatch):
    db = connect(':memory:')
    calls = []
    def fake_search(q, *args):
        calls.append('search')
        return {'query': q, 'candidates': [{'url': URL}], 'usage': {'input_tokens': 100, 'output_tokens': 50}, 'tool_calls': 1}
    def fake_collect(db, queue, active, *args, **kwargs):
        calls.append('collect')
        assert active and kwargs['max_calls'] > 0
        replace_events(db, URL, 'digest', [event()])
        checked(db, URL)
        return [event()], [{'url': URL, 'status': 'extracted', 'calls': 1, 'events': 1}]
    monkeypatch.setattr('src.unified.search', fake_search)
    monkeypatch.setattr('src.unified.collect', fake_collect)
    args = SimpleNamespace(max_extractions=3, max_queries=2, personal_pilot=True)
    outcomes, searches, phases = paid_run(db, [], [], 'key', 'model', Meter(db, '2026-12', 100), args, TODAY, tmp_path, True)
    assert calls[:3] == ['search', 'collect', 'search']
    assert sum(p['calls'] for p in phases) <= args.max_extractions
    assert searches[0]['new_candidates'] == 1
    assert outcomes[0]['status'] == 'extracted'
    assert json.loads((tmp_path/'unified-candidates.json').read_text())[0]['url'] == URL


def test_main_snapshot_and_current_run_gate(tmp_path, monkeypatch):
    from datetime import timedelta

    from src.discovery import save_attempt
    from src.unified import execute_run
    from src.v1 import deliver_snapshot, write_json

    now = datetime.now(JST)
    # Pick a date guaranteed to produce a booking-opening card on any weekday.
    next_mon = now.date()-timedelta(days=now.weekday())+timedelta(days=7)
    text = f'吹田市 親子工作 {next_mon} 申込開始 開催 {next_mon+timedelta(days=14)}'
    registry = [{'id': 'suita', 'url': URL, 'name': '吹田市', 'city': '吹田市', 'approved': True}]
    def fake_audit(db, registry, folder, max_pages):
        save_attempt(db, URL, text)
        report = {'sites': [{'site':'suita','links':[], 'pages':[{'url':URL, 'status':'saved'}]}]}
        write_json(folder/'audit-report.json', report)
        return report
    monkeypatch.setattr('src.unified.audit', fake_audit)
    monkeypatch.setattr('src.unified.collect_open', lambda *a: ([], {}))
    def fake_extract(*args):
        from test_structure import booking, record
        event_date = str(next_mon+timedelta(days=14))
        e = booking(record(event_date, event_date), str(next_mon)+' 申込開始', str(next_mon), None)
        return [e], {'input_tokens':50,'output_tokens':50}
    monkeypatch.setattr('src.unified.extract_page', fake_extract)
    args = SimpleNamespace(allow_paid=True, allowance=800, baseline_yen=None, refresh_fixed=True,
                           max_fixed_pages=1, max_extractions=2, max_queries=0, personal_pilot=True)
    execute_run(args, 'key', 'model', now, registry, tmp_path)
    preview = json.loads((tmp_path/'v1-preview.json').read_text())
    assert preview['coverage']['groups']['booking_start'] == 1
    assert preview['release'] == '1.0.12'
    assert preview['scheduled_ready']
    assert json.loads((tmp_path/'unified-run.json').read_text())['status'] == 'completed'
    monkeypatch.setenv('LINE_USER_ID', 'Utest')
    monkeypatch.setenv('LINE_CHANNEL_ACCESS_TOKEN', 'test')
    monkeypatch.setattr('src.v1.send', lambda *a, **k: 200)
    deliver_snapshot(preview, datetime.now(JST), tmp_path)
