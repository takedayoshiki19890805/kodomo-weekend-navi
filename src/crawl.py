"""Bounded, opt-in pilot for official Expo park event pages."""
import argparse
import hashlib
import json
import os
import re
import time
import warnings
from datetime import datetime
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from dotenv import load_dotenv

from src.booking import booking_status
from src.live import extract_page, verified_events
from src.navi import connect
from src.pipeline import ROOT, messages, replace_events
from src.schedule import eligible

HOST = 'www.expo70-park.jp'
SEED = 'https://' + HOST + '/'
AGENT = 'KodomoWeekendNavi/0.7'


def detail_url(url):
    p = urlsplit(url)
    return p.scheme == 'https' and p.netloc == HOST and bool(re.fullmatch(r'/event/\d+/', p.path)) and not p.query and not p.fragment


def discover(html):
    soup = BeautifulSoup(html, 'lxml')
    return list(dict.fromkeys(u for a in soup.select('a[href]')
                             if detail_url(u := urljoin(SEED, a['href']))))


def body_text(html):
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(html, 'lxml')
    for node in soup(['script', 'style', 'nav', 'header', 'footer', 'aside']):
        node.decompose()
    return (soup.find('main') or soup.find('article') or soup).get_text('\n', strip=True)


def fetch(url, robots):
    origin = urlsplit(url).netloc
    for _ in range(4):
        if not robots.can_fetch(AGENT, url):
            raise ValueError('robots.txt disallows ' + url)
        time.sleep(max(2, robots.crawl_delay(AGENT) or 0))
        r = requests.get(url, headers={'User-Agent': AGENT}, timeout=(8, 20), allow_redirects=False, stream=True)
        if r.status_code in (301, 302, 303, 307, 308):
            target = urljoin(url, r.headers.get('Location', '').strip())
            r.close()
            p = urlsplit(target)
            if p.scheme != 'https' or p.netloc != origin or p.username or p.password or target == url:
                raise ValueError('Unsafe redirect: ' + target)
            url = target
            continue
        with r:
            if r.status_code != 200:
                raise ValueError(f'HTTP {r.status_code}: {url}')
            limit = 8_000_000 if urlsplit(url).path.lower().endswith('.pdf') or 'application/pdf' in r.headers.get('Content-Type', '').lower() else 2_000_000
            data = bytearray()
            for block in r.iter_content(chunk_size=65536):
                data.extend(block)
                if len(data) > limit:
                    raise ValueError('Page too large')
            return bytes(data)
    raise ValueError('Too many redirects')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--approved', action='store_true', help='Confirm source terms reviewed')
    p.add_argument('--allow-paid', action='store_true')
    p.add_argument('--max-pages', type=int, default=3, choices=range(1, 6))
    p.add_argument('--url', action='append', default=[])
    args = p.parse_args()
    if not args.approved:
        p.error('Review source terms before using --approved')
    if any(not detail_url(u) for u in args.url):
        p.error('Only official Expo event detail URLs are accepted')
    load_dotenv(ROOT / '.env')
    key = os.getenv('OPENAI_API_KEY')
    if args.allow_paid and not key:
        p.error('Missing API key')
    model = os.getenv('OPENAI_MODEL') or 'gpt-5.4-mini'
    r = requests.get(SEED + 'robots.txt', headers={'User-Agent': AGENT}, timeout=20, allow_redirects=False)
    if r.status_code != 200:
        p.error(f'robots.txt unavailable: HTTP {r.status_code}; stopping')
    robots = RobotFileParser()
    robots.parse(r.text.splitlines())
    urls = args.url or discover(fetch(SEED, robots))
    print('Discovered:', len(urls))
    if not urls:
        print('No matching detail links; use --url for a known detail page')
        return
    folder = ROOT / 'data' / 'pilot'
    folder.mkdir(parents=True, exist_ok=True)
    now = datetime.now(ZoneInfo('Asia/Tokyo'))
    today = now.date()
    with connect(folder / 'crawl.sqlite3') as db:
        db.execute('CREATE TABLE IF NOT EXISTS extracted(url TEXT PRIMARY KEY, digest TEXT NOT NULL)')
        failed = set()
        for url in urls[:args.max_pages]:
            try:
                body = body_text(fetch(url, robots))
                print(url, 'characters:', len(body))
                if not args.allow_paid:
                    continue
                digest = hashlib.sha256(json.dumps([body, model, 'v0.7.3-foundation']).encode()).hexdigest()
                if db.execute('SELECT digest FROM extracted WHERE url=?', (url,)).fetchone() == (digest,):
                    print('Unchanged; no API call')
                    continue
                raw, usage = extract_page(body, key, model)
                events = verified_events(raw, body, url)
                for e in events:
                    if not e['city']:
                        e['city'] = '吹田市'
                replace_events(db, url, digest, events)
                print('Extracted:', len(events), 'usage:', json.dumps(usage))
            except (ValueError, requests.RequestException, KeyError, TypeError) as exc:
                failed.add(url)
                print('Page failed:', url, exc)
                if isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code in (400, 401, 403, 429):
                    print('Stopped: API configuration or limit')
                    break
        events = [json.loads(row[0]) for row in db.execute('SELECT payload FROM events')]
    events = [e for e in events if e.get('schedule_type') and e['source_url'] not in failed]
    for event in events:
        event['status'] = booking_status(event, now)
    (folder / 'crawl-events.json').write_text(json.dumps(events, ensure_ascii=False, indent=2))
    (folder / 'crawl-preview.json').write_text(json.dumps(messages([e for e in events if eligible(e)], today), ensure_ascii=False, indent=2))
    print(json.dumps(events, ensure_ascii=False, indent=2))
    print('Preview:', folder / 'crawl-preview.json')


if __name__ == '__main__':
    main()
