"""Unified pilot: cached fixed pages, dynamic discovery, shared extraction and preview."""
import argparse
import fcntl
import json
import os
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from src.audit import audit
from src.dynamic_search import merge_candidates, search
from src.efficiency import batches, compact_text, date_signals
from src.extraction_cache import fingerprint, matches
from src.integrated import chunks, collect, source_for
from src.live import extract_page, verified_events
from src.meter import Meter
from src.multi_crawl import deduplicate, sources
from src.navi import connect
from src.open_import import CATALOG, collect_open
from src.operations import checked, freshness, location, metrics, unverified
from src.pipeline import ROOT, messages, replace_events
from src.quality_v109 import clean_events, gap_query
from src.strategy import dynamic_queue, group_counts, merge_queue, review_domains
from src.structure import booking_issues, delivery_quality
from src.v1 import (
    CITIES,
    JST,
    coverage,
    digest,
    dynamic_registry,
    prepare,
    registry_for_pilot,
    write_json,
)


def cached_candidates(db, report, registry=()):
    db.execute('CREATE TABLE IF NOT EXISTS page_attempts(url TEXT PRIMARY KEY, body TEXT NOT NULL)')
    bodies = dict(db.execute('SELECT url,body FROM page_attempts'))
    rows = {}
    city_by_site = {s['id']: s.get('city') for s in registry}
    for site in report.get('sites', []):
        if registry and site['site'] not in city_by_site:
            continue
        scores = {x['url']: x['score'] for x in site['links']}
        for page in site['pages']:
            url = page['url']
            if page['status'] == 'saved' and bodies.get(url):
                rows[url] = {'url': url, 'score': scores.get(url, 0), 'body': compact_text(bodies[url]), 'site': site['site'], 'city': city_by_site.get(site['site']), 'raw_body': bodies[url], 'date_signals': len(date_signals(bodies[url]))}
    return sorted(rows.values(), key=lambda x: -x['score'])


def record_usage(db, month, kind, usage, tools=0):
    db.execute('CREATE TABLE IF NOT EXISTS unified_usage(month TEXT, kind TEXT, usage TEXT, tools INTEGER)')
    with db:
        db.execute('INSERT INTO unified_usage VALUES (?,?,?,?)', (month, kind, json.dumps(usage), tools))


def restore_cached_check(db, url):
    # Reanalysis of cached text is not a new network check. Preserve the
    # previous timestamp and clear only the contract-change block.
    with db:
        db.execute("DELETE FROM source_unverified WHERE url=? AND reason='changed_or_extraction_contract_changed'", (url,))


def add_cached_backlog(db, rows, registry, pilot):
    """Re-extract previously downloaded approved detail pages without new search."""
    seen = {r['url'] for r in rows}
    old = [json.loads(p) for p, in db.execute('SELECT payload FROM events')]
    by_url = {}
    for e in old:
        by_url.setdefault(e['source_url'], []).append(e)
    for url, body in db.execute('SELECT url,body FROM page_attempts'):
        if url in seen or url not in by_url or not body.strip():
            continue
        source = source_for(url, dynamic_registry([{'url': url}], registry, pilot))
        if not source:
            continue
        rows.append({'url': url, 'body': compact_text(body), 'raw_body': body,
                     'site': source.get('id', 'backlog:'+str(source.get('city') or url.split('/')[2])),
                     'city': source.get('city'), 'score': 20, 'cached_only': True,
                     'date_signals': len(date_signals(body))})
    # Give first priority to existing records with demonstrable booking errors.
    for row in rows:
        records = by_url.get(row['url'], [])
        row['score'] += 100 * any(booking_issues(e) for e in records)
        row['score'] += 25 * any(e.get('booking_start') or e.get('booking_end') for e in records)
    return rows


def run_cached(db, rows, key, model, budget, limit, *, stats=None, refreshed=False):
    db.execute('CREATE TABLE IF NOT EXISTS extracted(url TEXT PRIMARY KEY, digest TEXT NOT NULL)')
    outcomes = []
    pending = []
    for row in rows:
        fp = fingerprint(row['body'], model)
        result = {'url': row['url'], 'status': 'cached'}
        outcomes.append(result)
        if not matches(db, row['url'], row.get('raw_body', row['body']), model):
            result['status'] = 'budget_skipped'
            pending.append({**row, 'fingerprint': fp, 'result': result})
            db.execute('CREATE TABLE IF NOT EXISTS source_unverified(url TEXT PRIMARY KEY, reason TEXT)')
            if (refreshed and not row.get('cached_only')) or not db.execute('SELECT 1 FROM source_unverified WHERE url=?', (row['url'],)).fetchone():
                unverified(db, row['url'], 'changed_or_extraction_contract_changed')
        elif refreshed and not row.get('cached_only'):
            checked(db, row['url'])
    calls = 0
    stopped = False
    def process(batch):
        nonlocal calls, stopped
        if stopped or calls >= limit or not budget.reserve('cached_batch', 10):
            return
        calls += 1
        print(f'[固定抽出 {calls}/{limit}] {len(batch)}ページ / 推定累計 {budget.reserved}円', flush=True)
        body = '\n\n'.join(f'SOURCE {j}\n{r["body"]}' for j, r in enumerate(batch))
        try:
            feedback = batch[0].get('feedback') if len(batch) == 1 else None
            raw, usage = extract_page(body, key, model, feedback=feedback) if feedback else extract_page(body, key, model)
            record_usage(db, budget.month, 'extract', usage)
            if hasattr(budget, 'settle'):
                budget.settle(usage)
            if len(batch) == 1:
                for item in raw:
                    item.setdefault('source_index', 0)
            if any(type(x.get('source_index')) is not int or not 0 <= x['source_index'] < len(batch) for x in raw):
                raise ValueError('Invalid source index')
            completed = getattr(raw, 'completed_sources', frozenset())
            retry = []
            for j, row in enumerate(batch):
                items = [x for x in raw if x['source_index'] == j]
                errors = []
                try:
                    events = verified_events(items, row['body'], row['url'], partial=True, errors=errors)
                    if errors:
                        row['result']['verified_partial'] = len(events)
                        raise ValueError('Partial result: ' + '; '.join(errors[:3]))
                    if not items and len(batch) > 1 and j not in completed:
                        raise ValueError('Ambiguous empty result')
                    for e in events:
                        e.update(location(e))
                        if e.get('quality_state') != 'verified':
                            e['city'] = e.get('city') or row.get('city')
                    replace_events(db, row['url'], row['fingerprint'], deduplicate(events))
                    if refreshed and not row.get('cached_only'):
                        checked(db, row['url'])
                    else:
                        restore_cached_check(db, row['url'])
                    row['result'].update(status='extracted', events=len(events))
                except (ValueError, TypeError, KeyError) as exc:
                    row['result'].update(status='retry_required', error=str(exc)[:300])
                    if not row.get('feedback'):
                        row['feedback'] = str(exc)[:300]
                        retry.append(row)
            for row in retry:
                process([row])
        except requests.RequestException as exc:
            for row in batch:
                row['result'].update(status='failed', error=type(exc).__name__)
            stopped = True
        except (ValueError, TypeError, KeyError, OSError) as exc:
            for row in batch:
                row['result'].update(status='retry_required', error=str(exc)[:300])
            if len(batch) > 1:
                mid = len(batch)//2
                process(batch[:mid])
                process(batch[mid:])
    for batch in batches(pending):
        process(batch)
    for row in pending:
        if len(row['body']) + 100 <= 12000:
            continue
        parts = chunks(row['body'], 11000, 1000)
        if stopped or len(parts) > 10 or calls + len(parts) > limit:
            continue
        found = []
        try:
            for part in parts:
                if not budget.reserve('cached_chunk', 10):
                    raise ValueError('Budget exhausted')
                calls += 1
                raw, usage = extract_page(part, key, model)
                record_usage(db, budget.month, 'extract', usage)
                if hasattr(budget, 'settle'):
                    budget.settle(usage)
                found.extend(verified_events(raw, part, row['url']))
            for e in found:
                e.update(location(e))
                if e.get('quality_state') != 'verified':
                    e['city'] = e.get('city') or row.get('city')
            replace_events(db, row['url'], row['fingerprint'], deduplicate(found))
            if refreshed and not row.get('cached_only'):
                checked(db, row['url'])
            else:
                restore_cached_check(db, row['url'])
            row['result'].update(status='extracted', events=len(found))
        except (ValueError, TypeError, KeyError, OSError, requests.RequestException) as exc:
            row['result'].update(status='retry_required', error=str(exc)[:300])
    if stats is not None:
        stats.update(calls=calls, stopped=stopped)
    return outcomes


def current_events(db, today, now):
    raw = [location(json.loads(x[0])) for x in db.execute('SELECT payload FROM events')]
    # Freshness precedes deduplication: prefer an independently verified source.
    raw = freshness(db, raw, now)
    raw.sort(key=lambda e: (not delivery_quality(e), {'fresh': 0, 'unknown': 1, 'stale': 2, 'unverified': 3}[e['freshness']]))
    selected = [e for e in raw if e.get('city') in CITIES and (e.get('end') or e.get('start') or '') >= str(today)]
    return prepare(deduplicate(clean_events(selected)), today, now, url_check=lambda u: u.startswith('https://'))


def paid_run(db, rows, registry, key, model, budget, args, today, folder, refreshed):
    """Use a single call cap, recycle unused quota, and evaluate every query."""
    outcomes, searches, phases = [], [], []
    remaining = args.max_extractions
    fresh_urls, attempted = set(), set()
    def fixed(limit):
        nonlocal remaining
        before = budget.reserved
        stat = {}
        result = run_cached(db, [r for r in rows if r['url'] not in attempted], key, model, budget,
                            min(limit, remaining), stats=stat, refreshed=refreshed)
        remaining -= stat['calls']
        if stat.get('stopped'):
            remaining = 0
        for row in result:
            if row['status'] != 'budget_skipped':
                attempted.add(row['url'])
            if refreshed and row['status'] in ('extracted', 'cached'):
                fresh_urls.add(row['url'])
        outcomes.extend({**r, 'phase': 'fixed'} for r in result)
        phases.append({'phase': 'fixed', 'calls': stat['calls'], 'estimated_yen': round(budget.reserved-before, 3)})
    def dynamic(queue, limit, label):
        nonlocal remaining
        if not queue:
            return []
        before = budget.reserved
        active = dynamic_registry(queue, registry, args.personal_pilot)
        _, result = collect(db, queue, active, key, model, budget.month, max_calls=min(limit, remaining),
                            month_limit=1000, budget=budget, max_pages=max(4, min(24, limit*2)))
        calls = sum(r.get('calls', 0) for r in result)
        remaining -= calls
        for row in result:
            if row['status'] not in ('page_limit', 'budget_skipped'):
                attempted.add(row['url'])
            if row['status'] in ('cached', 'extracted'):
                fresh_urls.add(row['url'])
        outcomes.extend({**r, 'phase': label} for r in result)
        phases.append({'phase': label, 'calls': calls, 'estimated_yen': round(budget.reserved-before, 3)})
        return result
    fixed(remaining//2 if args.max_queries else remaining)
    previous = folder / 'unified-candidates.json'
    candidates = json.loads(previous.read_text()) if previous.exists() else []
    # Try high-value unresolved citations before paying to discover them again.
    if args.max_queries and remaining >= 4 and candidates:
        queue = dynamic_queue(candidates, today, outcomes, fresh_urls | attempted)
        dynamic(queue[:12], max(1, remaining//4), 'dynamic_backlog')
    seen = set()
    for i in range(args.max_queries):
        if remaining <= 0:
            break
        old = [e for e in current_events(db, today, datetime.now(JST)) if e['freshness'] == 'fresh' and delivery_quality(e)]
        query = gap_query(today, old, seen)
        if not query or not budget.reserve('search', 30):
            break
        seen.add(query)
        print(f'[動的検索 {i+1}/{args.max_queries}] {query}', flush=True)
        before = budget.reserved
        try:
            item = search(query, key, os.getenv('OPENAI_SEARCH_MODEL') or model)
            record_usage(db, budget.month, 'search', item['usage'], item['tool_calls'])
            budget.settle(item['usage'], item['tool_calls'])
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            outcomes.append({'status': 'search_failed', 'error': type(exc).__name__, 'phase': 'search'})
            break
        new = merge_candidates([item])
        known = {c['url'] for c in candidates}
        candidates = merge_queue(candidates, new, today)
        write_json(previous, candidates)
        queue = dynamic_queue([c for c in candidates if c['url'] in {n['url'] for n in new}],
                              today, outcomes, fresh_urls | attempted)
        # Reserve extraction capacity for later search rounds.
        quota = max(1, remaining // max(1, args.max_queries-i))
        result = dynamic(queue, quota, 'dynamic_search')
        after = [e for e in current_events(db, today, datetime.now(JST)) if e['freshness'] == 'fresh' and delivery_quality(e)]
        old_ids = {e['id'] for e in old}
        gained = [e for e in after if e['id'] not in old_ids]
        item.update(new_candidates=sum(c['url'] not in known for c in new),
                    processed_candidates=len(result),
                    newly_verified_groups=group_counts(gained, today),
                    estimated_total_yen=round(budget.reserved-before+30, 3))
        searches.append(item)
        write_json(folder / 'unified-search.json', searches)
    # The fixed and dynamic phases share the remainder instead of wasting
    # an unused quota when one phase has already exhausted its queue.
    if remaining > 0 and args.max_queries:
        queue = dynamic_queue(candidates, today, outcomes, fresh_urls | attempted)
        dynamic(queue[:24], max(1, remaining//2), 'dynamic_backfill')
    if remaining > 0:
        fixed(remaining)
    # Last outcome per URL; phase totals preserve the actual API call counts.
    distinct = {}
    for idx, row in enumerate(outcomes):
        distinct[row.get('url', f'error-{idx}')] = row
    return list(distinct.values()), searches, phases


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--personal-pilot', action='store_true')
    p.add_argument('--refresh-fixed', action='store_true')
    p.add_argument('--allow-paid', action='store_true')
    p.add_argument('--max-queries', type=int, choices=range(11), default=5)
    p.add_argument('--max-extractions', type=int, choices=range(101), default=30)
    p.add_argument('--max-fixed-pages', type=int, choices=range(1, 16), default=5)
    p.add_argument('--allowance', type=int, choices=range(1, 801), default=800)
    p.add_argument('--run-limit-yen', type=int, choices=range(1, 801), default=200)
    p.add_argument('--baseline-yen', type=float, help='Confirmed month-to-date cost including safety margin; first use only')
    p.add_argument('--folder', type=Path, default=ROOT / 'data/pilot')
    args = p.parse_args()
    load_dotenv(ROOT / '.env')
    key = os.getenv('OPENAI_API_KEY')
    model = os.getenv('OPENAI_MODEL') or 'gpt-5.4-mini'
    if args.allow_paid and not key:
        p.error('Missing API key')
    if args.allow_paid and (model not in ('gpt-5.4-mini', 'gpt-5.4-mini-2026-03-17') or os.getenv('OPENAI_SEARCH_MODEL', model) not in ('gpt-5.4-mini', 'gpt-5.4-mini-2026-03-17')):
        p.error('Unsupported metered model')
    now = datetime.now(JST)
    folder = args.folder
    folder.mkdir(parents=True, exist_ok=True)
    registry = registry_for_pilot(sources(), args.personal_pilot)
    if not registry:
        p.error('No approved sources')
    lock = (folder / '.unified.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        p.error('A collection is already running')
    with lock:
        execute_run(args, key, model, now, registry, folder)


def execute_run(args, key, model, now, registry, folder):
    today = now.date()
    state = folder / 'unified-run.json'
    if args.allow_paid:
        write_json(state, {'status': 'running', 'started_at': now.isoformat()})
    with connect(folder / 'crawl.sqlite3') as db:
        budget = Meter(db, today.strftime('%Y-%m'), args.allowance, args.baseline_yen)
        start_yen = budget.reserved
        if start_yen < args.allowance:
            budget.limit = min(args.allowance, start_yen + getattr(args, 'run_limit_yen', 200))
        old_report = folder / 'unified-report.json'
        if args.allow_paid and old_report.exists():
            previous = json.loads(old_report.read_text())
            if previous.get('release') not in ('1.0.11', '1.0.12'):
                db.execute('CREATE TABLE IF NOT EXISTS extracted(url TEXT PRIMARY KEY, digest TEXT NOT NULL)')
                old_sources = {event['source_url'] for event in previous.get('events', [])}
                retried_venue = 0
                for row in previous.get('extraction', []):
                    url = row.get('url', '')
                    # A successful but empty legacy extraction at priority
                    # family venues may be an earlier false negative. Bounded
                    # one-time reprocessing, not a wholesale cache reset.
                    priority_empty = (retried_venue < 8 and url not in old_sources
                                      and row.get('status') in ('cached', 'extracted')
                                      and ('www.expo70-park.jp/event/' in url or '/lalaport/expocity/event/' in url))
                    if priority_empty:
                        retried_venue += 1
                    if url and (row.get('rejected') or row.get('status') == 'retry_required' or priority_empty):
                        with db:
                            db.execute('DELETE FROM extracted WHERE url=?', (row['url'],))
                        unverified(db, row['url'], 'legacy_partial_needs_retry')
        refreshed = args.refresh_fixed or not (folder / 'audit-report.json').exists()
        if refreshed:
            audit(db, registry, folder, max_pages=args.max_fixed_pages)
        open_counts = {}
        if refreshed:
            try:
                _, open_counts = collect_open(db, today)
                checked(db, CATALOG)
            except (ValueError, requests.RequestException, OSError, KeyError, TypeError) as exc:
                open_counts = {'error': type(exc).__name__}
        report = json.loads((folder / 'audit-report.json').read_text())
        rows = add_cached_backlog(db, cached_candidates(db, report, registry), registry, args.personal_pilot)
        if refreshed:
            saved = {r['url'] for r in rows if not r.get('cached_only')}
            for site in report['sites']:
                for page in site['pages']:
                    if page['status'] == 'failed' and page['url'] not in saved:
                        unverified(db, page['url'], 'fixed_fetch_failed')
        outcomes, searches, phases = [], [], []
        if args.allow_paid:
            outcomes, searches, phases = paid_run(db, rows, registry, key, model, budget, args, today, folder, refreshed)
        completed = datetime.now(JST)
        database_rows = [json.loads(p) for p, in db.execute('SELECT payload FROM events')]
        events = current_events(db, today, completed)
        deliverable = [e for e in events if delivery_quality(e) and e['freshness'] == 'fresh' and (not refreshed or datetime.fromisoformat(e['last_checked']) >= now)]
        # Keep legacy inventory for diagnosis, but never silently promote it.
        delivery_ids = {e['id'] for e in deliverable}
        excluded = []
        for e in events:
            if e['id'] in delivery_ids:
                continue
            reason = ('legacy_requires_reextraction' if e.get('quality_state') != 'verified' and e.get('source_kind') != 'open_data'
                      else 'audience_unconfirmed_or_outside' if not delivery_quality(e)
                      else 'freshness_' + e['freshness'] if e['freshness'] != 'fresh' else 'not_checked_this_run')
            excluded.append({'id': e['id'], 'title': e['title'], 'reason': reason})
        inventory_ids = {e['id'] for e in events}
        excluded.extend({'id': e['id'], 'title': e['title'], 'reason': 'region_date_suitability_or_duplicate'}
                        for e in database_rows if e['id'] not in inventory_ids)
        all_sites = len(registry)
        sites_ok = sum(any(page['status'] == 'saved' for page in site['pages']) for site in report['sites'])
        result = {
            'release': '1.0.12', 'date': str(today), 'created_at': completed.isoformat(),
            'events': events, 'deliverable_events': deliverable, 'delivery_exclusions': excluded,
            'quality_counts': {'database_records': len(database_rows),
                               'verified': sum(e.get('quality_state') == 'verified' for e in database_rows),
                               'legacy': sum(e.get('quality_state') != 'verified' and e.get('source_kind') != 'open_data' for e in database_rows),
                               'deliverable': len(deliverable)},
            'coverage': coverage(deliverable, today), 'inventory_coverage': coverage(events, today),
            'messages': messages(deliverable, today), 'open_data': open_counts,
            'metrics': metrics(outcomes, searches), 'phases': phases,
            'fixed_sites': {'configured': all_sites, 'saved_at_least_one': sites_ok, 'refreshed': refreshed},
            'freshness_counts': {k: sum(e['freshness'] == k for e in events) for k in ('fresh', 'unknown', 'stale', 'unverified')},
            'search': searches, 'extraction': outcomes, 'review_domains': review_domains(outcomes),
            'reserved_yen': budget.reserved, 'run_estimated_yen': round(budget.reserved-start_yen, 3),
            'monthly_limit_yen': args.allowance, 'run_limit_yen': getattr(args, 'run_limit_yen', 200),
            'estimated_remaining_month_yen': max(0, round(args.allowance-budget.reserved, 3)),
            'cached_candidates': len(rows), 'estimated_only': True,
            'budget_method': 'baseline_plus_metered_usage_and_unsettled_reservations',
            'batch_plan': [len(b) for b in batches(rows)],
            'oversize_pages': [r['url'] for r in rows if len(r['body']) + 100 > 12000],
        }
        result['scheduled_ready'] = bool(refreshed and sites_ok >= all_sites*0.7 and len(result['messages']) > 1
                                         and (not args.max_queries or any(item.get('status') == 'completed' for item in searches))
                                         and not any(r['status'] == 'search_failed' for r in outcomes))
        result['messages'][0]['text'] = '【個人用試験配信】公式情報をご確認ください。\n' + result['messages'][0]['text']
        write_json(folder / 'unified-report.json', {**result, 'queue': [{k: v for k, v in r.items() if k not in ('body', 'raw_body')} for r in rows]})
        if args.allow_paid:
            # Always overwrite the preview, even if empty; never send last run by mistake.
            write_json(folder / 'v1-preview.json', result)
            write_json(state, {'status': 'completed', 'created_at': completed.isoformat()})
        print(json.dumps({'coverage': result['coverage'], 'freshness': result['freshness_counts'],
                          'fixed_sites': result['fixed_sites'], 'metrics': result['metrics'], 'quality_counts': result['quality_counts'],
                          'run_estimated_yen': result['run_estimated_yen'], 'reserved_yen': budget.reserved,
                          'scheduled_ready': result['scheduled_ready'], 'review_hash': digest(result['messages'])}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
