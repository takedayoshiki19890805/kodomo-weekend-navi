
import pytest
from test_simple_pilot import NOW, record
from test_weekly_v116 import LIST, REGISTRY, A, B, C, MockFetcher, args, listing, setup

from src import simple_pilot, watch, weekly_v116
from src.pipeline import messages


@pytest.mark.parametrize(('label','expected'), [
    ('イベント 【終了しました】親子工作', 'explicit_event_ended'),
    ('イベント キッズランド 期間：2026.11.28～2026.11.29 終了しました', 'explicit_event_ended'),
    ('開催期間：2026.11.28～2026.11.29 親子工作', 'explicit_event_period_past'),
    ('申込期間：2026.11.28～2026.11.29 親子工作', None),
    ('親子工作 受付終了しました', None),
    ('親子工作 開催期間：2026.12.20～2027.01.05', None),
    ('2026/11/06 更新 親子工作', None),
    ('開催期間：11月28日～11月29日', None),
    ('お買物券プレゼントキャンペーン', 'shopping_promotion'),
    ('購入者限定 工作体験', None),
])
def test_defer_only_demonstrably_outdated_or_commercial(label, expected):
    assert watch.task_window(A, label, NOW.date()) == expected


def test_deferred_events_reactivate_on_changed_label(tmp_path):
    db = setup(tmp_path)
    f = MockFetcher({LIST: listing((A, 'イベント【終了しました】親子工作'))})
    watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    assert A not in {r['url'] for r in watch.backlog(db, REGISTRY, True, {}, NOW)}
    f.content[LIST] = listing((A, '親子工作 2027年1月9日開催'))
    watch.scan(db, REGISTRY, True, NOW, f.fetch, 10)
    assert A in {r['url'] for r in watch.backlog(db, REGISTRY, True, {}, NOW)}


def test_incomplete_booking_details_ranked_once_and_resolve_rich_label(tmp_path):
    db = setup(tmp_path)
    title = '冬休み親子科学実験教室'
    event = simple_pilot.canonical(record(title=title, booking_start=None, booking_end=None), LIST, NOW)
    simple_pilot.store_page(db, LIST, 'old', [event], NOW)
    catalog = {'sites':[{'seed':LIST,'watch_listing':True,'links':[
        {'url':A,'label':'2027年1月5日 イベント '+title+' 参加者募集'},
        {'url':B,'label':'別の親子イベント'}]}]}
    assert simple_pilot.detail_url(event, catalog, REGISTRY, True) == A
    info = watch.queue_booking_details(db, catalog, REGISTRY, True, NOW)
    assert info == {'eligible_detail_urls':1,'promoted':1}
    assert watch.backlog(db, REGISTRY, True, {}, NOW)[0]['url'] == A
    simple_pilot.store_page(db, A, 'detail', [], NOW)
    watch.finish(db,[{'url':A,'status':'extracted'}])
    assert watch.queue_booking_details(db,catalog,REGISTRY,True,NOW)['promoted'] == 0
    assert watch.backlog(db,REGISTRY,True,{},NOW) == []


def test_ambiguous_detail_and_no_reservation_are_not_queued(tmp_path):
    db=setup(tmp_path)
    title='冬休み親子科学実験教室'
    event = simple_pilot.canonical(record(title=title,booking_start=None,booking_end=None),LIST,NOW)
    simple_pilot.store_page(db,LIST,'old',[event],NOW)
    catalog={'sites':[{'seed':LIST,'watch_listing':True,'links':[
        {'url':A,'label':title+' 第一部'}, {'url':B,'label':title+' 第二部'}]}]}
    assert watch.queue_booking_details(db,catalog,REGISTRY,True,NOW)['promoted']==0
    other = simple_pilot.canonical(record(title=title,booking_start=None,booking_end=None,reservation_type='none'), LIST,NOW)
    simple_pilot.store_page(db,LIST,'old2',[other],NOW)
    catalog['sites'][0]['links'].pop()
    assert watch.queue_booking_details(db,catalog,REGISTRY,True,NOW)['promoted']==0


def test_unchanged_listing_missing_booking_enrichment_real_pipeline(tmp_path):
    db=setup(tmp_path)
    title='冬休み親子科学実験教室'
    f=MockFetcher({LIST:listing((A,title),(B,'別の親子工作')), A:listing((C,'申込案内'))})
    watch.scan(db,REGISTRY,True,NOW,f.fetch,10)
    watch.finish(db,[{'url':u,'status':'extracted'} for u in (LIST,B)])
    raw=record(title=title,booking_start=None,booking_end=None)
    simple_pilot.store_page(db,LIST,'old',[simple_pilot.canonical(raw,LIST,NOW)],NOW)
    assert not simple_pilot.select_candidates([simple_pilot.canonical(raw,LIST,NOW)],NOW.date())
    f.conditional=True
    f.log.clear()
    def ai(_db,meter,_key,_model,_prompt,data,_schema,kind):
        assert meter.reserve(kind,12)
        meter.settle({'input_tokens':100,'output_tokens':100})
        confirmed=record(title=title)
        if kind=='simple_extract':
            assert data['sources'][0]['url']==A
            return {'completed_sources':[0], 'events':[{'source_index':0,**confirmed}]}
        assert data['url']==A
        return {'checks':[{'candidate_index':0,'decision':'confirmed','event':confirmed,'reason':'確認'}]}
    out=weekly_v116.run(db,tmp_path,REGISTRY,args(),'test','gpt-5.4-mini',NOW,fetcher=f,ask=ai)
    assert out['booking_detail_queue']['promoted']==1
    assert out['coverage']['groups']['booking_start']==1
    assert out['calls']=={'extract':1,'verify':1}
    assert out['fixed_outcomes']=={'not_modified':1}
    f.log.clear()
    next_out=weekly_v116.run(db,tmp_path,REGISTRY,args(),'test','gpt-5.4-mini',NOW,fetcher=f,ask=ai)
    assert next_out['calls']=={'extract':0,'verify':1}
    assert f.log==[(LIST,{'If-None-Match':'"v1"'}),(A,None)]


def test_render_display_title_and_card_limit():
    title='クリスティーナ先生・アビー先生・ポッター先生'
    assert simple_pilot.display_title({'title':title,'summary':'小学生向け英語ゲーム・英会話体験です。2回開催。'})=='小学生向け英語ゲーム・英会話体験です'
    assert simple_pilot.display_title({'title':'先生と作る工作','summary':'親子で楽しい'})=='先生と作る工作'
    events=[simple_pilot.canonical(record(title=f'親子工作{i}',start='2026-12-19',end='2026-12-19',
                                          event_dates=['2026-12-19'],reservation_type='none',
                                          booking_start=None,booking_end=None),A,NOW) for i in range(11)]
    output=messages(events,NOW.date())
    assert '今週末: 11件' in output[0]['text'] and '件表示' not in output[0]['text']
    assert len(output[1]['contents']['contents'])==11
