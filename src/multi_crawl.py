"""Bounded multi-source collection; approval is explicit and per source."""
import argparse
import hashlib
import json
import os
import re
from datetime import datetime
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from src.booking import booking_status
from src.crawl import AGENT, body_text, fetch
from src.discovery import ranked_links, save_attempt
from src.live import extract_page, verified_events
from src.navi import connect
from src.pipeline import ROOT, replace_events


def sources():
    return json.loads((ROOT / 'config/multi_sources.json').read_text())


def allowed(url, source):
    p = urlsplit(url)
    seed = urlsplit(source['url'])
    return (p.scheme == 'https' and p.netloc == seed.netloc and not p.fragment
            and not p.query and "__trashed" not in p.path and bool(re.fullmatch(source['detail_pattern'], p.path)))


def discover(html, source):
    soup = BeautifulSoup(html, 'lxml')
    return list(dict.fromkeys(url for a in soup.select('a[href]')
                             if allowed(url := urljoin(source['url'], a['href']), source)))


def deduplicate(events):
    """Only collapse exact matches with known location and date; retain provenance."""
    result = {}
    for original in events:
        e = dict(original)
        fields = ('title', 'city', 'venue', 'start', 'end', 'schedule_type', 'event_dates',
                  'weekdays', 'excluded_dates', 'event_times', 'time_slots', 'booking_start',
                  'booking_end', 'booking_start_time', 'booking_end_time', 'reservation_type',
                  'booking_method', 'status', 'price', 'age', 'parent_title')
        key = (json.dumps([e.get(k) for k in fields], ensure_ascii=False, sort_keys=True)
               if all(e.get(k) for k in ('title', 'city', 'venue', 'start', 'end'))
               else e['id'])
        if key not in result:
            e['source_urls'] = list(dict.fromkeys([e['source_url'], *e.get('source_urls', [])]))
            result[key] = e
        else:
            result[key]['source_urls'] = list(dict.fromkeys(
                result[key]['source_urls'] + [e['source_url'], *e.get('source_urls', [])]))
    return list(result.values())


def run(db, selected, paid, key, model, max_pages, max_calls, month_limit, budget=None):
    db.execute('CREATE TABLE IF NOT EXISTS extracted(url TEXT PRIMARY KEY, digest TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS multi_usage(month TEXT, tokens INTEGER)')
    db.commit()
    month = datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m')
    used = db.execute('SELECT COUNT(*) FROM multi_usage WHERE month=?', (month,)).fetchone()[0]
    calls = 0
    fresh = set()
    report = []
    for source in selected:
        row = {'site': source['name'], 'pages': 0, 'cached': 0, 'calls': 0, 'tokens': 0, 'errors': []}
        report.append(row)
        print(f'[固定巡回] {source["name"]}', flush=True)
        try:
            seed = urlsplit(source['url'])
            r = requests.get(f'{seed.scheme}://{seed.netloc}/robots.txt', timeout=20,
                             headers={'User-Agent': AGENT}, allow_redirects=False)
            if r.status_code not in (200, 404):
                raise ValueError(f'robots HTTP {r.status_code}')
            robots = RobotFileParser()
            robots.parse(r.text.splitlines() if r.status_code == 200 else ['User-agent: *', 'Disallow:'])
            urls = ranked_links(fetch(source['url'], robots), source, datetime.now(ZoneInfo('Asia/Tokyo')).date(), allowed)
            row['discovered'] = len(urls)
            for url in urls[:max_pages]:
                print(f'[詳細] {url}', flush=True)
                try:
                    body = body_text(fetch(url, robots))
                    row['pages'] += 1
                    save_attempt(db, url, body)
                    if not paid:
                        continue
                    digest = hashlib.sha256(json.dumps([body, model, 'v0.7.3-foundation']).encode()).hexdigest()
                    if db.execute('SELECT digest FROM extracted WHERE url=?', (url,)).fetchone() == (digest,):
                        row['cached'] += 1
                        fresh.add(url)
                        continue
                    if calls >= max_calls or used >= month_limit or row['calls'] >= max(1, max_calls // max(1, len(selected))):
                        row['errors'].append('API call budget reached')
                        continue
                    if not body.strip():
                        raise ValueError('Empty page text')
                    if len(body) > 12000:
                        from src.integrated import collect
                        remaining = min(max_calls-calls, month_limit-used)
                        _, details = collect(db, [{'url': url}], [source], key, model, month, max_calls=remaining, month_limit=month_limit, budget=budget)
                        detail = details[0]
                        spent = detail.get('calls', 0)
                        calls += spent
                        used += spent
                        row['calls'] += spent
                        row['tokens'] += detail.get('usage', {}).get('total_tokens', 0)
                        if detail['status'] in ('cached', 'extracted'):
                            fresh.add(url)
                        else:
                            row['errors'].append(f'{url}: {detail}')
                        continue
                    if budget is not None and not budget.reserve('extract', 10):
                        row['errors'].append('Yen allowance reached')
                        continue
                    calls += 1
                    used += 1
                    row['calls'] += 1
                    with db:
                        cursor = db.execute('INSERT INTO multi_usage VALUES (?,0)', (month,))
                    raw, usage = extract_page(body, key, model)
                    tokens = int(usage.get('total_tokens', 0))
                    with db:
                        db.execute('UPDATE multi_usage SET tokens=? WHERE rowid=?', (tokens, cursor.lastrowid))
                    row['tokens'] += tokens
                    events = verified_events(raw, body, url, partial=True, errors=row['errors'])
                    for e in events:
                        e['city'] = e['city'] or source.get('city')
                    replace_events(db, url, digest, events)
                    fresh.add(url)
                except (ValueError, requests.RequestException, KeyError, TypeError) as exc:
                    row['errors'].append(f'{url}: {type(exc).__name__}: {str(exc)[:200]}')
                    if isinstance(exc, requests.HTTPError):
                        max_calls = calls
        except (ValueError, requests.RequestException, KeyError, TypeError) as exc:
            row['errors'].append(str(exc))
    events = [json.loads(row[0]) for row in db.execute('SELECT payload FROM events')]
    now = datetime.now(ZoneInfo('Asia/Tokyo'))
    events = [e for e in events if e['source_url'] in fresh]
    for e in events:
        e['status'] = booking_status(e, now)
    return deduplicate(events), report


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--list', action='store_true')
    p.add_argument('--inspect', action='store_true', help='Show candidate links without AI or database writes')
    p.add_argument('--site', action='append', default=[])
    p.add_argument('--allow-paid', action='store_true')
    p.add_argument('--max-pages', type=int, default=3, choices=range(1, 11))
    p.add_argument('--max-calls', type=int, default=5, choices=range(1, 21))
    p.add_argument('--month-limit', type=int, default=30, choices=range(1, 101))
    args = p.parse_args()
    registry = sources()
    if args.list:
        for s in registry:
            print(s['id'], s['name'], 'approved' if s['approved'] else 'review required', s['url'])
        return
    if args.inspect:
        if args.allow_paid:
            p.error('--inspect cannot use paid API')
        from src.source_inspect import inspect_sources
        inspect_sources(registry, args.site)
        return
    selected = [s for s in registry if s['id'] in args.site and s['approved'] and s['detail_pattern']]
    if not selected or len(selected) != len(set(args.site)):
        p.error('Select configured, individually approved sites using --site')
    load_dotenv(ROOT / '.env')
    key = os.getenv('OPENAI_API_KEY')
    if args.allow_paid and not key:
        p.error('Missing API key')
    folder = ROOT / 'data/pilot'
    folder.mkdir(parents=True, exist_ok=True)
    with connect(folder / 'crawl.sqlite3') as db:
        events, report = run(db, selected, args.allow_paid, key,
                             os.getenv('OPENAI_MODEL') or 'gpt-5.4-mini',
                             args.max_pages, args.max_calls, args.month_limit)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.allow_paid:
        (folder / 'multi-events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2))
        print('Fresh events:', len(events))
    print('No LINE send; existing pilot snapshot unchanged')


if __name__ == '__main__':
    main()
