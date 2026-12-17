"""Regression fixtures based on the publicly visible official layouts."""
from datetime import date, timedelta

from test_weekly_v121 import NOW
from test_weekly_v123 import fields, html, table

from src import official_adapter as a
from src import watch
from src.navi import classify, connect
from src.simple_pilot import init

MALL='https://qs-mall.jp/minoh/event/detail/1972'
TOYONO='https://www.town.toyono.osaka.jp/jubel-hall/event/page008418.html'
TOYONAKA='https://www.city.toyonaka.osaka.jp/event/test.html'
EXPO='https://www.expo70-park.jp/event/78955/'


def test_mall_event_two_days_mixed_prices():
    body=html('サンタとクリスマス体験','<p>〖開催期間〗2026年12月19日(土)〜2026年12月20日(日)</p>'
        '<p>〖実施場所〗EAST棟1F</p><p>〖対象〗中学生以下のお子様</p>'
        '<p>〖コンテンツ内容〗撮影会・参加無料・当日配布整理券あり。他の企画はレシート条件あり。</p>')
    e=a.parse(body,MALL,NOW)[0]
    assert e['city']=='箕面市' and e['event_dates']==['2026-12-19','2026-12-20']
    assert e['price']=='無料企画あり・企画別条件あり'
    assert not a.parse(body.replace('20日(日)'.encode(),'20日(土)'.encode()),MALL,NOW)
    assert not a.parse(body.replace('当日配布整理券あり'.encode(),'事前予約必須・当日配布整理券あり'.encode()),MALL,NOW)


def test_free_quota_closed_does_not_mean_paid_tickets_closed():
    body=html('2026年12月20日(日) クリスマスコンサート','<p>親子でサンタと音楽鑑賞</p>'
        '<p>日時=2026年12月20日(日) 11:00開演(開場10:30)</p><p>場所＝ユーベルホール</p>'
        '<p>チケット発売中</p><p>18歳以下の方の無料招待枠は定員に達しました。</p><h2>お問い合わせ</h2>')
    e=a.parse(body,TOYONO,NOW)[0]
    assert e['city']=='豊能町' and e['status']=='open' and e['price']=='有料券・無料招待枠終了'
    assert e['time_slots']==[{'start':'11:00','end':None}]
    assert not a.parse(body.replace('チケット発売中'.encode(),'チケット発売中止'.encode()),TOYONO,NOW)
    assert not a.parse(body.replace('チケット発売中'.encode(),'チケット発売中・満席となりました'.encode()),TOYONO,NOW)


def test_relative_start_unique_sessions_and_no_fake_open():
    body=html('ドラムを叩こう！毎月1回','<p>更新日：2026年11月19日</p>'+fields({
        '日程':'令和8年（2026年）12月20日（日曜） 令和9年（2027年）1月17日（日曜）・2月21日（日曜）',
        '場所':'音楽室','対象':'小学生から高校生','費用':'無料',
        '申込み・お問い合わせ':'各開催日の2週間前の10時から申込み開始。先着順。'}))
    events=a.parse(body,TOYONAKA,NOW)
    assert [e['booking_start'] for e in events]==['2026-12-06','2027-01-03','2027-02-07']
    assert [e['status'] for e in events]==['unknown','upcoming','upcoming']
    assert not a.parse(body.replace('2月21日（日曜）'.encode(),'2月21日（月曜）'.encode()),TOYONAKA,NOW)


def test_labelled_booking_window_excludes_results_and_opening_hours():
    book='申込み受付期間：1月23日（土）10:00～1月31日（日）終日 申込み方法：電話（10:00～16:00） 抽選結果：2月4日（木）'
    result=a.booking(book,date(2027,2,13))
    assert result['booking_start']=='2027-01-23'
    assert result['booking_end']=='2027-01-31'
    assert result['booking_start_time']=='10:00' and result['booking_end_time'] is None
    assert result['booking_method']=='lottery'
    assert a.booking('電話にて先着順で申込み受付中 電話受付は平日9時から17時まで',date(2026,12,22))['status']=='open'
    assert a.booking('受付中止',date(2026,12,22)) is None


def test_explicit_science_deadline_and_yearless_title_confirmed():
    body=html('未来の科学者 サイエンス冬の陣（1月5日）','<p>更新日：2026年11月22日</p>'+table({
        '日時':'令和9年(2027年)1月5日(火曜) 10時から11時30分','場所':'文化センター',
        '対象・定員':'小学生 50人','費用':'無料','申込み':'令和8年（2026年）12月23日（水曜）までに電子申込。多数の場合は抽選。'}))
    e=a.parse(body,TOYONAKA,NOW)[0]
    assert e['booking_end']=='2026-12-23'
    assert classify([e],NOW.date())['booking_end']==[e]
    body=html('1歳以上対象 おやこdeあそぼう（12月22日）','<p>更新日：2026年12月10日</p>'+fields({
        '日時':'12月22日（火曜）10時30分から12時','場所':'公民館','対象':'1歳以上の就学前の子どもと保護者',
        '申込み':'電話にて先着順で申込み受付中'}))
    e=a.parse(body,TOYONAKA,NOW)[0]
    assert e['start']=='2026-12-22' and e['status']=='open'


def test_unsafe_legacy_urls_and_not_found_backoff(tmp_path):
    db=connect(tmp_path/'db.sqlite3')
    init(db)
    watch.init(db)
    a.init(db)
    bad=TOYONAKA+'?_previewDate_=null&revision=0&viewForce=1'
    watch.pending(db,bad,'detail',200,NOW)
    watch.pending(db,TOYONAKA,'detail',200,NOW)
    db.execute('INSERT INTO official_attempts VALUES (?,?,?)',(TOYONAKA,'not_found',NOW.isoformat()))
    registry=[{'url':'https://www.city.toyonaka.osaka.jp/event/','scope':'/event/','approved':True}]
    assert not watch.backlog(db,registry,True,{},NOW)
    assert db.execute('SELECT last_error FROM watch_pending WHERE url=?',(bad,)).fetchone()[0]=='unsafe_or_preview_url'
    assert [r['url'] for r in watch.backlog(db,registry,True,{},NOW+timedelta(days=29))]==[TOYONAKA]
    watch.pending(db,TOYONAKA,'detail',200,NOW+timedelta(hours=1),changed=True)
    assert [r['url'] for r in watch.backlog(db,registry,True,{},NOW+timedelta(hours=1))]==[TOYONAKA]


def test_settsu_library_monthly_does_not_merge_adult_and_child_sessions():
    from src.official_library import SETTSU_LIBRARY

    def rows(facility,events):
        return f'<h3>{facility} 催し一覧</h3><p>2026年12月</p><table><tr><th>行事名</th><th>日 時</th><th>場 所</th></tr>'+''.join(
            '<tr><td>'+t+'</td><td>'+d+'</td><td>'+v+'</td></tr>' for t,d,v in events)+'</table>'
    body=html('図書館カレンダー',
        rows('摂津市民図書館',[
            ('映画会','毎週日曜日子ども向け 午前10時30分～ 大人向け：午後1時30分～ 12月の開催日 6日・13日・20日・27日','3階 大会議室'),
            ('おはなし玉手箱','毎週土曜日 午後3時～ 30分程度 12月の開催日 5日・19日・26日 ※12日は特別おはなし会','1階 絵本コーナー')])+
        rows('鳥飼図書センター',[
            ('絵本と紙芝居のおはなし会','毎週土曜日 午後2時30分～ 20分程度 12月の開催日 5日・12日・26日 19日は別イベント','1階 児童コーナー'),
            ('映画会','毎週日曜日 午後1時30分～ 12月の開催日 6日（大人向け）13日・20日・27日（子ども向け）','（大人向け）3階 会議室 （子ども向け）1階 児童コーナー'),
            ('クリスマスおはなし会','日時：12月19日（土） 13時30分～15時 内容：折り紙工作 対象:小学生以下 定員：10名（当日先着順）','3階 会議室')]))
    events=a.parse(body,SETTSU_LIBRARY,NOW)
    weekend=classify(events,NOW.date())['weekend']
    assert len(weekend)==4
    assert {e['title'] for e in weekend}=={'映画会（子ども向け）','おはなし玉手箱','クリスマスおはなし会'}
    films=[e for e in weekend if e['title'].startswith('映画会')]
    assert sorted(e['time_slots'][0]['start'] for e in films)==['10:30','13:30']
    assert all('大人向け' not in e['venue'] for e in films)
    assert not any(e['title']=='絵本と紙芝居のおはなし会' for e in weekend)
    assert not a.parse(body.replace('2026年12月'.encode(),'2025年12月'.encode()),SETTSU_LIBRARY,NOW)


def test_actual_backlog_noise_labels():
    for label,reason in [
        ('12月19日は、図書館休館日です。','closure_notice'),
        ('和菓子販売催事 開催！','shopping_promotion'),
        ('日本酒列車を運行します','adult_or_caregiver_program'),
        ('放課後こどもクラブ 新規・継続 入会手続きについて','enrollment_notice')]:
        assert watch.task_window(TOYONAKA,label,NOW.date())==reason
    assert watch.task_window(TOYONAKA,'サンタと親子工作体験',NOW.date()) is None
