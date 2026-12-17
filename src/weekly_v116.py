"""Integrated weekly pilot: fixed-list diff, discovery, cumulative DB and live LINE preview."""
import argparse
import fcntl
import json
import os
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import requests
from dotenv import load_dotenv

from src import booking_portal, official_adapter, simple_pilot, watch
from src.dynamic_search import merge_candidates, search
from src.efficiency import compact_text
from src.integrated import page_text
from src.meter import Meter
from src.multi_crawl import sources
from src.navi import connect
from src.official_extra import IKEDA
from src.official_library import SETTSU_LIBRARY
from src.pipeline import ROOT
from src.unified import record_usage
from src.v1 import CITIES, JST, planned_queries, registry_for_pilot, write_json

RELEASE = '1.1.3-weekly'
SEARCH_RESERVE = 30
MODELS = ('gpt-5.4-mini', 'gpt-5.4-mini-2026-03-17')


def import_discoveries(db, folder, registry, pilot, now):
    """One-time migration of prior search URLs, not prior extraction contents."""
    if db.execute("SELECT 1 FROM watch_meta WHERE key='search_import_v1'").fetchone():
        return
    hits = []
    reports = []
    for name in ('dynamic-candidates.json', 'dynamic-search.json', 'unified-search.json', 'unified-report.json'):
        path = folder/name
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                data = data.get('search') or data.get('searches') or data.get('candidates') or []
            if isinstance(data, list):
                hits.extend(c for c in data if isinstance(c, dict) and isinstance(c.get('url'), str))
                reports.extend(r for r in data if isinstance(r, dict) and 'query' in r)
        except (ValueError, OSError):
            continue
    hits.extend(merge_candidates(reports))
    watch.ingest_hits(db, hits, registry, pilot, now)
    with db:
        db.execute("INSERT INTO watch_meta VALUES ('search_import_v1','done')")


def import_reviewed_discoveries(db, registry, pilot, now, path=None):
    """One-time intake of independently researched official URLs, not event records."""
    marker = 'reviewed_discovery_119'
    if db.execute('SELECT 1 FROM watch_meta WHERE key=?', (marker,)).fetchone():
        return 0
    path = path or ROOT/'config/reviewed_discoveries_v119.json'
    if not path.exists():
        return 0
    rows=json.loads(path.read_text())
    accepted=0
    with db:
        for raw in rows:
            if raw.get('valid_until') and raw['valid_until']<str(now.date()):
                continue
            url=watch.safe_url(raw.get('url',''))
            if not url or not watch.site_scope(url,registry,pilot):
                continue
            watch.ingest_hits(db,[raw],registry,pilot,now)
            if raw.get('priority') and not watch.known_listing(db,url):
                watch.pending(db,url,'detail',watch.BOOKING_PRIORITY+10,now)
            accepted+=1
        db.execute('INSERT INTO watch_meta VALUES (?,?)',(marker,'done'))
    return accepted



def query_plan(db, now, count, prior_coverage=None):
    if not count:
        return []
    # Rotate across booking, weekend, geography and age terms rather than
    # spending every week's single query on the same first search.
    queries = planned_queries(now.date(), 10)
    monday = now.date()-timedelta(days=now.weekday())+timedelta(days=7)
    sunday = monday+timedelta(days=6)
    phrase = f'{monday.year}年{monday.month}月{monday.day}日〜{sunday.month}月{sunday.day}日'
    queries[2] = f'北摂 大阪 親子 子供 参加募集 申込開始 受付開始 {phrase} 今後90日開催 主催者公式'
    queries[3] = f'北摂 大阪 親子 子供 申込締切 受付終了 {phrase} 今後90日開催 主催者公式'
    order = [2, 3, 0, 1, 4, 5, 6, 7, 8, 9]
    queries = [queries[i] for i in order if i < len(queries)]
    cursor = db.execute("SELECT value FROM watch_meta WHERE key='query_cursor'").fetchone()
    offset = int(cursor[0]) if cursor else 0
    # The prior run's DB exposes a genuine coverage gap, not a reason to
    # perform the same broad reservation search every time.
    records = [simple_pilot.candidate_view(json.loads(p)) for p, in db.execute('SELECT payload FROM simple_events')]
    active = [e for e in records if simple_pilot.suitable(e) and e.get('quality_state') != 'rejected'
              and (e.get('end') or e.get('start') or '') >= str(now.date())]
    no_start = active and not any(str(monday) <= (e.get('booking_start') or '') <= str(sunday)
                                  and e.get('status') not in ('ended','cancelled','full') for e in active)
    if no_start and offset % 3 == 2:
        regions = sorted(CITIES, key=lambda city: sum(e['city'] == city for e in active))
        queries[offset % len(queries)] = (f'{" ".join(regions[:3])} {now.year}年{now.month}月 広報 公民館 子育て支援センター '
                                          f'次月開催 親子イベント 申込開始 {phrase}。自治体広報や施設一覧で催し名を見つけ、公式の個別ページを探す。')
    elif no_start and offset % 3 == 1:
        regions = sorted(CITIES, key=lambda city: sum(e['city'] == city for e in active))
        queries[offset % len(queries)] = (f'{" ".join(regions[:3])} 親子 子ども 児童館 図書館 民間施設 参加募集 '
                                           f'予約受付開始 申込開始 {phrase} 公式 具体的な募集開始日があるイベント')
    if prior_coverage:
        groups=prior_coverage.get('groups',{})
        cities=prior_coverage.get('cities',{})
        missing=sorted(CITIES,key=lambda c:(cities.get(c,0),CITIES.index(c)))
        region=' '.join(missing[(offset//2)%max(1,len(missing)-2):][:3])
        sat=now.date()-timedelta(days=now.weekday())+timedelta(days=5)
        if offset%2==0 and groups.get('weekend',0)<8:
            queries[offset % len(queries)]=(f'{region} {sat.year}年{sat.month}月{sat.day}日・{(sat+timedelta(days=1)).month}月{(sat+timedelta(days=1)).day}日 '
                '親子 子ども イベント 図書館 公民館 公園 商業施設 ワークショップ 公式開催情報')
        elif offset%2==1 and groups.get('booking_start',0)<5:
            queries[offset % len(queries)]=(f'{region} 親子イベント 参加募集 申込開始 受付開始 {phrase} '
                '自治体広報 児童館 科学体験 翌月開催 主催者公式')
    return [queries[(offset+i) % len(queries)] + '。開催日・申込日が本文に記載された個別イベントの公式ページを最優先。具体的な日付のない一般的な一覧ページは補足扱い。次回も使える募集一覧があれば引用。' for i in range(min(count, len(queries)))]


def run(db, folder, registry, args, key, model, now, *, fetcher=None, ask=simple_pilot.api_json, search_fn=search, reviewed_path=None, prior_coverage=None):
    simple_pilot.init(db)
    watch.init(db)
    watch.seed(db, registry)
    initial_hits=db.execute('SELECT COUNT(*) FROM watch_hits').fetchone()[0]
    initial_links=db.execute('SELECT COUNT(DISTINCT url) FROM watch_links').fetchone()[0]
    initial_fixed=db.execute("SELECT COUNT(*) FROM watch_sources WHERE state IN ('active','candidate')").fetchone()[0]
    import_discoveries(db, folder, registry, args.personal_pilot, now)
    reviewed_count = import_reviewed_discoveries(db, registry, args.personal_pilot, now, reviewed_path) if reviewed_path else 0
    reconsidered=watch.reconsider_discoveries(db,registry,args.personal_pilot,now)
    fetcher = fetcher or watch.Fetcher(registry, args.personal_pilot)
    production = getattr(args, 'production', False)
    seeds = []
    if production:
        for url,title in (official_adapter.ANNUAL | {IKEDA:'池田市どこでもプレイパーク開催予定'}).items():
            if watch.site_scope(url, registry, args.personal_pilot):
                watch.register(db,url,title,'official_structured','active')
        seed_file = ROOT/'config/official_seeds_v121.json'
        for row in json.loads(seed_file.read_text()):
            url = row['url']
            if row['valid_until'] >= str(now.date()) and watch.site_scope(url,registry,args.personal_pilot):
                seeds.append(url)
                watch.pending(db,url,'detail',watch.BOOKING_PRIORITY+10,now)
    meter = Meter(db, now.strftime('%Y-%m'), 800)
    start = meter.reserved
    total_limit = min(800, start+args.run_limit_yen)
    baseline_known = db.execute('SELECT 1 FROM meter_base WHERE month=?', (meter.month,)).fetchone() is not None
    if not baseline_known:
        total_limit = 0
    meter.limit = total_limit if baseline_known else 800
    if production and not prior_coverage:
        last=db.execute("SELECT value FROM watch_meta WHERE key='last_verified_coverage'").fetchone()
        if last:
            prior_coverage=json.loads(last[0])
    planned = query_plan(db, now, args.max_queries, prior_coverage if production else None)
    searches = []
    # Reserve room for at least one call in each enabled downstream phase.
    reserve_downstream = simple_pilot.RESERVE * (bool(args.max_extract_calls)+bool(args.max_verify_calls))
    if args.command == 'run':
        for query in planned:
            if not baseline_known or meter.reserved+SEARCH_RESERVE+reserve_downstream > total_limit or not meter.reserve('search', SEARCH_RESERVE):
                searches.append({'query': query, 'status': 'budget_skipped'})
                break
            print('[動的検索]', query, flush=True)
            try:
                item = search_fn(query, key, model)
                usage = item.get('usage')
                if usage:
                    meter.settle(usage, item.get('tool_calls', 0))
                    record_usage(db, meter.month, 'search', usage, item.get('tool_calls', 0))
                watch.ingest_hits(db, item.get('candidates', []), registry, args.personal_pilot, now)
                searches.append({**{k: v for k, v in item.items() if k != 'usage'}, 'query': query, 'status': item.get('status') or 'unknown'})
                with db:
                    db.execute("""INSERT INTO watch_meta VALUES ('query_cursor','1')
                        ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1""")
            except (ValueError, requests.RequestException, KeyError, TypeError, OSError) as exc:
                searches.append({'query': query, 'status': 'failed', 'error': str(exc)[:150]})
                break
    current_bodies={}
    def scan_fetch(url,validators=None):
        content,headers=fetcher.fetch(url,validators)
        if content and url in (*official_adapter.ANNUAL,IKEDA,SETTSU_LIBRARY):
            current_bodies[url]=content
        return content,headers
    def official_fetch(url):
        if url in current_bodies:
            return current_bodies[url],{}
        return fetcher.fetch(url)
    scanned, bodies = watch.scan(db, registry, args.personal_pilot, now, scan_fetch, args.max_fixed,
                                workers=6 if production and isinstance(fetcher,watch.Fetcher) else 1)
    report = watch.report(db)
    legacy = simple_pilot.audit_report(folder)
    report['sites'].extend(legacy.get('sites', []))
    watch.defer_backlog(db, now)
    booking_details = watch.queue_booking_details(db, report, registry, args.personal_pilot, now)
    rows = watch.backlog(db, registry, args.personal_pilot, bodies, now)
    result = {}
    official, official_outcomes = [], []
    if production and args.command == 'run':
        official,official_outcomes = official_adapter.collect(db,registry,args.personal_pilot,now,official_fetch,rows,
                                                               seeds,getattr(args,'max_official',60),
                                                               workers=6 if isinstance(fetcher,watch.Fetcher) else 1)
        # Only remove successfully parsed single-detail pages from AI intake.
        handled = {e['source_url'] for e in official if e.get('adapter') in ('labelled_detail','mall_workshop','expo_public','ibaraki_cms','mall_family','recurring_relative','public_ticket')}
        rows = [r for r in rows if r['url'] not in handled]
    page_fetches = {'collection': 0, 'verification': 0}
    portal_checks = (booking_portal.enrich_existing(db, registry, args.personal_pilot, now, fetcher.fetch)
                     if isinstance(fetcher, watch.Fetcher) else [])
    portal_attempts = Counter()
    if args.command == 'run':
        def fresh(url, _registry, _pilot, *, phase='collection'):
            page_fetches[phase] += 1
            content, _headers = fetcher.fetch(url)
            if content is None:
                raise ValueError('unexpected 304 on unconditional fetch')
            watch.detail_discovery(db, url, content, registry, args.personal_pilot)
            if phase == 'collection':
                site = watch.remember_calendar_links(db, url, content, registry, args.personal_pilot)
                if site:
                    report['sites'] = [s for s in report['sites'] if not (s.get('watch_listing') and s.get('seed') == url)]
                    report['sites'].insert(0, site)
            body = compact_text(page_text(content, url))
            # Fetch only one public form explicitly linked from a detail page,
            # with a separate narrow same-tenant redirect policy. No login/post.
            if (isinstance(fetcher,watch.Fetcher) and not simple_pilot.listing_source(url,report)
                    and portal_attempts[phase] < 8 and booking_portal.linked_form(content,url)):
                portal_attempts[phase] += 1
                try:
                    extra = booking_portal.supplement(url,content,fetcher.fetch)
                    if extra and len(body)+len(booking_portal.block(extra))+200 <= simple_pilot.MAX_CHARS:
                        body += booking_portal.block(extra)
                        portal_checks.append({'event_url':url,'phase':phase,'status':'matched',**extra})
                    else:
                        portal_checks.append({'url':url,'phase':phase,'status':'unmatched_or_oversize'})
                except (ValueError,requests.RequestException,OSError) as exc:
                    portal_checks.append({'url':url,'phase':phase,'status':'unavailable','error':str(exc)[:150]})
            if not body or len(body)+200 > simple_pilot.MAX_CHARS:
                raise ValueError('empty or oversized source')
            return body

        def verify_fresh(url, registry, pilot):
            return fresh(url, registry, pilot, phase='verification')

        # No paid calls if the historical monthly baseline cannot be trusted.
        # Avoid fetching backlog pages that cannot possibly be extracted.
        can_extract = baseline_known and meter.reserved+simple_pilot.RESERVE*(1+bool(args.max_verify_calls)) <= total_limit
        options = SimpleNamespace(personal_pilot=args.personal_pilot, url=[],
                                  max_pages=args.max_pages, max_extract_calls=args.max_extract_calls if can_extract else 0,
                                  max_verify_calls=args.max_verify_calls if baseline_known else 0,
                                  run_limit_yen=args.run_limit_yen, fresh_extract=False, force=False)
        result = simple_pilot.execute(db, folder, registry, options, key, model, now, ask=ask, fetch_text=fresh,
                                      rows_override=rows, report_override=report, meter_override=meter,
                                      total_limit_override=total_limit, verify_fetch_text=verify_fresh,
                                      official_events=official, reuse_verified=production)
        watch.finish(db, result['extraction'])
        # Newly found incomplete records can seed next run; no extra paid calls.
        next_booking_details = watch.queue_booking_details(db, report, registry, args.personal_pilot, now)
    else:
        next_booking_details = booking_details
    if result:
        result.update(release=RELEASE, run_estimated_yen=round(meter.reserved-start, 3) if baseline_known else 0,
                      reserved_yen=meter.reserved if baseline_known else None)
    inv = watch.inventory(db)
    registry_counts = dict(Counter(r['state'] for r in inv['sources']))
    counts = dict(Counter(r['status'].split(':', 1)[0] for r in scanned))
    overview = {'release': RELEASE, 'status': 'completed', 'created_at': now.isoformat(),
                'mode': args.command, 'monthly_baseline_known': baseline_known,
                'reviewed_discoveries_imported': reviewed_count, 'portal_checks': portal_checks,
                'fixed_checked': len(scanned), 'fixed_outcomes': counts, 'fixed': scanned,
                'search': searches, 'search_attempts': sum(r['status'] != 'budget_skipped' for r in searches),
                'registry': inv, 'registry_counts': registry_counts, 'page_fetches': page_fetches,
                'discovery': {'external_search_enabled':bool(args.max_queries),'new_search_or_import_urls':max(0,len(inv['discoveries'])-initial_hits),
                    'net_link_growth':db.execute('SELECT COUNT(DISTINCT url) FROM watch_links').fetchone()[0]-initial_links,
                    'net_fixed_growth':registry_counts.get('active',0)+registry_counts.get('candidate',0)-initial_fixed,
                    'newly_approved_discoveries':reconsidered,'review_required':registry_counts.get('review_required',0)}, 
                'fixed_not_checked': len({r['url'] for r in inv['sources'] if r['state'] in ('active','candidate')} - {r['url'] for r in scanned}),
                'pending_count': inv['backlog'].get('pending', 0),
                'booking_detail_queue': booking_details, 'next_booking_detail_queue': next_booking_details,
                'deferred_reasons': dict(db.execute("SELECT last_error,COUNT(*) FROM watch_pending WHERE state='deferred_window' GROUP BY last_error")),
                'deferred_window_count': inv['backlog'].get('deferred_window', 0),
                'next_tasks': [{'url':r['url'],'kind':r['kind'],'score':r['score'],'attempts':r['attempts'],'label':r.get('label','')} for r in watch.backlog(db, registry, args.personal_pilot, {}, now)[:30]],
                'planned_queries': planned, 'scheduled_ready': False,
                'official_checks': official_outcomes, 'official_structure_count': len(official),
                'official_outcomes': dict(Counter(r['status'] for r in official_outcomes)),
                'monthly_remaining_estimate_yen': round(max(0,800-meter.reserved),3) if baseline_known else None,
                'run_estimated_yen': round(meter.reserved-start, 3) if baseline_known else 0,
                'reserved_yen': meter.reserved if baseline_known else None}
    if result:
        overview.update({k: result[k] for k in ('calls','inventory_count','active_inventory_count','verification_duplicate_count','candidate_count','provisional_date_candidates','verified_count',
                                                'deliverable_count','inventory_coverage','coverage','extraction','verification','verification_raw_count','verification_conflicts','quality_holds')})
        overview['unchanged_ai_verified_count'] = result['unchanged_ai_verified_count']
        overview['manual_ready'] = bool(result['deliverable_events'])
        overview['coverage_gap'] = {
            'unrepresented_cities':[c for c,n in result['coverage']['cities'].items() if not n],
            'inventory_vs_verified':{k:{'inventory':v,'verified':result['coverage']['groups'][k]} for k,v in result['inventory_coverage']['groups'].items()},
            'verification_deferred':sum(c['status'] in ('deferred','budget_or_call_limit') for c in result['verification']),
            'official_not_parsed':sum(c['status']!='parsed' for c in official_outcomes),
        }
        if production:
            with db:
                db.execute("INSERT OR REPLACE INTO watch_meta VALUES ('last_verified_coverage',?)",(json.dumps(result['coverage'],ensure_ascii=False),))
        result['manual_ready'] = overview['manual_ready']
        result['production'] = production
        result['weekly'] = {k: overview[k] for k in ('fixed_checked','fixed_outcomes','fixed_not_checked','search_attempts','pending_count','deferred_window_count','booking_detail_queue','next_booking_detail_queue','deferred_reasons','page_fetches','portal_checks','reviewed_discoveries_imported','registry_counts','monthly_baseline_known','official_checks','official_structure_count','unchanged_ai_verified_count','discovery','coverage_gap')}
        write_json(folder/'simple-report.json', result)
        write_json(folder/'simple-preview.json', result)
    write_json(folder/'weekly-report.json', overview)
    write_json(folder/'source-registry.json', inv)
    return overview


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', choices=['plan','scan','run'])
    p.add_argument('--personal-pilot', action='store_true')
    p.add_argument('--allow-paid', action='store_true')
    p.add_argument('--folder', type=Path, default=ROOT/'data/pilot')
    p.add_argument('--max-fixed', type=int, choices=range(101), default=64)
    p.add_argument('--max-queries', type=int, choices=range(7), default=1)
    p.add_argument('--max-pages', type=int, choices=range(1, 41), default=20)
    p.add_argument('--max-extract-calls', type=int, choices=range(11), default=5)
    p.add_argument('--max-verify-calls', type=int, choices=range(11), default=6)
    p.add_argument('--run-limit-yen', type=int, choices=range(1, 181), default=60)
    args = p.parse_args()
    load_dotenv(ROOT/'.env')
    now = datetime.now(JST)
    registry = registry_for_pilot(sources(), args.personal_pilot)
    if not args.personal_pilot or not registry:
        p.error('This release is limited to --personal-pilot')
    key = os.getenv('OPENAI_API_KEY')
    model = os.getenv('OPENAI_MODEL') or MODELS[0]
    if args.command == 'run' and (not args.allow_paid or not key or model not in MODELS):
        p.error('run requires --allow-paid, API key and supported metered model')
    folder = args.folder
    folder.mkdir(parents=True, exist_ok=True)
    with (folder/'.unified.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with connect(folder/'crawl.sqlite3') as db:
            if args.command == 'plan':
                simple_pilot.init(db)
                watch.init(db)
                watch.seed(db, registry)
                print(json.dumps({'release': RELEASE, 'registry': watch.inventory(db),
                                  'planned_queries': query_plan(db, now, args.max_queries)}, ensure_ascii=False, indent=2))
                return
            if args.command == 'run':
                write_json(folder/'simple-preview.json', {'status': 'running','scheduled_ready': False})
            result = run(db, folder, registry, args, key, model, now, reviewed_path=ROOT/'config/reviewed_discoveries_v119.json')
            print(json.dumps({k: result[k] for k in ('release','fixed_checked','fixed_outcomes','fixed_not_checked','search_attempts','pending_count','deferred_window_count','booking_detail_queue','deferred_reasons','page_fetches','registry_counts',
                                                       'calls','inventory_coverage','coverage','deliverable_count','run_estimated_yen','reserved_yen') if k in result},
                             ensure_ascii=False, indent=2))
            print(folder/'weekly-report.json')


if __name__ == '__main__':
    main()
