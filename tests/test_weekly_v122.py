"""Reconstructed official-field fixtures; no live request and no stored event facts."""
from datetime import date

from test_weekly_v121 import NOW, fixtures

from src import official_adapter as a
from src import official_extra as extra
from src import weekly, weekly_v116
from src.multi_crawl import sources
from src.navi import classify, connect
from src.v1 import registry_for_pilot

EXPO='https://www.expo70-park.jp/event/78001/'
RAMEN='https://www.expo70-park.jp/event/78407/'
MALL='https://mitsui-shopping-park.com/lalaport/expocity/event/3697528.html'
TAK='https://www.city.takatsuki.osaka.jp/event/waiwai/171878.html'
TOY='https://www.city.toyonaka.osaka.jp/kurashi/roudou/shohi/event/2026111101.html'


def table(fields):
    return '<table>'+''.join(f'<tr><th>{k}</th><td>{v}</td></tr>' for k,v in fields.items())+'</table>'


def heading(fields):
    return ''.join(f'<h2>{k}</h2><p>{v}</p>' for k,v in fields.items())


def new_fixtures():
    dates='2026年12月11日(金)〜13日(日)、12月18日(金)〜20日(日)、12月25日(金)〜30日(水)【計12日間】'
    park='<table><tr><th>日程</th><th>場所</th><th>時間</th></tr><tr><td>12月19日（土曜日）</td><td>石橋公園</td><td>11時00分から15時00分</td></tr><tr><td>1月13日（水曜日）</td><td>豊島野公園</td><td>14時00分から17時00分</td></tr></table>'
    return {
        EXPO:('<h1>イルミナイト万博 2026</h1>'+table({'期間':dates,'場所':'園内','料金':'無料'})
              +table({'日程':dates,'場所':'太陽の広場','時間':'17:00〜21:00 最終入園20:30','料金':'観覧無料'})
              +table({'日程':dates,'場所':'EXPO70パビリオン','時間':'10:00〜17:00','料金':'観覧無料（要整理券）'})).encode(),
        RAMEN:('<h1>第12回 ラーメンEXPO 2026 in 万博公園</h1>'+table({'日程':'1幕:12月11日(金)〜13日(日) 2幕:12月18日(金)〜20日(日) 計6日間',
                         '場所':'お祭り広場','時間':'11:00〜21:00','料金':'入場無料 別途公園入園料'})).encode(),
        MALL:('<h1>12月19日 茨木工科高校 スライムづくり体験</h1>'+table({'日程':'2026/12/19(土)～12/19(土)','時間':'10:00～16:00','場所':'3F EXPOCITY Lab'})
              +'<p>＜チケット配布＞10:00～ 当日分の参加券を配布します。</p><p>就学前の子どもは保護者同伴でお願いします。</p><h2>最新のイベント・キャンペーン</h2>').encode(),
        extra.IKEDA:('<h1>池田市どこでもプレイパーク</h1><p>更新日：2026年07月31日</p>'+table({'とき・ところ':park,'対象':'どなたでも（乳幼児は保護者同伴）','費用':'無料','参加方法':'当日は出入り自由です。'})).encode(),
        TAK:('<h1>おやこの小さなアトリエ</h1>'+heading({'日時':'令和8年12月19日（土曜日）（1）午前10時45分から（2）午前11時15分から 各約20分','場所':'チャムきっずぱーく','対象':'未就学児と保護者','費用':'無料','申し込み':'令和8年12月1日（火曜日）午前10時30分より電話申込'})).encode(),
        TOY:('<h1>12月20日（日曜日）開催 折り紙でクリスマス飾りづくり</h1><p>更新日：2026年11月24日</p>'+heading({'とき':'12月20日（日曜）13時から15時','ところ':'生活情報センター','対象':'5歳以上（小学3年以下は保護者同伴）','費用':'無料','申込み':'12月11日（金曜）14時から電話で受付 ※先着順'})).encode(),
    }


def test_public_ranges_and_holiday():
    ds=extra.selected_ranges('2026年11月22日(日)〜23日(月・祝)、11月27日(金)〜29日(日)、12月18日(金)〜20日(日) 計8日間',2026)
    assert len(ds)==8 and date(2026,12,19) in ds
    assert date(2026,12,21) not in ds
    assert not extra.selected_ranges('12月18日(金)〜20日(日) 計4日間',2026)
    assert not extra.selected_ranges('12月18日(土)〜20日(日) 計3日間',2026)


def test_each_layout():
    items=new_fixtures()
    parsed={url:a.parse(body,url,NOW) for url,body in items.items()}
    assert {u:len(es) for u,es in parsed.items()}=={EXPO:1,RAMEN:1,MALL:1,extra.IKEDA:2,TAK:1,TOY:1}
    events=[e for es in parsed.values() for e in es]
    groups=classify(events,NOW.date())
    assert len(groups['weekend'])==6
    assert parsed[TAK][0]['status']=='unknown'
    assert parsed[TAK][0]['time_slots']==[{'start':'10:45','end':None},{'start':'11:15','end':None}]
    assert parsed[MALL][0]['booking_note'].startswith('当日参加券を10:00')
    assert parsed[MALL][0]['price'] is None
    assert parsed[extra.IKEDA][1]['start']=='2027-01-13'
    assert parsed[TOY][0]['booking_start']=='2026-12-11'


def test_ambiguous_or_cancelled_rejected():
    f=new_fixtures()
    assert not a.parse(f[TOY].replace('2026年11月24日'.encode(),'不明'.encode()),TOY,NOW)
    assert not a.parse(f[EXPO].replace('観覧無料'.encode(),'開催中止のお知らせ'.encode()),EXPO,NOW)
    assert not a.parse(f[MALL].replace('当日分の参加券'.encode(),'事前予約'.encode()),MALL,NOW)
    assert not a.parse(f[MALL],'https://mitsui-shopping-park.com/lalaport/other/event/3697528.html',NOW)
    assert not a.parse(f[extra.IKEDA].replace('出入り自由'.encode(),'要事前予約'.encode()),extra.IKEDA,NOW)


def test_integrated_new_and_preexisting_formats(tmp_path):
    from test_weekly_v116 import MockFetcher, args
    registry=registry_for_pilot(sources(),True)
    db=connect(tmp_path/'crawl.sqlite3')
    fetcher=MockFetcher(fixtures() | new_fixtures())
    def forbidden(*_a,**_k):
        raise AssertionError('paid API called')
    result=weekly_v116.run(db,tmp_path,registry,args(production=True,max_queries=0,max_extract_calls=0,
                max_verify_calls=0,max_official=44),None,'gpt-5.4-mini',NOW,fetcher=fetcher,ask=forbidden,search_fn=forbidden)
    assert result['calls']=={'extract':0,'verify':0}
    assert result['coverage']['groups']['weekend']==6
    assert result['coverage']['groups']['booking_start']==3
    assert result['official_outcomes']['parsed']==9
    assert len(weekly.current_preview(tmp_path,NOW)['messages'])<=5


def test_parallel_detail_fetch_and_error():
    bodies=new_fixtures()
    def fetch(u):
        if u==TAK:
            raise ValueError('source unavailable')
        return bodies[u],{}
    outcomes=list(a.fetch_details(list(bodies),fetch,workers=6))
    assert len(outcomes)==len(bodies)
    assert {url for url,_,error in outcomes if error}=={TAK}
    assert all(content==bodies[url] for url,content,error in outcomes if not error)


def test_upgrade_retries_previous_unsupported(tmp_path):
    db=connect(tmp_path/'crawl.sqlite3')
    db.execute('CREATE TABLE official_attempts(url TEXT PRIMARY KEY,status TEXT,checked_at TEXT)')
    db.execute('INSERT INTO official_attempts VALUES (?,?,?)',(TAK,'unsupported_or_no_current_event',NOW.isoformat()))
    a.init(db)
    assert not db.execute('SELECT 1 FROM official_attempts WHERE url=?',(TAK,)).fetchone()
    db.execute('INSERT INTO official_attempts VALUES (?,?,?)',(TAK,'unsupported_or_no_current_event',NOW.isoformat()))
    a.init(db)
    assert db.execute('SELECT 1 FROM official_attempts WHERE url=?',(TAK,)).fetchone()
