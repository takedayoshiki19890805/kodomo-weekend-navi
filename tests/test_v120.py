import json
from datetime import timedelta

from test_simple_pilot import NOW, REGISTRY, URL, args, database, fake_ai, record

from src import booking_portal, check_quality, simple_pilot
from src.pipeline import bubble


def test_checker_cannot_substitute_other_event(tmp_path):
    db = database(tmp_path)
    result = simple_pilot.execute(db,tmp_path,REGISTRY,args(),'test','gpt-5.4-mini',NOW,
                                  ask=fake_ai([],updated=record(title='市民講座クリスマス飾りづくり')),
                                  fetch_text=lambda *_:'公式ページ')
    assert result['quality_holds']==1
    assert result['verification'][0]['error']=='title_identity_changed'
    assert not result['deliverable_events']
    assert json.loads(db.execute('SELECT payload FROM simple_events').fetchone()[0])['title']=='親子工作'


def test_title_normalization_allows_genuine_correction():
    assert check_quality.same_title('わくわく 影絵劇と紙芝居の世界','わくわく　影絵劇と紙芝居の世界')
    assert check_quality.same_title('町立保育所・幼稚園 園庭開放 12月分','町立保育所・幼稚園 園庭開放')
    assert not check_quality.same_title('展望フロア一般開放デー～ジャンボかるた大会～','第5回市民講座「クリスマスかざり作り」')


def test_childcare_not_event_target_and_generic_lecture():
    e=record(title='ウィズdeクラフト',booking_note='一時保育は1歳～就学前児まで',age='1歳～就学前児')
    assert check_quality.suitability_issue(e)=='childcare_not_participant'
    assert check_quality.identity_issue(e,e,'イベント自体は子ども向けではない')=='audience_conflict'
    assert check_quality.suitability_issue(record(title='歴史館関連講演会',age=None))=='lecture_audience_unconfirmed'
    assert not check_quality.suitability_issue(record(title='親子向け講演会',age=None))
    assert not check_quality.suitability_issue(record(title='親子工作',booking_note='託児あり'))


def test_multi_venue_listing_is_not_daily_event():
    e=record(title='各園のミニイベントや園庭開放',venue='市内各園',schedule_type='daily',
             schedule_note='園ごとに開催日・時間が異なる')
    assert check_quality.suitability_issue(e)=='aggregate_schedule'


def test_conflicting_explicit_null_clears_deadline_only():
    e=simple_pilot.canonical(record(booking_start=None,booking_end='2026-12-25',status='open'),URL,NOW)
    new,flags=check_quality.reconcile_fields(e,'booking_endは締切未確定なのでnull相当だが候補に日付が入っていた。',NOW)
    assert new['booking_end'] is None and new['status']=='open'
    assert flags==['booking_end']


def test_conflicting_duplicate_same_id_is_not_two_cards():
    a=simple_pilot.canonical(record(booking_start=None,booking_end=None,status='open'),URL,NOW)
    b={**a,'booking_start':'2026-12-01','status':'unknown'}
    out,conflicts=check_quality.reconcile_verified([a,b],NOW)
    assert len(out)==1 and out[0]['booking_start'] is None and out[0]['status']=='unknown'
    assert conflicts[0]['fields']==['booking_start','status']
    assert not conflicts[0]['withheld']


def test_conflicting_closure_and_schedule_are_withheld():
    a=simple_pilot.canonical(record(),URL,NOW)
    out,conflicts=check_quality.reconcile_verified([a,{**a,'status':'full'}],NOW)
    assert not out and conflicts[0]['withheld']
    out,conflicts=check_quality.reconcile_verified([a,{**a,'excluded_dates':['2027-01-05']}],NOW)
    assert not out and conflicts[0]['fields']==['schedule_identity']


def test_different_times_are_not_collapsed():
    a=simple_pilot.canonical(record(time_slots=[{'start':'10:00','end':'11:00'}]),URL,NOW)
    b=simple_pilot.canonical(record(time_slots=[{'start':'14:00','end':'15:00'}]),URL,NOW)
    out,conflicts=check_quality.reconcile_verified([a,b],NOW)
    assert len(out)==2 and not conflicts


def test_fixed_facility_city_is_recovered_narrowly():
    host='https://www.seibu-la.co.jp/park/ama-sitepark/event/'
    registry=[{'url':host,'name':'安満遺跡公園','city':'高槻市','scope':'/park/ama-sitepark/'}]
    e={'source_url':host+'sample/','city':'安満遺跡公園'}
    assert check_quality.fixed_city(e,registry)['city']=='高槻市'
    assert check_quality.fixed_city({**e,'city':'茨木市'},registry)['city']=='茨木市'
    assert check_quality.fixed_city({**e,'source_url':'https://www.seibu-la.co.jp/other/'},registry)['city']=='安満遺跡公園'


def test_open_range_card_does_not_promise_vacancy():
    e=simple_pilot.canonical(record(booking_start='2026-12-01',booking_end='2026-12-25'),URL,NOW)
    assert '受付期間内（空き要確認）' in json.dumps(bubble(e,'open'),ensure_ascii=False)


def test_existing_portal_metadata_without_paid_call(tmp_path):
    db=database(tmp_path)
    simple_pilot.init(db)
    host='https://www.city.toyonaka.osaka.jp'
    event=host+'/event/science.html'
    form='https://apply.e-tumo.jp/toyonaka-city-u/offer/offerList_detail?tempSeq=12801'
    title='集まれ未来の科学者 サイエンス冬の陣'
    registry=[{'id':'toyonaka','url':host+'/event/index.html','approved':True,'approved_urls':[event]}]
    row=simple_pilot.canonical(record(title=title,city='豊中市',booking_start=None,booking_end=None),event,NOW)
    simple_pilot.store_page(db,event,'old',[row],NOW)
    calls=[]
    def fetch(url,*,scope=None):
        calls.append(url)
        if url==event:
            return f'<main><h1>{title}（1月5日）</h1><a href="{form}">申込</a></main>'.encode(),{}
        assert url==form and scope(url)
        return f'<dl><dt>手続き名</dt><dd>{title}（1月5日）</dd><dt>受付時期</dt><dd>2026年12月21日9時00分～2026年12月25日23時59分</dd></dl>'.encode(),{}
    results=booking_portal.enrich_existing(db,registry,True,NOW,fetch)
    assert results[0]['updated']==1 and calls==[event,form]
    result=json.loads(db.execute('SELECT payload FROM simple_events').fetchone()[0])
    assert result['booking_start']=='2026-12-21' and result['booking_end']=='2026-12-25'
    assert result['quality_state']=='candidate' and result['booking_source_url']==form
    assert booking_portal.enrich_existing(db,registry,True,NOW+timedelta(days=1),fetch)==[]
