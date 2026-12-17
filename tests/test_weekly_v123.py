"""Regression checks for report-derived gaps. No paid or network calls."""
import json
from datetime import timedelta

from test_weekly_v116 import MockFetcher, args
from test_weekly_v121 import NOW, fixtures

from src import official_adapter as a
from src import watch, weekly, weekly_v116
from src.multi_crawl import sources
from src.navi import classify, connect
from src.pipeline import messages
from src.simple_pilot import init
from src.v1 import registry_for_pilot

SETTSU='https://www.city.settsu.osaka.jp/eventichiran/30766.html'
SHIMA='https://www.town.shimamoto.lg.jp/site/library/38233.html'
IB='https://www.city.ibaraki.osaka.jp/kikou/kyoikuiinkaikyoikusoumu/cyuotosyokan/ibentojouhou/cyuotosyokangyoji/70000.html'
IB_MULTI='https://www.city.ibaraki.osaka.jp/kikou/kyoikuiinkaikyoikusoumu/cyuotosyokan/ibentojouhou/hodumitosyokangyoji/65094.html'


def html(title,inner):
    return ('<main><h1>'+title+'</h1>'+inner+'</main>').encode()


def fields(rows):
    return '<dl>'+''.join('<dt>'+k+'</dt><dd>'+v+'</dd>' for k,v in rows.items())+'</dl>'


def table(rows):
    return '<table>'+''.join('<tr><th>'+k+'</th><td>'+v+'</td></tr>' for k,v in rows.items())+'</table>'


def more_fixtures():
    return {
        SETTSU:html('千里丘公民館講座（令和8年12月受付分）',
            '<h2>令和8年12月講座案内</h2><p>受付は12月1日から、先着順です</p>'
            '<h3>クリスマス工作</h3><p>とき：12月19日（土）午後1時半～3時半</p><p>対象：市内在住者</p>'
            '<p>※一時保育付き（0歳から2歳）</p><p>材料費：3000円</p>'
            '<h3>バルーンアート体験</h3><p>とき：12月20日（日）午後2時～午後3時半</p>'
            '<p>対象：市内在住者（子どもは保護者同伴） ※一時保育付き（1歳6ヶ月～2歳）</p><p>定員：10人</p>'
            '<p>材料費：500円</p><p>持ち物：はさみ</p>'),
        SHIMA:html('令和8年12月の図書館のイベント',
            '<h2>おはなしかい（絵本の読み聞かせ）</h2><h3>開催日 12月5日・26日（すべて土曜日）</h3>'
            '<p>時間：11時から11時15分まで</p><p>場所：図書館内幼児コーナーにて</p><p>※12月19日(土曜日)は休館します。</p>'
            '<h2>わくわくかみしばい</h2><h3>開催日 12月2日（水曜日）</h3><p>時間：15時30分から15時45分</p><p>場所：図書館内幼児コーナー</p>'),
        IB:html('クリスマスカード作り','<p>更新日：2026年10月24日</p>'+fields({
            '開催場所・会場':'茨木市立中央図書館','開催日・期間':'12月19日（土曜日）午後1時30分から2時30分、午後3時から4時',
            '申込み':'12月05日(土曜日)～12月19日(土曜日) 下記フォームから申込'})+table({
            '対象':'4歳から小学生','定員':'先着各回15人','申込み':'12月05日(土曜日)～12月19日(土曜日) 1は申込終了しました。'
            '<a href="https://example.org/form1">1、午後1時30分から2時30分はこちら</a><a href="https://example.org/form2">2、午後3時から4時はこちら</a>'
            })),
        IB_MULTI:html('（穂積図書館）12月のおはなし会','<p>更新日：2026年11月19日</p>'+fields({
            '開催場所・会場':'茨木市立穂積図書館3階児童室','開催日・期間':'12月11日(金曜日) 12月19日(土曜日)'})+table({
            '内容':'<h3>ちいさいこおはなし会</h3><p>日にち：12月11日（金曜日） 午前11時から11時20分 対象：0歳から3歳</p>'
            '<h3>おはなし会</h3><p>日にち：12月19日（土曜日） 時間：午後2時から2時30分 対象：4歳以上</p>',
            '定員':'なし'})),
    }


def test_monthly_childcare_not_participant():
    events=a.parse(more_fixtures()[SETTSU],SETTSU,NOW)
    assert len(events)==1 and events[0]['title']=='バルーンアート体験'
    assert events[0]['booking_start']=='2026-12-01' and events[0]['status']=='unknown'
    assert events[0]['time_slots']==[{'start':'14:00','end':'15:30'}]
    assert '2歳' not in events[0]['age']
    assert events[0]['price']=='500円'


def test_library_month_does_not_include_closed_days():
    events=a.parse(more_fixtures()[SHIMA],SHIMA,NOW)
    assert len(events)==1 and events[0]['start']=='2026-12-26'
    assert not classify(events,NOW.date())['weekend']
    assert not a.parse(more_fixtures()[SHIMA].replace('すべて土曜日'.encode(),'すべて日曜日'.encode()),SHIMA,NOW)


def test_partial_booking_closure_only_map_known_sessions():
    body=more_fixtures()[IB]
    events=a.parse(body,IB,NOW)
    assert len(events)==1
    e=events[0]
    assert e['time_slots']==[{'start':'15:00','end':'16:00'}]
    assert e['booking_start']=='2026-12-05' and e['booking_end']=='2026-12-19'
    assert not a.parse(body.replace('2、午後3時から4時'.encode(),'2、午後5時から6時'.encode()),IB,NOW)
    assert not a.parse(body.replace('1は申込終了しました'.encode(),'申込終了しました'.encode()),IB,NOW)


def test_monthly_independent_age_and_dates():
    body=more_fixtures()[IB_MULTI]
    events=a.parse(body,IB_MULTI,NOW)
    assert len(events)==1 and events[0]['age']=='4歳以上'
    assert events[0]['start']=='2026-12-19' and events[0]['status']=='unknown'
    assert not a.parse(body.replace('12月19日（土曜日）'.encode(),'12月16日（土曜日）'.encode()),IB_MULTI,NOW)


def test_slash_and_half_hour_parsing():
    assert str(a.dates('2026/12/19（土）')[0][0])=='2026-12-19'
    assert not a.dates('2026/12/19（日）')
    assert a.slots('午前10時30分～12時')==[{'start':'10:30','end':'12:00'}]
    assert a.booking('事前申込不要',NOW.date())['status']=='not_required'
    assert a.slots('午後1時半～3時半')==[{'start':'13:30','end':'15:30'}]


def test_watch_reopened_listing_and_no_preview_url(tmp_path):
    db=connect(tmp_path/'crawl.sqlite3')
    init(db)
    watch.init(db)
    registry=[{'url':'https://www.city.ibaraki.osaka.jp/event/index.html','approved':True}]
    watch.seed(db,registry)
    listing=registry[0]['url']
    def fetch_link(_u,_v):
        return ('<main><a href="'+IB+'">親子工作体験</a></main>').encode(),{}
    watch.scan_one(db,listing,registry,True,NOW,fetch_link,{})
    db.execute("UPDATE watch_pending SET state='done' WHERE url=?",(IB,))
    def fetch_empty(_u,_v):
        return b'<main>empty</main>',{}
    watch.scan_one(db,listing,registry,True,NOW+timedelta(hours=1),fetch_empty,{})
    watch.scan_one(db,listing,registry,True,NOW+timedelta(hours=2),fetch_link,{})
    assert db.execute('SELECT state FROM watch_pending WHERE url=?',(IB,)).fetchone()[0]=='pending'
    assert watch.safe_url(IB+'?_previewDate_=null&revision=0&viewForce=1') is None


def test_integrated_all_layouts_no_paid_calls(tmp_path):
    from test_weekly_v122 import new_fixtures
    registry=registry_for_pilot(sources(),True)
    f=MockFetcher(fixtures() | new_fixtures() | more_fixtures())
    db=connect(tmp_path/'crawl.sqlite3')
    def forbidden(*_a,**_k):
        raise AssertionError('paid API called')
    report=weekly_v116.run(db,tmp_path,registry,args(production=True,max_queries=0,max_extract_calls=0,max_verify_calls=0,max_official=60),
                          None,'gpt-5.4-mini',NOW,fetcher=f,ask=forbidden,search_fn=forbidden)
    preview=weekly.current_preview(tmp_path,NOW)
    assert report['coverage']['groups']['weekend']==9
    assert report['coverage']['groups']['booking_start']==3
    assert report['run_estimated_yen']==0
    assert len(preview['messages'])<=5
    assert max(len(msg['contents']['contents']) for msg in preview['messages'] if msg['type']=='flex')<=12


def test_more_booking_ends_and_no_lost_start_times():
    e=a.parse(more_fixtures()[IB],IB,NOW)[0]
    events=[dict(e,id=str(i),title='工作'+str(i),booking_end='2026-12-23',end='2027-01-10',
                 start='2027-01-10',event_dates=['2027-01-10'],time_slots=[{'start':'10:00','end':None}]) for i in range(9)]
    result=messages(events,NOW.date())
    cards=next(m['contents']['contents'] for m in result if m.get('altText')=='来週の予約終了')
    assert len(cards)==9 and '10:00〜' in json.dumps(cards,ensure_ascii=False)


def test_search_focus_comes_from_verified_coverage(tmp_path):
    db=connect(tmp_path/'crawl.sqlite3')
    init(db)
    watch.init(db)
    prior={'groups':{'weekend':2,'booking_start':3},'cities':{'吹田市':6,'豊中市':6}}
    query=weekly_v116.query_plan(db,NOW,1,prior)[0]
    assert '12月19日' in query and '12月20日' in query
    assert '摂津市' in query and '茨木市' in query
    db.execute("INSERT INTO watch_meta VALUES ('query_cursor','1')")
    assert '申込開始' in weekly_v116.query_plan(db,NOW,1,prior)[0]


def test_external_discovery_waits_for_scope_then_requeues(tmp_path):
    db=connect(tmp_path/'crawl.sqlite3')
    init(db)
    watch.init(db)
    url='https://example.org/events/january.html'
    watch.ingest_hits(db,[{'url':url,'title':'親子工作体験'}],[],True,NOW)
    assert not watch.backlog(db,[],True,{})
    assert watch.reconsider_discoveries(db,[],True,NOW)==0
    registry=[{'url':'https://example.org/events/','scope':'/events/','approved':True}]
    assert watch.reconsider_discoveries(db,registry,True,NOW)==1
    assert [r['url'] for r in watch.backlog(db,registry,True,{})]==[url]
    assert not watch.known_listing(db,url)


def test_carousel_budget_shared_without_silent_truncation():
    e=a.parse(more_fixtures()[IB],IB,NOW)[0]
    events=[]
    for i in range(20):
        booking='2026-12-19' if i<10 else '2026-12-21'
        events.append(dict(e,id=str(i),title='工作'+str(i),booking_start=booking,booking_end=None,
                           start='2027-01-10',end='2027-01-10',event_dates=['2027-01-10'],status='upcoming'))
    out=messages(events,NOW.date())
    cards=next(m['contents']['contents'] for m in out if '来週の予約開始' in m.get('altText',''))
    assert len(cards)==12
    assert '来週の予約開始: 10件（9件表示）' in out[0]['text']
    assert '直近の予約開始: 10件（3件表示）' in out[0]['text']
