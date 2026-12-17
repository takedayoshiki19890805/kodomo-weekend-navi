import json

from test_simple_pilot import NOW, REGISTRY, args, database, record
from test_v117 import fill, verify_ai
from test_weekly_v116 import LIST, A, B, C

from src import simple_pilot


def test_partial_verify_keeps_only_unique_matching_rows(tmp_path):
    db=database(tmp_path)
    fill(db,4)
    calls=[]
    def ai(*params):
        out=verify_ai(calls)(*params)
        rows=out['checks']
        assert len(rows)==4
        # One missing, one duplicate, one mismatched. The valid other row
        # must survive, and no invalid event can enter the preview.
        return {'checks':[rows[0],rows[1],dict(rows[1]),{**rows[2],'source_index':999}]}
    result=simple_pilot.execute(db,tmp_path,REGISTRY,args(max_extract_calls=0,max_verify_calls=1),
                                'test','gpt-5.4-mini',NOW,ask=ai,
                                fetch_text=lambda *_:'親子工作0 親子工作2 予約イベント1 予約イベント3')
    assert result['calls']['verify']==1
    assert result['deliverable_count']==1
    assert sum(r['status']=='check_failed' for r in result['verification'])==3
    assert result['deliverable_events'][0]['title']==calls[0]['candidates'][0]['title']
    assert sum(json.loads(p).get('quality_state')=='verified' for p, in db.execute('SELECT payload FROM simple_events'))==1


def dup_records():
    title='わくわく影絵劇と紙芝居の世界'
    raw=record(title=title, start='2026-12-20',end='2026-12-20',event_dates=['2026-12-20'],
               reservation_type='none', booking_start=None,booking_end=None,venue=None)
    one=simple_pilot.canonical(raw,A,NOW)
    two=simple_pilot.canonical({**raw,'title':'わくわく　影絵劇と紙芝居の世界'},LIST,NOW)
    three=simple_pilot.canonical({**raw,'venue':'千里会館'},B,NOW)
    catalog={'sites':[{'seed':LIST,'watch_listing':True,'links':[{'url':A,'label':title}]},
                      {'seed':B,'watch_listing':True,'links':[]}]}
    return one,two,three,catalog


def test_repeat_nomination_collapses_check_only():
    one,two,three,catalog=dup_records()
    result=simple_pilot.verification_dedup([one,two,three],catalog,REGISTRY,True)
    assert len(result)==1
    assert result[0]['id']==one['id']
    assert set(result[0]['source_urls'])=={A,B,LIST}
    assert len([one,two,three])==3


def test_different_venues_or_times_remain_separate():
    one,two,three,catalog=dup_records()
    assert len(simple_pilot.verification_dedup([{**one,'venue':'別会場'},two,three],catalog,REGISTRY,True))==3
    assert len(simple_pilot.verification_dedup([{**one,'time_slots':[{'start':'10:00','end':'11:00'}]},
                                               {**two,'time_slots':[{'start':'14:00','end':'15:00'}]},three],
                                               catalog,REGISTRY,True))==3


def test_different_official_detail_urls_not_collapsed():
    one,_,three,catalog=dup_records()
    other={**one,'id':'other','source_url':C}
    assert len(simple_pilot.verification_dedup([one,other,three],catalog,REGISTRY,True))==3


def test_booking_dates_not_lost_by_dedup():
    one,two,three,catalog=dup_records()
    one={**one,'reservation_type':'advance'}
    two={**two,'reservation_type':'advance','booking_start':'2026-12-21'}
    three={**three,'reservation_type':'advance'}
    result=simple_pilot.verification_dedup([one,two,three],catalog,REGISTRY,True)
    assert any(e.get('booking_start')=='2026-12-21' for e in result)


def test_multiple_occurrences_remain_separate():
    one,two,three,catalog=dup_records()
    two={**two,'start':'2026-12-19','end':'2026-12-20','event_dates':['2026-12-19','2026-12-20']}
    assert len(simple_pilot.verification_dedup([one,two,three],catalog,REGISTRY,True))==2


def test_verified_detail_missing_booking_date_does_not_hide_listing(tmp_path):
    db=database(tmp_path)
    simple_pilot.init(db)
    one,_two,_,catalog=dup_records()
    # Future event with no known booking date in detail, known start in listing.
    public=record(title=one['title'],booking_start=None,booking_end=None)
    listing=record(title=one['title'],booking_start='2026-12-21',booking_end='2026-12-25')
    simple_pilot.store_page(db,A,'old',[simple_pilot.canonical(public,A,NOW)],NOW)
    simple_pilot.store_page(db,LIST,'old',[simple_pilot.canonical(listing,LIST,NOW)],NOW)
    out=simple_pilot.execute(db,tmp_path,REGISTRY,args(max_extract_calls=0,max_verify_calls=0),
                             'test','gpt-5.4-mini',NOW,report_override=catalog)
    assert out['inventory_coverage']['groups']['booking_start']==1
    assert out['candidate_count']==1


def test_linked_public_portal_retrieves_both_dates_without_login():
    from src import booking_portal
    host='https://www.city.toyonaka.osaka.jp/machi/senrikorabo/event_korabo/20270105huyunozin.html'
    url='https://apply.e-tumo.jp/toyonaka-city-u/offer/offerList_detail?tempSeq=12801'
    parent=('<main><h1>集まれ未来の科学者 サイエンス冬の陣（1月5日）〖要申込〗</h1>'
            '<p>12月23日までに申込み</p><a href="'+url+'">申し込み</a></main>').encode()
    publicly_visible=('手続き情報<div>手続き名</div><div>「集まれ未来の科学者 サイエンス冬の陣」（1月5日）〖要申込〗</div>'
                       '<div>受付時期</div><div>2026年11月26日9時00分 ～ 2026年12月23日23時59分</div>'
                       '<form><input type="password"></form>').encode()
    def read(target, *, scope):
        assert target==url and scope(target)
        assert scope('https://apply.e-tumo.jp/toyonaka-city-u/offer/offerDetail_initDisplay?tempSeq=12801&accessFrom=')
        assert scope('https://apply.e-tumo.jp/toyonaka-city-u/profile/userLogin_initDisplay?nextURL=x')
        assert not scope(url.replace('12801','12802'))
        assert not scope(url.replace('toyonaka-city-u','other-city-u'))
        assert not scope('https://other.example/login')
        return publicly_visible,{}
    extra=booking_portal.supplement(host,parent,read)
    assert extra['booking_start']=='2026-11-26T09:00'
    assert extra['booking_end']=='2026-12-23T23:59'
    assert '残席情報' in booking_portal.block(extra)
    # Different form name or two forms in the main body must not be used.
    assert booking_portal.metadata(publicly_visible.replace('1月5日'.encode(),'1月6日'.encode()),parent) is None
    assert booking_portal.metadata(publicly_visible.replace('科学者'.encode(),'別イベント'.encode()),parent) is None
    two=parent.replace(b'</main>',f'<a href="{url.replace("12801","999")}">別</a></main>'.encode())
    assert booking_portal.linked_form(two,host) is None
    assert booking_portal.linked_form(parent,'https://other.example') is None


def test_import_reviewed_once_respects_scope_and_expiry(tmp_path):
    from src import watch, weekly_v116
    db=database(tmp_path)
    simple_pilot.init(db)
    watch.init(db)
    path=tmp_path/'reviewed.json'
    path.write_text(json.dumps([
        {'url':A,'title':'サイエンス冬の陣 申込締切12月23日','valid_until':'2026-12-23','priority':True},
        {'url':B,'title':'終了イベント','valid_until':'2026-12-01'},
        {'url':'https://unknown.example/event/','title':'未承認'}
    ]))
    assert weekly_v116.import_reviewed_discoveries(db,REGISTRY,True,NOW,path)==1
    assert weekly_v116.import_reviewed_discoveries(db,REGISTRY,True,NOW,path)==0
    assert db.execute('SELECT url FROM watch_pending').fetchall()==[(A,)]
    assert watch.backlog(db,REGISTRY,True,{})[0]['booking_priority']


def test_portal_supplement_in_collection_and_final_verification(tmp_path):
    from types import SimpleNamespace

    from src import watch, weekly_v116
    host='https://www.city.toyonaka.osaka.jp'
    event=host+'/event/science.html'
    form='https://apply.e-tumo.jp/toyonaka-city-u/offer/offerList_detail?tempSeq=12801'
    title='集まれ未来の科学者 サイエンス冬の陣'
    event_html=f'<main><h1>{title}</h1><p>12月23日まで</p><a href="{form}">申し込み</a></main>'.encode()
    form_html=f'<dl><dt>手続き名</dt><dd>{title}</dd><dt>受付時期</dt><dd>2026年11月26日9時00分～2026年12月23日23時59分</dd></dl>'.encode()
    registry=[{'id':'toyonaka','url':host+'/event/index.html','approved':True,'approved_urls':[event,host+'/event/index.html']}]
    db=database(tmp_path)
    simple_pilot.init(db)
    watch.init(db)
    with db:
        watch.pending(db,event,'detail',190,NOW)
    class Fixture(watch.Fetcher):
        def fetch(self,url,validators=None,*,scope=None):
            if url==event:
                assert scope is None
                return event_html,{}
            assert url==form and scope(url)
            return form_html,{}
    def ai(_db,meter,_key,_model,_prompt,data,_schema,kind):
        assert meter.reserve(kind,12)
        meter.settle({'input_tokens':100,'output_tokens':100})
        r=record(title=title,city='豊中市',booking_start='2026-11-26',booking_start_time='09:00',
                 booking_end='2026-12-23',booking_end_time='23:59')
        if kind=='simple_extract':
            assert '2026-11-26T09:00' in data['sources'][0]['text']
            return {'completed_sources':[0],'events':[{'source_index':0,**r}]}
        assert '2026-12-23T23:59' in data['latest_text']
        return {'checks':[{'candidate_index':0,'decision':'confirmed','event':r,'reason':'確認'}]}
    opt=SimpleNamespace(command='run',personal_pilot=True,max_fixed=0,max_queries=0,max_pages=6,
                        max_extract_calls=2,max_verify_calls=2,run_limit_yen=40)
    result=weekly_v116.run(db,tmp_path,registry,opt,'test','gpt-5.4-mini',NOW,fetcher=Fixture(registry,True),ask=ai)
    assert result['calls']=={'extract':1,'verify':1}
    assert result['coverage']['groups']['booking_end']==1
    assert [c['phase'] for c in result['portal_checks']]==['collection','verification']
    assert all(c['status']=='matched' for c in result['portal_checks'])
