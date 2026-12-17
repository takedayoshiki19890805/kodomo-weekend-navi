import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
import requests
from test_simple_pilot import NOW, record  # Existing schema fixture.

from src import simple_pilot, watch, weekly_v116
from src.navi import connect
from src.simple_pilot import canonical, store_page

HOST = 'https://www.city.suita.osaka.jp'
LIST = HOST+'/event/index.html'
A = HOST+'/event/a.html'
B = HOST+'/event/b.html'
C = HOST+'/event/c.html'
NEW_LIST = HOST+'/child/calendar.html'
REGISTRY = [{'url': LIST, 'name': '吹田市', 'id': 'suita', 'approved': True, 'approved_urls': [LIST]}]


def html(text):
    return ('<html><head><meta charset="utf-8"></head>'+text+'</html>').encode()


def listing(*entries):
    return html('<main><h1>イベント一覧</h1><ul>'+''.join(
        f'<li><a href="{url}">{label}</a></li>' for url, label in entries)+'</ul></main>')


def setup(tmp_path):
    db = connect(tmp_path/'crawl.sqlite3')
    simple_pilot.init(db)
    watch.init(db)
    watch.seed(db, REGISTRY)
    return db


def state(db, url):
    return db.execute('SELECT state FROM watch_pending WHERE url=?', (url,)).fetchone()[0]


def args(**kw):
    return SimpleNamespace(**({'command':'run', 'personal_pilot':True, 'max_fixed':40, 'max_queries':0,
                              'max_pages':12, 'max_extract_calls':4, 'max_verify_calls':4, 'run_limit_yen':60} | kw))


class MockFetcher:
    def __init__(self, content=None):
        self.content = content or {}
        self.log = []
        self.conditional = False

    def fetch(self, url, validators=None):
        self.log.append((url, validators))
        if validators and self.conditional:
            return None, {}
        if url not in self.content:
            raise ValueError('missing')
        return self.content[url], {'ETag':'"v1"'}


def test_etag_304_preserves_unprocessed_queue(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST: listing((A,'親子工作'), (B,'自然体験'))})
    outcomes, _ = watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    assert outcomes[0]['status'] == 'changed'
    assert state(db, A) == 'pending'
    watch.finish(db, [{'url': A, 'status': 'failed', 'error': 'incomplete'}, {'url': B, 'status': 'extracted'}])
    f.conditional = True
    outcomes, bodies = watch.scan(db, REGISTRY, True, NOW+timedelta(days=7), f.fetch, 10)
    assert outcomes[0]['status'] == 'not_modified'
    assert f.log[-1] == (LIST, {'If-None-Match':'"v1"'})
    assert not bodies
    assert state(db, A) == 'pending'
    assert state(db, B) == 'done'
    assert {r['url'] for r in watch.backlog(db, REGISTRY, True, bodies)} == {LIST,A}


def test_same_hash_without_validators_and_new_link(tmp_path):
    db = setup(tmp_path)
    content = listing((A,'親子工作'), (B,'自然体験'))

    def fetch(_url, validators):
        assert not validators
        return content, {}

    assert watch.scan_one(db, LIST, REGISTRY, True, NOW, fetch, {}) == 'changed'
    watch.finish(db, [{'url':u,'status':'extracted'} for u in (LIST,A,B)])
    # Only a different header (excluded from extraction) -> unchanged.
    content = content.replace(b'<main>', b'<header>tracking noise</header><main>')
    assert watch.scan_one(db, LIST, REGISTRY, True, NOW, fetch, {}) == 'same_hash'
    assert not watch.backlog(db, REGISTRY, True, {})
    # Listing text identical except one href, must discover the new detail.
    content = content.replace(B.encode(), C.encode())
    assert watch.scan_one(db, LIST, REGISTRY, True, NOW, fetch, {}) == 'changed'
    assert {r['url'] for r in watch.backlog(db, REGISTRY, True, {})} == {LIST,C}
    assert state(db, A) == 'done'


def test_changed_label_only_requeues_affected_detail(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST: listing((A,'親子工作'),(B,'自然体験'))})
    watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    watch.finish(db, [{'url':u,'status':'extracted'} for u in (LIST,A,B)])
    f.content[LIST] = listing((A,'親子工作 申込開始12月21日'),(B,'自然体験'))
    watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    assert state(db, A) == 'pending'
    assert state(db, B) == 'done'


def test_full_download_periodically_and_last_modified_fallback(tmp_path):
    db = setup(tmp_path)
    calls = []

    def fetch(_url, validators):
        calls.append(validators)
        return listing((A,'親子工作'), (B,'自然体験')), {'Last-Modified':'Sun, 13 Dec 2026 00:00:00 GMT'}

    watch.scan_one(db, LIST, REGISTRY, True, NOW, fetch, {})

    def unchanged(_url, validators):
        calls.append(validators)
        return None, {}

    watch.scan_one(db, LIST, REGISTRY, True, NOW+timedelta(days=7), unchanged, {})
    watch.scan_one(db, LIST, REGISTRY, True, NOW+timedelta(days=29), fetch, {})
    assert calls == [{}, {'If-Modified-Since':'Sun, 13 Dec 2026 00:00:00 GMT'}, {}]


def test_initial_migration_does_not_requeue_already_parsed_detail(tmp_path):
    db = setup(tmp_path)
    event = canonical(record(), A, NOW)
    store_page(db, A, 'old-digest', [event], NOW)
    f = MockFetcher({LIST: listing((A,'親子工作'))})
    watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    assert state(db, A) == 'done'
    assert db.execute('SELECT COUNT(*) FROM simple_events').fetchone()[0] == 1


def test_dynamic_sources_register_real_list_not_detail(tmp_path):
    db = setup(tmp_path)
    outside = 'https://unknown.example/events/'
    watch.ingest_hits(db, [{'url':A,'title':'親子工作'}, {'url':outside,'title':'イベント一覧'}], REGISTRY, True, NOW)
    assert state(db, A) == 'pending'
    assert not watch.known_listing(db, A)
    assert db.execute('SELECT state FROM watch_sources WHERE url=?', (outside,)).fetchone() == ('review_required',)
    page = html(f'<nav><a href="{NEW_LIST}">イベント一覧</a></nav><main>親子工作</main>')
    watch.detail_discovery(db, A, page, REGISTRY, True)
    assert watch.known_listing(db, NEW_LIST)
    assert db.execute('SELECT listing_url FROM watch_hits WHERE url=?', (A,)).fetchone() == (NEW_LIST,)
    f = MockFetcher({NEW_LIST: listing((A,'親子工作'),(B,'自然体験')), LIST: listing((A,'親子工作'))})
    watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    assert db.execute('SELECT state FROM watch_sources WHERE url=?', (NEW_LIST,)).fetchone() == ('active',)
    assert all(url != outside for url, _ in f.log)
    watch.finish(db, [{'url':A,'status':'extracted'}])
    watch.ingest_hits(db, [{'url':A+'?utm_source=x','title':'検索表記違い'}], REGISTRY, True, NOW)
    assert state(db, A) == 'done'
    assert db.execute('SELECT COUNT(*) FROM watch_hits WHERE url=?', (A,)).fetchone()[0] == 1


def test_false_listing_not_activated(tmp_path):
    db = setup(tmp_path)
    watch.ingest_hits(db, [{'url':NEW_LIST,'title':'イベント一覧'}], REGISTRY, True, NOW)
    f = MockFetcher({NEW_LIST: html('<main>単発イベントです</main>')})
    assert watch.scan_one(db, NEW_LIST, REGISTRY, True, NOW, f.fetch, {}) == 'review_required'
    assert not watch.known_listing(db, NEW_LIST)


def test_robots_and_conditional_headers():
    calls = []

    class Response:
        def __init__(self, code, data=b'', headers=None):
            self.status_code, self.data, self.headers = code, data, headers or {}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def iter_content(self, **_):
            yield self.data

    def get(url, **kw):
        calls.append((url, kw['headers']))
        if url.endswith('/robots.txt'):
            return Response(200,b'User-agent: *\nDisallow: /event/b.html\n')
        return Response(304, headers={'ETag':'"v1"'})

    f = watch.Fetcher(REGISTRY, True, get=get, sleep=lambda _: None)
    assert f.fetch(LIST, {'If-None-Match':'"v1"'})[0] is None
    assert calls[-1][1]['If-None-Match'] == '"v1"'
    with pytest.raises(ValueError, match=r'robots\.txt disallows'):
        f.fetch(B)
    with pytest.raises(ValueError, match='not approved'):
        f.fetch('https://unknown.example/event/')
    with pytest.raises(ValueError, match='HTTP 304'):
        f.fetch(A)
    assert sum(url.endswith('/robots.txt') for url,_ in calls) == 1


def test_failed_listing_keeps_prior_state(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST: listing((A,'親子工作'))})
    watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    before = db.execute('SELECT digest FROM watch_sources WHERE url=?', (LIST,)).fetchone()

    def fail(*_):
        raise requests.Timeout('timeout')

    assert watch.scan_one(db, LIST, REGISTRY, True, NOW, fail, {}).startswith('failed')
    assert db.execute('SELECT digest FROM watch_sources WHERE url=?', (LIST,)).fetchone() == before
    assert state(db, A) == 'pending'


def test_weekly_combined_two_runs_no_repeated_detail_extraction(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST: listing((A,'親子工作'),(B,'自然体験')),
                     A:html('<main>親子工作 予約受付12月21日から25日</main>'),
                     B:html('<main>自然体験 2027年2月10日</main>')})
    calls = []

    def ai(_db, meter, _key, _model, _prompt, data, _schema, kind):
        calls.append(kind)
        assert meter.reserve(kind, 12)
        meter.settle({'input_tokens':100,'output_tokens':100})
        if kind == 'simple_extract':
            events = []
            for source in data['sources']:
                if source['url'] in (LIST,A):
                    events.append({'source_index':source['source_index'], **record()})
                elif source['url'] == B:
                    events.append({'source_index':source['source_index'],
                                   **record(title='自然体験',start='2027-02-10',end='2027-02-10',
                                            event_dates=['2027-02-10'],booking_start=None,booking_end=None,
                                            status='unknown')})
            return {'events':events,'completed_sources':[s['source_index'] for s in data['sources']]}
        assert data['url'] == A
        return {'checks':[{'candidate_index':c['candidate_index'],'decision':'confirmed','event':record(),'reason':'OK'}
                          for c in data['candidates']]}

    first = weekly_v116.run(db, tmp_path, REGISTRY, args(), 'test', 'gpt-5.4-mini', NOW, fetcher=f, ask=ai)
    assert first['calls'] == {'extract':1,'verify':1}
    assert first['deliverable_count'] == 1
    assert first['pending_count'] == 0
    assert first['inventory_coverage']['groups']['booking_start'] == 1
    f.log.clear()
    f.conditional = True
    again = weekly_v116.run(db, tmp_path, REGISTRY, args(), 'test','gpt-5.4-mini',NOW, fetcher=f,ask=ai)
    assert again['calls'] == {'extract':0,'verify':1}
    assert again['fixed_outcomes'] == {'not_modified':1}
    assert f.log == [(LIST, {'If-None-Match':'"v1"'}), (A,None)]
    preview = json.loads((tmp_path/'simple-preview.json').read_text())
    assert preview['release'] == weekly_v116.RELEASE
    assert preview['deliverable_count'] == 1
    assert not preview['scheduled_ready']


def test_paid_search_shared_cap_and_registry(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST:listing((A,'親子工作'),(B,'自然体験'))})
    seen = []

    def search(query, *_):
        seen.append(query)
        return {'query':query,'status':'completed','usage':{'input_tokens':100,'output_tokens':100},
                'tool_calls':1,'candidates':[{'url':A,'title':'親子工作'}]}

    out = weekly_v116.run(db,tmp_path,REGISTRY,args(max_queries=2,max_extract_calls=0,max_verify_calls=0,run_limit_yen=30),
                          'test','gpt-5.4-mini',NOW,fetcher=f,search_fn=search)
    assert len(seen) == 1
    assert out['search_attempts'] == 1
    assert out['search'][-1]['status'] == 'budget_skipped'
    assert out['registry']['discoveries'][0]['url'] == A
    assert out['run_estimated_yen'] > 0
    assert '申込締切' in weekly_v116.query_plan(db, NOW, 1)[0]


def test_scan_command_no_paid_calls(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST:listing((A,'親子工作'))})

    def forbidden(*_):
        pytest.fail('free scan called AI')

    out = weekly_v116.run(db,tmp_path,REGISTRY,args(command='scan',max_queries=2),None,'gpt-5.4-mini',NOW,
                          fetcher=f,ask=forbidden,search_fn=forbidden)
    assert out['pending_count'] == 2
    assert out['run_estimated_yen'] == 0
    assert not (tmp_path/'simple-preview.json').exists()


def test_missing_historical_meter_baseline_blocks_all_paid_calls(tmp_path):
    db = setup(tmp_path)
    db.execute('CREATE TABLE budget_reservations(month TEXT)')
    db.execute('INSERT INTO budget_reservations VALUES (?)', (NOW.strftime('%Y-%m'),))
    db.commit()
    f = MockFetcher({LIST:listing((A,'親子工作'))})

    def forbidden(*_):
        pytest.fail('unknown historical budget called AI')

    out = weekly_v116.run(db,tmp_path,REGISTRY,args(max_queries=1),'test','gpt-5.4-mini',NOW,
                          fetcher=f,ask=forbidden,search_fn=forbidden)
    assert not out['monthly_baseline_known']
    assert out['reserved_yen'] is None
    assert out['calls'] == {'extract':0,'verify':0}
    assert out['pending_count'] == 2
    assert len(f.log) == 1


def test_pending_listing_after_304_gets_full_body_once(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST:listing((A,'親子工作')), A:html('<main>親子工作</main>')})
    weekly_v116.run(db,tmp_path,REGISTRY,args(command='scan'),None,'gpt-5.4-mini',NOW,fetcher=f)
    f.conditional = True
    f.log.clear()

    def ai(_db, meter, _key, _model, _prompt, data, _schema, kind):
        assert meter.reserve(kind, 12)
        meter.settle({'input_tokens':100,'output_tokens':100})
        return {'events':[], 'completed_sources':[s['source_index'] for s in data['sources']]}

    out = weekly_v116.run(db,tmp_path,REGISTRY,args(max_verify_calls=0),'test','gpt-5.4-mini',NOW,
                          fetcher=f,ask=ai)
    assert out['fixed_outcomes'] == {'not_modified':1}
    assert (LIST,None) in f.log
    assert out['pending_count'] == 0
    assert out['page_fetches'] == {'collection':2,'verification':0}


def test_migrate_previous_search_results_only_once(tmp_path):
    db = setup(tmp_path)
    path = tmp_path/'dynamic-candidates.json'
    path.write_text(json.dumps([{'url':A,'title':'親子工作'}]))
    weekly_v116.import_discoveries(db,tmp_path,REGISTRY,True,NOW)
    assert state(db,A) == 'pending'
    path.write_text(json.dumps([{'url':B,'title':'自然体験'}]))
    weekly_v116.import_discoveries(db,tmp_path,REGISTRY,True,NOW)
    assert db.execute('SELECT 1 FROM watch_hits WHERE url=?',(B,)).fetchone() is None
