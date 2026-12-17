"""Personal pilot: collect, check, preview, validate, and explicitly send."""
import argparse
import fcntl
import hashlib
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

from src import booking_portal, official_adapter, simple_pilot, watch, weekly_v116
from src.booking import booking_status
from src.delivery import send
from src.efficiency import compact_text
from src.integrated import page_text
from src.multi_crawl import sources
from src.navi import connect
from src.pipeline import ROOT, messages
from src.v1 import JST, coverage, registry_for_pilot, write_json

METHODS = {'official_structure', 'ai_live', 'unchanged_ai_verified'}


def digest(preview):
    data = {'date': preview['date'], 'created_at': preview['created_at'], 'messages': preview['messages']}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def current_preview(folder, now):
    preview = json.loads((folder/'simple-preview.json').read_text())
    report = json.loads((folder/'weekly-report.json').read_text())
    if (preview.get('release') != weekly_v116.RELEASE or not preview.get('production')
            or preview.get('status') != 'completed' or report.get('status') != 'completed'
            or report.get('release') != weekly_v116.RELEASE
            or report.get('created_at') != preview.get('created_at') or not report.get('manual_ready')
            or preview.get('date') != str(now.date())
            or not timedelta(0) <= now-datetime.fromisoformat(preview['created_at']) <= timedelta(hours=24)):
        raise ValueError('最新の実行結果がありません。run を実行してください。')
    events = preview.get('deliverable_events', [])
    if not events or not 2 <= len(preview.get('messages', [])) <= 5:
        raise ValueError('配信可能な確認済みイベントがありません。')
    for e in events:
        if (e.get('verification_method') not in METHODS or e.get('quality_state') != 'verified'
                or not timedelta(0) <= now-datetime.fromisoformat(e['last_checked']) <= timedelta(hours=24)
                or e['last_checked'][:10] != preview['date']):
            raise ValueError('未確認または古い情報が含まれています。再収集してください。')
    if any(booking_status(e,now)!=e.get('status') for e in events):
        raise ValueError('申込時刻を経過した候補があります。refresh を実行してください。')
    expected=messages(events,now.date())
    expected[0]['text']='【個人用試験・公式サイト確認済み候補のみ】\n'+expected[0]['text']
    if expected!=preview['messages']:
        raise ValueError('配信データと確認済みイベントが一致しません。')
    return preview


def refresh(folder, previous, registry, now, fetch):
    # Wednesday collection -> Thursday preparation: no discovery/AI calls.
    old_day=datetime.fromisoformat(previous['created_at'])
    if (previous.get('release')!=weekly_v116.RELEASE or not previous.get('production')
            or previous.get('status')!='completed' or not timedelta(0)<=now-old_day<=timedelta(hours=30)
            or now.date()-timedelta(days=1)>old_day.date()):
        raise ValueError('再確認する直近の統合プレビューがありません。run を実行してください。')
    from collections import defaultdict

    from src.navi import classify

    by_url=defaultdict(list)
    for event in previous.get('deliverable_events',[]):
        by_url[event['source_url']].append(event)
    result=[]
    checks=[]
    for url,items in by_url.items():
        try:
            if not simple_pilot.approved(url,registry,True):
                raise ValueError('source outside allowed scope')
            content,_headers=fetch(url)
            if content is None:
                raise ValueError('unexpected 304')
            parsed=official_adapter.parse(content,url,now) if any(e['verification_method']=='official_structure' for e in items) else []
            ai_items=[e for e in items if e.get('verification_method') in ('ai_live','unchanged_ai_verified')]
            body=None
            if ai_items:
                body=compact_text(page_text(content,url))
                if booking_portal.linked_form(content,url):
                    extra=booking_portal.supplement(url,content,fetch)
                    if extra and len(body)+len(booking_portal.block(extra))+200<=simple_pilot.MAX_CHARS:
                        body+=booking_portal.block(extra)
            for event in items:
                verified=None
                if event.get('verification_method')=='official_structure':
                    verified=next((e for e in parsed if e['id']==event['id']),None)
                elif (body and event.get('quality_state')=='verified' and event.get('verification_contract')==simple_pilot.CHECK_CONTRACT
                      and hashlib.sha256(body.encode()).hexdigest()==event.get('verified_source_digest')):
                    verified=dict(event,verification_method='unchanged_ai_verified',last_checked=now.isoformat(),last_check_result='unchanged_source')
                if verified:
                    verified['status']=verified['booking_status']=booking_status(verified,now)
                    result.append(verified)
                checks.append({'url':url,'id':event['id'],'status':'confirmed' if verified else 'changed_or_unconfirmed'})
        except (ValueError,requests.RequestException,OSError) as exc:
            checks.append({'url':url,'status':'failed','error':str(exc)[:150]})
    ids={e['id'] for group in classify(result,now.date()).values() for e in group}
    events=[e for e in result if e['id'] in ids]
    preview={'release':weekly_v116.RELEASE,'production':True,'status':'completed','created_at':now.isoformat(),
             'date':str(now.date()),'deliverable_events':events,'manual_ready':bool(events),'scheduled_ready':False,
             'coverage':coverage(events,now.date()),'calls':{'extract':0,'verify':0},'messages':messages(events,now.date()),
             'verification':checks}
    preview['messages'][0]['text']='【個人用試験・公式サイト確認済み候補のみ】\n'+preview['messages'][0]['text']
    report={k:v for k,v in preview.items() if k not in ('messages','deliverable_events')}
    report.update(mode='refresh',fixed_checked=0,search_attempts=0,run_estimated_yen=0,deliverable_count=len(events))
    for name,data in [('simple-preview.json',preview),('simple-report.json',preview),('weekly-report.json',report)]:
        write_json(folder/name,data)
    return preview


def show(preview):
    print(preview['messages'][0]['text'])
    for m in preview['messages'][1:]:
        print('\n【'+m['altText']+'】')
        for bubble in m['contents']['contents']:
            print('  '+' | '.join(c['text'] for c in bubble['header']['contents']))
            print('  '+' / '.join(c['text'] for c in bubble['body']['contents']))
            print('  '+bubble['footer']['contents'][0]['action']['uri'])
    print('\nReview SHA256:', digest(preview))


def deliver(folder, preview, reviewed, token, recipient, *, sender=send):
    if reviewed != digest(preview):
        raise ValueError('確認ハッシュが一致しません。preview の最新ハッシュを指定してください。')
    if not re.fullmatch(r'U[0-9a-fA-F]{32}', recipient or ''):
        raise ValueError('個人用 LINE_USER_ID が必要です。')
    fingerprint = hashlib.sha256(json.dumps([recipient,preview['date'],preview['messages']],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    path = folder/'weekly-send-ledger.json'
    ledger = json.loads(path.read_text()) if path.exists() else {}
    if fingerprint in ledger:
        raise ValueError('同一内容の送信済み、または送信結果不明。重複送信を防ぐため停止しました。')
    data = {'to': recipient, 'messages': preview['messages']}
    print('LINE validation HTTP',sender(data,token))
    # Register the attempt before calling the external API. With a timeout we
    # cannot assume it was not delivered; never retry automatically.
    ledger[fingerprint] = {'status':'attempted','at':datetime.now(JST).isoformat()}
    write_json(path,ledger)
    status = sender(data,token,validate_only=False)
    ledger[fingerprint]['status'] = 'sent'
    write_json(path,ledger)
    print('LINE push HTTP',status)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command',choices=['run','refresh','preview','validate','send'])
    p.add_argument('--personal-pilot',action='store_true')
    p.add_argument('--allow-paid',action='store_true')
    p.add_argument('--reviewed')
    p.add_argument('--folder',type=Path,default=ROOT/'data/pilot')
    p.add_argument('--max-fixed',type=int,choices=range(101),default=100)
    p.add_argument('--max-official',type=int,choices=range(2,81),default=80)
    p.add_argument('--max-queries',type=int,choices=range(7),default=1)
    p.add_argument('--max-pages',type=int,choices=range(1,41),default=24)
    p.add_argument('--max-extract-calls',type=int,choices=range(11),default=5)
    p.add_argument('--max-verify-calls',type=int,choices=range(11),default=6)
    p.add_argument('--run-limit-yen',type=int,choices=range(1,181),default=60)
    args=p.parse_args()
    load_dotenv(ROOT/'.env')
    now=datetime.now(JST)
    folder=args.folder
    folder.mkdir(parents=True,exist_ok=True)
    if not args.personal_pilot:
        p.error('個人用試験のみ。--personal-pilot を指定してください。')
    try:
        with (folder/'.unified.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if args.command=='refresh':
                prior=json.loads((folder/'simple-preview.json').read_text())
                registry=registry_for_pilot(sources(),True)
                for name in ('weekly-report.json','simple-report.json','simple-preview.json'):
                    write_json(folder/name,{'status':'running','release':weekly_v116.RELEASE,'created_at':now.isoformat()})
                result=refresh(folder,prior,registry,now,watch.Fetcher(registry,True).fetch)
                if result['manual_ready']:
                    show(current_preview(folder,datetime.now(JST)))
                else:
                    print('再確認で配信候補なし。run で新規収集してください。')
                return
            if args.command != 'run':
                preview=current_preview(folder,now)
                if args.command=='preview':
                    show(preview)
                elif args.command=='validate':
                    print('LINE validation HTTP',send({'messages':preview['messages']},os.getenv('LINE_CHANNEL_ACCESS_TOKEN')))
                else:
                    deliver(folder,preview,args.reviewed,os.getenv('LINE_CHANNEL_ACCESS_TOKEN'),os.getenv('LINE_USER_ID'))
                return
            key=os.getenv('OPENAI_API_KEY')
            model=os.getenv('OPENAI_MODEL') or weekly_v116.MODELS[0]
            if args.allow_paid:
                if not key or model not in weekly_v116.MODELS:
                    p.error('有料モードには API key と対応モデルが必要です。')
            else:
                args.max_queries=args.max_extract_calls=args.max_verify_calls=0
            args.production=True
            registry=registry_for_pilot(sources(),True)
            if not registry:
                p.error('利用可能な情報源なし')
            prior_coverage=None
            previous=folder/'weekly-report.json'
            if previous.exists():
                try:
                    last=json.loads(previous.read_text())
                    if last.get('status')=='completed' and isinstance(last.get('coverage'),dict):
                        prior_coverage=last['coverage']
                except (ValueError,OSError):
                    pass
            for name in ('weekly-report.json','simple-report.json','simple-preview.json'):
                write_json(folder/name,{'status':'running','release':weekly_v116.RELEASE,'created_at':now.isoformat()})
            with connect(folder/'crawl.sqlite3') as db:
                report=weekly_v116.run(db,folder,registry,args,key,model,now,reviewed_path=ROOT/'config/reviewed_discoveries_v119.json',prior_coverage=prior_coverage)
            print(json.dumps({k:report.get(k) for k in ('release','fixed_checked','fixed_outcomes','official_structure_count',
                'unchanged_ai_verified_count','official_outcomes','coverage','coverage_gap','discovery','calls','pending_count','run_estimated_yen','reserved_yen','monthly_remaining_estimate_yen','manual_ready')},ensure_ascii=False,indent=2))
            if report.get('manual_ready'):
                show(current_preview(folder,datetime.now(JST)))
            else:
                print('配信候補なし。weekly-report.json で失敗・未対応・予算残を確認してください。')
    except (OSError,ValueError,KeyError,TypeError,requests.RequestException) as exc:
        p.exit(1,f'処理停止: {type(exc).__name__}: {str(exc)[:180]}\n')


if __name__=='__main__':
    main()
