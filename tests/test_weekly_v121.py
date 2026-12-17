"""Offline fixtures shaped like reviewed official schedules; not live HTML."""
from datetime import date, datetime, timedelta

import pytest
from test_weekly_v116 import MockFetcher, args

from src import official_adapter as official
from src import simple_pilot, weekly, weekly_v116
from src.navi import classify, connect
from src.v1 import JST

NOW = datetime(2026,12,18,4,tzinfo=JST)
ANNUAL, BABY = official.ANNUAL
EXPO = 'https://www.expo70-park.jp/event/78934/'
REGISTRY = [{'url':u,'name':'公式','approved':True} for u in (ANNUAL,BABY,EXPO)]


def annual(group, rows):
    return ('<h2>'+group+' 年間予定表</h2><table><caption>2026年度 '+group
            +'</caption><tr><th>実施日時</th><th>実施園</th><th>対象児・定員</th><th>申込期間・方法（土日祝除く） ※抽選あり</th></tr>'
            +''.join('<tr>'+''.join('<td>'+v+'</td>' for v in row)+'</tr>' for row in rows)+'</table>')


def row(start, weekday, venue, cohort, period):
    return (start+' 毎週'+weekday+'曜日 10時30分から11時30分',venue+'こども園',cohort+'生まれの子どもと保護者',period+' 電話申込か園に直接')


def fixtures():
    return {
        ANNUAL:(annual('こぐまグループ',[row('1月12日から2月2日','火','西丘','令和7年2月から7月','12月21日月曜から25日金曜に'),
                    row('1月14日から2月4日','木','本町','令和7年2月から7月','12月14日月曜から23日水曜に')])
                +annual('いるかグループ',[row('1月20日から2月10日','水','服部','令和6年2月から令和7年1月','12月21日月曜から25日金曜に')])).encode(),
        BABY:annual('はじめてのママとベビー',[row('1月25日から2月15日','月','桜井谷','令和8年8月から10月','12月21日月曜から1月8日金曜に')]).encode(),
        EXPO:('''<h1>たこを作って上げよう</h1><table>
          <tr><th>日程</th><td>2027年1月9日（土）※雨天中止</td></tr>
          <tr><th>時間</th><td>13:30〜15:00</td></tr>
          <tr><th>場所</th><td>自然観察学習館 moricara</td></tr>
          <tr><th>料金</th><td>300円 小学生以下は保護者同伴</td></tr>
          <tr><th>対象</th><td>どなたでも</td></tr>
          <tr><th>定員</th><td>先着20組</td></tr></table>
          <h4>■お申し込み方法・お問い合わせ先</h4><p>12月19日（土）10:00から電話で事前受付 ※定員になり次第終了</p>
          <p>自然観察学習館 moricara 時間：10:00〜16:00</p><h2>会場マップ</h2>''').encode(),
    }


def test_official_annual_and_expo():
    events=[e for url,content in fixtures().items() for e in official.parse(content,url,NOW)]
    groups=classify(events,NOW.date())
    assert len(events)==5
    assert len(groups['booking_start'])==3
    assert len(groups['booking_end'])==3
    assert len(groups['booking_soon'])==1
    assert all(e['booking_start']=='2026-12-21' for e in groups['booking_start'])
    baby=next(e for e in events if 'ベビー' in e['title'])
    assert baby['booking_end']=='2027-01-08'
    assert baby['event_dates']==['2027-01-25','2027-02-01','2027-02-08','2027-02-15']
    assert all(e['verification_method']=='official_structure' for e in events)


def test_date_inconsistency_and_closure():
    assert not official.dates('2027年1月9日（日）')
    assert not official.dates('12月25日')
    assert not official.parse(fixtures()[EXPO].replace('事前受付'.encode(),'受付終了'.encode()),EXPO,NOW)
    assert not official.parse(fixtures()[EXPO].replace('※雨天中止'.encode(),'開催中止のお知らせ'.encode()),EXPO,NOW)
    assert not official.parse(fixtures()[EXPO],'https://example.org/event/78934/',NOW)
    assert not official.booking('抽選結果12月22日',date(2027,1,9))


def test_free_integrated_run_and_preview(tmp_path):
    db=connect(tmp_path/'crawl.sqlite3')
    f=MockFetcher(fixtures())
    def forbidden(*_a,**_k):
        raise AssertionError('paid API called')
    result=weekly_v116.run(db,tmp_path,REGISTRY,args(production=True,max_queries=0,max_extract_calls=0,
                max_verify_calls=0,max_official=12),None,'gpt-5.4-mini',NOW,fetcher=f,ask=forbidden,search_fn=forbidden)
    assert result['official_structure_count']==5
    assert result['calls']=={'extract':0,'verify':0}
    assert result['run_estimated_yen']==0
    preview=weekly.current_preview(tmp_path,NOW+timedelta(minutes=1))
    assert preview['coverage']['groups']['booking_start']==3
    assert len(weekly.digest(preview))==64
    with pytest.raises(ValueError):
        weekly.current_preview(tmp_path,NOW+timedelta(days=1))
    # Once the source cannot be fetched, previous verified adapter records
    # must not silently appear in a new preview.
    f.content={}
    again=weekly_v116.run(db,tmp_path,REGISTRY,args(production=True,max_queries=0,max_extract_calls=0,
                max_verify_calls=0,max_official=12),None,'gpt-5.4-mini',NOW+timedelta(hours=1),fetcher=f,ask=forbidden)
    assert not again['manual_ready']
    with pytest.raises(ValueError):
        weekly.current_preview(tmp_path,NOW+timedelta(hours=1,minutes=1))


def test_delivery_review_and_duplicate_protection(tmp_path):
    preview={'date':str(NOW.date()),'created_at':NOW.isoformat(),'messages':[{'type':'text','text':'example'}]}
    calls=[]
    def fake(data, token, *, validate_only=True):
        calls.append(validate_only)
        return 200
    user='U'+'a'*32
    with pytest.raises(ValueError):
        weekly.deliver(tmp_path,preview,'bad','token',user,sender=fake)
    assert calls==[]
    weekly.deliver(tmp_path,preview,weekly.digest(preview),'token',user,sender=fake)
    assert calls==[True,False]
    with pytest.raises(ValueError):
        weekly.deliver(tmp_path,preview,weekly.digest(preview),'token',user,sender=fake)
    assert calls==[True,False]


def test_same_text_reuse_and_changed_text_hold(tmp_path):
    db=connect(tmp_path/'cache.sqlite3')
    simple_pilot.init(db)
    raw=official.raw_event(title='親子工作体験',city='吹田市',venue='学習館',age='親子',start='2026-12-19',
                          end='2026-12-19',schedule_type='selected',event_dates=['2026-12-19'],
                          audience_type='family',reservation_type='none',booking_method='none',status='not_required')
    e=simple_pilot.canonical(raw,EXPO,NOW)
    import hashlib
    original='新しい公式本文'
    e.update(quality_state='verified',verification_contract=simple_pilot.CHECK_CONTRACT,
             verified_source_digest=hashlib.sha256(original.encode()).hexdigest())
    simple_pilot.store_page(db,EXPO,'old',[e],NOW)
    options=args(max_extract_calls=0,max_verify_calls=0)
    def forbidden(*_a,**_k):
        raise AssertionError('paid API called')
    same=simple_pilot.execute(db,tmp_path,REGISTRY,options,None,'gpt-5.4-mini',NOW,ask=forbidden,
                fetch_text=lambda *_:original,reuse_verified=True,rows_override=[],report_override={'sites':[]})
    assert same['unchanged_ai_verified_count']==1 and same['deliverable_count']==1
    changed=simple_pilot.execute(db,tmp_path,REGISTRY,options,None,'gpt-5.4-mini',NOW,ask=forbidden,
                fetch_text=lambda *_:'変更済み',reuse_verified=True,rows_override=[],report_override={'sites':[]})
    assert changed['deliverable_count']==0


def test_refresh_next_day_and_changed_source(tmp_path):
    db=connect(tmp_path/'crawl.sqlite3')
    f=MockFetcher(fixtures())
    weekly_v116.run(db,tmp_path,REGISTRY,args(production=True,max_queries=0,max_extract_calls=0,
                 max_verify_calls=0,max_official=12),None,'gpt-5.4-mini',NOW,fetcher=f)
    previous=weekly.current_preview(tmp_path,NOW+timedelta(minutes=1))
    tomorrow=NOW+timedelta(days=1)
    f.content[EXPO]=f.content[EXPO].replace('事前受付'.encode(),'受付終了'.encode())
    out=weekly.refresh(tmp_path,previous,REGISTRY,tomorrow,f.fetch)
    assert out['coverage']['groups']['booking_start']==3
    assert not any(e['source_url']==EXPO for e in out['deliverable_events'])
    assert out['calls']=={'extract':0,'verify':0}
    assert weekly.current_preview(tmp_path,tomorrow+timedelta(minutes=1))['date']==str(tomorrow.date())


def test_parallel_scan_outcome(tmp_path):
    from src import watch
    db=connect(tmp_path/'crawl.sqlite3')
    simple_pilot.init(db)
    watch.init(db)
    watch.seed(db,REGISTRY)
    f=MockFetcher(fixtures())
    outcomes,_=watch.scan(db,REGISTRY,True,NOW,f.fetch,10,workers=3)
    assert len(outcomes)==3
    assert all(r['status']=='changed' for r in outcomes)
    assert {url for url,_ in f.log}==set(fixtures())
