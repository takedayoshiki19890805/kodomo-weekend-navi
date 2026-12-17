"""Integrated personal pilot. Dry plan by default; paid collection and push explicit."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from src.budget import Budget
from src.delivery import send
from src.dynamic_search import merge_candidates, search
from src.history import scores
from src.integrated import collect, source_for
from src.multi_crawl import deduplicate, run, sources
from src.navi import classify, connect
from src.open_import import CATALOG, collect_open
from src.pilot_delivery import prepare
from src.pipeline import ROOT, messages
from src.run import CITIES, plan

JST = ZoneInfo('Asia/Tokyo')
MUNICIPAL = dict(zip(CITIES, ('www.city.suita.osaka.jp', 'www.city.settsu.osaka.jp',
    'www.city.ibaraki.osaka.jp', 'www.city.takatsuki.osaka.jp', 'www.city.toyonaka.osaka.jp',
    'www.city.minoh.lg.jp', 'www.city.ikeda.osaka.jp', 'www.town.shimamoto.lg.jp',
    'www.town.toyono.osaka.jp', 'www.town.nose.osaka.jp'), strict=True))


def registry_for_pilot(registry, enabled):
    return [{**s, 'approved': True} for s in registry if s.get('approved') or enabled]


def dynamic_registry(candidates, registry, pilot):
    result = list(registry)
    if not pilot:
        return result
    hosts = {host: city for city, host in MUNICIPAL.items()}
    for c in candidates:
        url = c['url']
        p = urlsplit(url)
        if p.scheme != 'https' or p.username or p.password or p.fragment:
            continue
        matched = next((s for s in registry if urlsplit(s['url']).netloc == p.netloc
                        and (not s.get('scope') or p.path.startswith(s['scope']))), None)
        if p.netloc in hosts or matched is not None:
            result.append({'approved': True, 'url': url, 'approved_urls': [url],
                           'city': (matched or {}).get('city'), 'detail_pattern': '', 'pilot_only': True})
    return result


def coverage(events, today):
    groups = classify(events, today)
    return {'cities': {c: sum(e.get('city') == c for e in events) for c in CITIES},
            'groups': {k: len(v) for k, v in groups.items()},
            'age_unknown': sum(not e.get('age') for e in events),
            'preschool_mentions': sum(any(w in (e.get('age') or '') for w in ('幼児', '親子', '未就学', '3歳', '4歳', '5歳', '6歳')) for e in events)}


def next_query(today, events, seen, history):
    base = plan(today, events, history)
    sat = today + timedelta(days=(5-today.weekday()) % 7)
    period = f'{sat} {sat + timedelta(days=1)}'
    next_mon = sat + timedelta(days=2)
    next_sun = next_mon + timedelta(days=6)
    base[2] = f"北摂 親子 子供 予約受付開始 {next_mon}〜{next_sun} 今後90日開催 公式"
    base[3] = f"北摂 親子 子供 申込締切 {next_mon}〜{next_sun} 今後90日開催 公式"
    extra = [f'北摂 大阪 {period} 2歳 3歳 4歳 5歳 6歳 親子 工作 自然体験',
             f'北摂 大阪 {today} から90日以内 科学 鉄道 スポーツ 食育 子供 予約']
    # Base queries first, then age/category gaps, then all municipalities.
    groups = [f'{" ".join(CITIES[i:i+3])} {period} 親子 イベント 予約' for i in range(0, len(CITIES), 3)]
    if coverage(events, today)['preschool_mentions'] >= 5:
        extra = extra[1:] + extra[:1]
    ordered = [*base[:4], f"北摂 親子 体験 現在予約受付中 {today} 今後90日 公式", *groups, *extra, *base[4:]]
    return next((q for q in ordered if q not in seen), None)


def planned_queries(today, limit):
    seen = []
    for _ in range(limit):
        q = next_query(today, [], set(seen), {})
        if q is None:
            break
        seen.append(q)
    return seen


def write_json(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    temp.replace(path)


def collect_all(db, today, registry, key, model, *, pilot=False, max_queries=10, allowance=800, folder):
    budget = Budget(db, today.strftime('%Y-%m'), allowance)
    errors, reports, extraction = [], [], []
    try:
        events, open_counts = collect_open(db, today)
    except (ValueError, requests.RequestException, KeyError, TypeError, OSError) as exc:
        events, open_counts = [], {}
        errors.append('open_data: ' + type(exc).__name__)
    fixed, fixed_report = run(db, [s for s in registry if s.get('detail_pattern')], True, key, model, 30, 8, 60, budget=budget)
    events = deduplicate(events + fixed)
    seeds = [{'url': s['url']} for s in registry if not s.get('detail_pattern')]
    active = dynamic_registry(seeds, registry, pilot)
    more, rows = collect(db, seeds, active, key, model, today.strftime('%Y-%m'), max_calls=4, month_limit=60, budget=budget)
    events = deduplicate(events + more)
    extraction.extend(rows)
    ledger = folder / 'search-history.jsonl'
    history = scores(ledger, today)
    seen = set()
    for _ in range(max_queries):
        q = next_query(today, events, seen, history)
        if not q or sum(r['tool_calls'] for r in reports) >= 20 or not budget.reserve('search', 30):
            break
        seen.add(q)
        print(f'[動的検索 {len(seen)}/{max_queries}] {q} / 予約額 {budget.reserved}円', flush=True)
        try:
            item = search(q, key, os.getenv('OPENAI_SEARCH_MODEL') or model)
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            errors.append('search: ' + type(exc).__name__)
            break
        reports.append(item)
        candidates = merge_candidates(reports)
        new = [c for c in candidates if c['url'] not in {r['url'] for r in extraction if r.get('status') != 'budget_skipped'}]
        active = dynamic_registry(new, active, pilot)
        before = {e['id'] for e in events}
        more, rows = collect(db, new, active, key, model, today.strftime('%Y-%m'), max_calls=4, month_limit=60, budget=budget)
        extraction.extend(rows)
        events = deduplicate(events + more)
        with ledger.open('a') as stream:
            stream.write(json.dumps({'date': str(today), **item, 'verified_events': len({e['id'] for e in events} - before)}, ensure_ascii=False) + '\n')
    candidates = merge_candidates(reports)
    clean = prepare([e for e in events if e.get('city') in CITIES and e.get('end', e.get('start')) and (e.get('end') or e['start']) >= str(today)], today,
                    url_check=lambda u: u == CATALOG or source_for(u, active) is not None)
    result = messages(clean, today)
    result[0]['text'] = '【個人用試験配信】公式情報をご確認ください。\n' + result[0]['text']
    if any(e.get('source_kind') == 'open_data' or e.get('source_url') == CATALOG for e in clean):
        result[0]['text'] += '\n出典：大阪府 イベント一覧（CC BY 4.0、加工）\n' + CATALOG
    return {'date': str(today), 'events': clean, 'messages': result, 'coverage': coverage(clean, today),
            'fixed': fixed_report, 'open_data': open_counts, 'search': reports, 'extraction': extraction,
            'candidates': candidates, 'errors': errors, 'reserved_yen': budget.reserved, 'allowance_yen': allowance,
            'estimated_only': True, 'pilot': pilot}


def digest(messages_):
    return hashlib.sha256(json.dumps(messages_, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def deliver_snapshot(snapshot, now, folder, *, push=False, reviewed=None, scheduled=False):
    if not snapshot.get('events') or len(snapshot['messages']) < 2:
        raise ValueError('No deliverable event cards')
    created = datetime.fromisoformat(snapshot['created_at'])
    if not timedelta(0) <= now - created <= timedelta(hours=36):
        raise ValueError('Snapshot expired')
    if push and not scheduled and reviewed != digest(snapshot['messages']):
        raise ValueError('Review hash mismatch')
    if scheduled and snapshot.get('release') in ('1.0.11', '1.0.12') and not snapshot.get('scheduled_ready'):
        raise ValueError('Collection incomplete or insufficient fresh coverage; manual review required')
    if scheduled and (now.weekday() != 3 or created.date() != now.date() - timedelta(days=1)):
        raise ValueError('Scheduled push requires Wednesday snapshot and Thursday delivery')
    recipient = os.getenv('LINE_USER_ID', '')
    if not recipient.startswith('U'):
        raise ValueError('Missing LINE_USER_ID')
    token = os.getenv('LINE_CHANNEL_ACCESS_TOKEN')
    data = {'to': recipient, 'messages': snapshot['messages']}
    print('LINE validation HTTP', send(data, token))
    if push:
        marker = folder / ('sent-' + str(now.date()) + '.json')
        if marker.exists():
            raise ValueError('Delivery already attempted today; inspect marker before retry')
        with marker.open('x') as stream:
            json.dump({'status': 'attempted', 'hash': digest(snapshot['messages'])}, stream)
        status = send(data, token, validate_only=False)
        write_json(marker, {'status': 'sent', 'http': status})
        print('LINE push HTTP', status)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['plan', 'collect', 'validate', 'send', 'scheduled-send', 'replay'])
    p.add_argument('--allow-paid', action='store_true')
    p.add_argument('--personal-pilot', action='store_true', help='Provisional public official source policy; not legal clearance')
    p.add_argument('--max-queries', type=int, choices=range(17), default=10)
    p.add_argument('--allowance', type=int, choices=range(1, 1001), default=800)
    p.add_argument('--reviewed')
    p.add_argument('--folder', type=Path, default=ROOT / 'data/pilot')
    args = p.parse_args()
    load_dotenv(ROOT / '.env')
    now = datetime.now(JST)
    registry = registry_for_pilot(sources(), args.personal_pilot)
    if args.command == 'plan':
        from src.quality_v109 import gap_query
        queries = []
        for _ in range(args.max_queries):
            query = gap_query(now.date(), [], set(queries))
            if not query:
                break
            queries.append(query)
        print(json.dumps({'fixed': [s['url'] for s in registry], 'queries': queries, 'allowance': args.allowance}, ensure_ascii=False, indent=2))
        return
    args.folder.mkdir(parents=True, exist_ok=True)
    path = args.folder / 'v1-preview.json'
    if args.command == 'replay':
        old = json.loads(path.read_text())
        events = prepare(old['events'], datetime.fromisoformat(old['date']).date(), url_check=lambda u: u.startswith('https://'))
        result = {'date': old['date'], 'events': events, 'coverage': coverage(events, datetime.fromisoformat(old['date']).date()), 'messages': messages(events, datetime.fromisoformat(old['date']).date())}
        write_json(args.folder / 'v1-replay.json', result)
        print(json.dumps(result['coverage'], ensure_ascii=False, indent=2))
        return
    if args.command == 'collect':
        if not args.allow_paid or not os.getenv('OPENAI_API_KEY'):
            p.error('Requires --allow-paid and OPENAI_API_KEY')
        with connect(args.folder / 'crawl.sqlite3') as db:
            snapshot = collect_all(db, now.date(), registry, os.environ['OPENAI_API_KEY'], os.getenv('OPENAI_MODEL') or 'gpt-5.4-mini', pilot=args.personal_pilot, max_queries=args.max_queries, allowance=args.allowance, folder=args.folder)
        snapshot['created_at'] = datetime.now(JST).isoformat()
        write_json(path, snapshot)
        print(json.dumps(snapshot['coverage'], ensure_ascii=False, indent=2))
        print('Reserved yen:', snapshot['reserved_yen'], 'Review SHA256:', digest(snapshot['messages']))
        print(path)
    else:
        state = args.folder / 'unified-run.json'
        if state.exists() and json.loads(state.read_text()).get('status') != 'completed':
            p.error('Latest unified collection did not complete; do not send an old preview')
        deliver_snapshot(json.loads(path.read_text()), now, args.folder, push=args.command != 'validate', reviewed=args.reviewed, scheduled=args.command == 'scheduled-send')


if __name__ == '__main__':
    main()
