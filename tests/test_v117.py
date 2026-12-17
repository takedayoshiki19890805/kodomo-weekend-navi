import json
from datetime import timedelta

import pytest
from test_simple_pilot import NOW, REGISTRY, URL, args, database, record

from src import simple_pilot, watch

HOST = 'https://www.city.suita.osaka.jp'
DAY = 'https://www.city.toyonaka.osaka.jp/event/calendar/day_calendar20261220.html'


def test_normalize_city_and_existing_record():
    event = simple_pilot.canonical(record(city='大阪府 吹田市'), URL, NOW)
    assert event['city'] == '吹田市'
    old = {**event, 'city': '大阪府吹田市'}
    assert simple_pilot.candidate_view(old)['city'] == '吹田市'
    assert old['city'] == '大阪府吹田市'
    assert simple_pilot.city_name('大阪府三島郡島本町') == '島本町'
    assert simple_pilot.city_name('大阪府大阪市') == '大阪市'


def test_candidate_view_dated_calendar_is_only_a_hint():
    e = simple_pilot.canonical(record(city='豊中市',start=None,end=None,event_dates=[],reservation_type='none',
                                      booking_start=None,booking_end=None), DAY, NOW)
    view = simple_pilot.candidate_view(e)
    assert view['date_hint_only'] and view['start'] == '2026-12-20'
    assert e['start'] is None
    assert simple_pilot.select_candidates([view], NOW.date()) == [view]


@pytest.mark.parametrize('body,expected', [('2026年12月20日（日）\n親子工作',1),('親子工作 日付不明',0)])
def test_calendar_hint_not_delivered_without_live_date(tmp_path, body, expected):
    db = database(tmp_path)
    simple_pilot.init(db)
    old = record(city='豊中市',start=None,end=None,event_dates=[],reservation_type='none',booking_start=None,booking_end=None)
    simple_pilot.store_page(db,DAY,'old',[simple_pilot.canonical(old,DAY,NOW)],NOW)
    confirmed = {**old,'start':'2026-12-20','end':'2026-12-20','schedule_type':'selected','event_dates':['2026-12-20']}
    def ai(_db,meter,_key,_model,_prompt,data,_schema,kind):
        assert kind == 'simple_verify'
        assert data['candidates'][0]['date_hint_only']
        assert meter.reserve(kind,12)
        meter.settle({'input_tokens':100,'output_tokens':100})
        return {'checks':[{'candidate_index':0,'decision':'confirmed','event':confirmed,'reason':'check'}]}
    out = simple_pilot.execute(db,tmp_path,REGISTRY,args(max_extract_calls=0),'test','gpt-5.4-mini',NOW,
                               ask=ai,fetch_text=lambda *_:body)
    assert out['deliverable_count'] == expected
    if not expected:
        assert out['verification'][0]['status'] == 'date_unconfirmed'
        assert json.loads(db.execute('SELECT payload FROM simple_events').fetchone()[0])['start'] is None


def fill(db, count=12):
    simple_pilot.init(db)
    for i in range(count):
        url = f'{HOST}/event/{i}.html'
        raw = record(title=f'親子工作{i}',start='2026-12-19',end='2026-12-19',event_dates=['2026-12-19'],
                     reservation_type='none',booking_start=None,booking_end=None) if i%2==0 else record(title=f'予約イベント{i}')
        simple_pilot.store_page(db,url,'digest',[simple_pilot.canonical(raw,url,NOW)],NOW)


def verify_ai(calls, *, bad=False):
    def ai(_db,meter,_key,_model,_prompt,data,schema,kind):
        assert kind == 'simple_verify'
        assert meter.reserve(kind,12)
        meter.settle({'input_tokens':100,'output_tokens':100})
        calls.append(data)
        out = []
        for candidate in data['candidates']:
            if 'sources' in data:
                source = data['sources'][candidate['source_index']]
                assert candidate['title'] in source['latest_text']
                assert schema == simple_pilot.BATCH_CHECK_SCHEMA
            row = {'candidate_index':candidate['candidate_index'],'decision':'confirmed','reason':'確認',
                   'event':{k:candidate[k] for k in simple_pilot.EVENT['properties']}}
            if 'source_index' in candidate:
                row['source_index'] = 999 if bad else candidate['source_index']
            out.append(row)
        return {'checks':out}
    return ai


def test_batch_verifies_twelve_pages_in_three_calls(tmp_path):
    db = database(tmp_path)
    fill(db)
    calls, fetched = [], []
    def fetch(url,*_):
        fetched.append(url)
        i=int(url.rsplit('/',1)[-1].removesuffix('.html'))
        return f'親子工作{i} 予約イベント{i}'
    out = simple_pilot.execute(db,tmp_path,REGISTRY,args(max_extract_calls=0,max_verify_calls=4),
                               'test','gpt-5.4-mini',NOW,ask=verify_ai(calls),fetch_text=fetch)
    assert out['calls']['verify'] == 3
    assert out['deliverable_count'] == 12
    assert len(fetched) == len(set(fetched)) == 12
    assert out['coverage']['groups']['weekend'] == 6
    assert out['coverage']['groups']['booking_start'] == 6


def test_batch_rejects_cross_source_index(tmp_path):
    db = database(tmp_path)
    fill(db,4)
    out = simple_pilot.execute(db,tmp_path,REGISTRY,args(max_extract_calls=0,max_verify_calls=1),
                               'test','gpt-5.4-mini',NOW,ask=verify_ai([],bad=True),
                               fetch_text=lambda *_:'親子工作0 親子工作2 予約イベント1 予約イベント3')
    assert out['deliverable_count'] == 0
    assert all(r['status']=='check_failed' for r in out['verification'])


def test_one_call_covers_both_weekend_and_booking(tmp_path):
    db = database(tmp_path)
    fill(db)
    out = simple_pilot.execute(db,tmp_path,REGISTRY,args(max_extract_calls=0,max_verify_calls=1),
                               'test','gpt-5.4-mini',NOW,ask=verify_ai([]),
                               fetch_text=lambda *_:' '.join(f'親子工作{i} 予約イベント{i}' for i in range(12)))
    assert out['deliverable_count'] == 4
    assert out['coverage']['groups']['weekend'] > 0
    assert out['coverage']['groups']['booking_start'] > 0
    assert len([r for r in out['verification'] if r.get('limit_reason')=='call_limit']) == 8


def test_daily_calendar_tasks_deferred_and_reactivated(tmp_path):
    db=database(tmp_path)
    simple_pilot.init(db)
    watch.init(db)
    near=DAY
    far=DAY.replace('20261220','20270117')
    old=DAY.replace('20261220','20261115')
    with db:
        for url in (near,far,old):
            watch.pending(db,url,'detail',20,NOW)
    watch.defer_backlog(db,NOW)
    states=dict(db.execute('SELECT url,state FROM watch_pending'))
    assert states=={near:'pending',far:'deferred_window',old:'deferred_window'}
    watch.defer_backlog(db,NOW+timedelta(days=25))
    assert db.execute('SELECT state FROM watch_pending WHERE url=?',(far,)).fetchone()==('pending',)
    assert db.execute('SELECT state FROM watch_pending WHERE url=?',(near,)).fetchone()==('deferred_window',)


def test_temporary_calendar_links_not_promoted_to_fixed(tmp_path):
    db=database(tmp_path)
    simple_pilot.init(db)
    watch.init(db)
    detail='https://www.city.toyonaka.osaka.jp/event/123.html'
    html=f'<html><meta charset="utf-8"><main><a href="{detail}">親子工作</a></main></html>'.encode()
    site=watch.remember_calendar_links(db,DAY,html,REGISTRY,True)
    assert site['links']==[{'url':detail,'label':'親子工作'}]
    assert watch.report(db)['sites'][0]['seed']==DAY
    assert not watch.known_listing(db,DAY)
    assert db.execute('SELECT COUNT(*) FROM watch_pending').fetchone()[0]==0


def test_booking_start_gap_changes_next_dynamic_query(tmp_path):
    from src.weekly_v116 import query_plan
    db=database(tmp_path)
    simple_pilot.init(db)
    watch.init(db)
    event=simple_pilot.canonical(record(booking_start=None,booking_end=None),URL,NOW)
    simple_pilot.store_page(db,URL,'x',[event],NOW)
    with db:
        db.execute("INSERT INTO watch_meta VALUES ('query_cursor','1')")
    query=query_plan(db,NOW,1)[0]
    assert '予約受付開始' in query
    assert '12月21日' in query
    assert '吹田市' not in query
