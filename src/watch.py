"""Persistent listing registry, conditional HTTP and durable extraction backlog.

Only URL/metadata/hash/link labels are persisted here, never full page text.
A successfully fetched listing and a successfully extracted page are distinct.
"""
import hashlib
import json
import re
import time
import unicodedata
import warnings
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import parse_qsl, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup, XMLParsedAsHTMLWarning
from pypdf.errors import PyPdfError

from src.crawl import AGENT
from src.discovery import relevance
from src.dynamic_search import canonical_url
from src.efficiency import compact_text, prioritize
from src.integrated import page_text
from src.multi_crawl import allowed
from src.simple_pilot import (
    approved,
    calendar_source,
    candidate_view,
    daily_calendar_date,
    detail_url,
    suitable,
)

LIST = re.compile(r'^(?:.*(?:イベント|催し|行事|講座|子育て|親子|募集|お知らせ)(?:の)?(?:一覧|情報|カレンダー|予定表)|(?:イベント|催し|行事)(?:一覧|情報|カレンダー)?|イベントスケジュール|イベント・ニュース|(?:月間)?カレンダー)(?:へ|はこちら|を見る)?$')
BAD = re.compile(r'利用規約|プライバシー|ポイント還元|クーポン|貸出|貸館|採用|アクセス|お問い合わせ|利用案内|サイトマップ|施設予約|商品販売')
DATE = re.compile(r'(?:\d{1,2}\s*[月/]\s*\d{1,2}|\d{4}年\s*\d{1,2}月|令和\d+年)')
DETAIL = re.compile(r'イベント|講座|募集|体験|申込|受付|おはなし|広報|工作|教室|フェス|コンサート|予約')
ERRORS = (ValueError, requests.RequestException, OSError, PyPdfError)
FULL_INTERVAL = timedelta(days=28)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def normalized(value):
    return re.sub(r'\s+', ' ', value).strip()


def safe_url(value):
    try:
        url = canonical_url(value)
        if (url and urlsplit(url).port in (None, 443) and '__trashed' not in urlsplit(url).path
                and not any(k.lower() in ('_previewdate_','viewforce','revision','preview') for k,_ in parse_qsl(urlsplit(url).query))):
            return url
    except (ValueError, TypeError):
        pass
    return None


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS watch_sources(
            url TEXT PRIMARY KEY, title TEXT NOT NULL, origin TEXT NOT NULL,
            state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
            etag TEXT, modified TEXT, digest TEXT, checked_at TEXT,
            full_at TEXT, last_result TEXT);
        CREATE TABLE IF NOT EXISTS watch_hits(
            url TEXT PRIMARY KEY, title TEXT NOT NULL, first_seen TEXT NOT NULL,
            last_seen TEXT NOT NULL, state TEXT NOT NULL, listing_url TEXT);
        CREATE TABLE IF NOT EXISTS watch_links(
            parent TEXT NOT NULL, url TEXT NOT NULL, label TEXT NOT NULL,
            signature TEXT NOT NULL, kind TEXT NOT NULL, score INTEGER NOT NULL,
            PRIMARY KEY(parent,url));
        CREATE TABLE IF NOT EXISTS watch_pending(
            url TEXT PRIMARY KEY, kind TEXT NOT NULL, score INTEGER NOT NULL,
            state TEXT NOT NULL, added_at TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT);
        CREATE TABLE IF NOT EXISTS watch_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    """)


def register(db, url, title, origin, state, reason=''):
    with db:
        db.execute('INSERT OR IGNORE INTO watch_sources(url,title,origin,state,reason) VALUES (?,?,?,?,?)',
                   (url, title, origin, state, reason))


def seed(db, registry):
    for source in registry:
        url = safe_url(source['url'])
        if url:
            register(db, url, source.get('name', url), 'configured', 'active')
            with db:
                db.execute("UPDATE watch_sources SET state='active', origin='configured', reason='' WHERE url=?", (url,))


def known_listing(db, url):
    return db.execute("SELECT 1 FROM watch_sources WHERE url=? AND state IN ('active','candidate')", (url,)).fetchone() is not None


def site_scope(url, registry, pilot):
    # Reuse existing exact-host/scope approvals; never extend them from search hits.
    return approved(url, registry, pilot)


def listing_label(label, url):
    path = urlsplit(url).path.lower()
    # Month/issue-specific URLs and PDFs are detail documents, not weekly seeds.
    return (bool(LIST.fullmatch(normalized(label)) or re.fullmatch(r'.{1,40}(?:図書館|ぶっくぱーく)行事|イベント案内',normalized(label))) and not BAD.search(label)
            and not path.endswith('.pdf') and not re.search(r'/20\d{2}/(?:0?[1-9]|1[0-2])(?:/|$)', path)
            and not urlsplit(url).query and not DATE.search(label))


def source_rules(url, registry):
    p = urlsplit(url)
    return [s for s in registry if urlsplit(s['url']).netloc == p.netloc
            and (not s.get('scope') or p.path.startswith(s['scope']))]



def navigation_label(label):
    return bool(re.fullmatch(r'(?:前|次)(?:の)?(?:月|週|日|ページ)|(?:もっと見る|一覧へ戻る|戻る|トップ|ホーム|ページ先頭|印刷|検索|閉じる|メニュー|画像|拡大|地図|サイト内検索)', normalized(label)))


# Explicit event-end labels only: "受付終了" is not an event cancellation.
EVENT_ENDED = re.compile(r'【(?:開催|イベント)?終了しました】|(?:開催|イベント)終了(?:しました|いたしました)|(?:^|\s)(?:期間|開催日|実施日時)[:：][^。]{0,100}(?<!受付)(?<!募集)(?<!販売)(?<!申込)終了しました')
EVENT_DATE = re.compile(r'(?:開催日(?:時)?|開催期間|実施日(?:時)?|(?:^|\s)期間)\s*[:：]\s*(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})日?'
                        r'(?:\s*[(（][月火水木金土日][)）])?'
                        r'(?:\s*[〜～~]|\s*から)')
FULL_DATE = re.compile(r'\s*(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})日?')
BOOKING_PRIORITY = 180


def expired_event_range(text, today):
    # Only explicitly labelled ranges with a fully specified final date.
    # Publication dates, booking periods and yearless dates do not qualify.
    match = EVENT_DATE.search(text)
    if not match or re.search(r'申込|申込み|予約|募集|受付', text[max(0,match.start()-5):match.start()]):
        return False
    end = FULL_DATE.match(text, match.end())
    if not end:
        return False
    try:
        return date(*map(int, match.groups())) <= date(*map(int, end.groups())) < today
    except ValueError:
        return False


def task_window(url, label, today):
    """Defer demonstrably irrelevant date navigation without deleting discovery data."""
    if not safe_url(url):
        return 'unsafe_or_preview_url'
    day = daily_calendar_date(url)
    if day and (day < today or day > today+timedelta(days=14)):
        return 'day_calendar_outside_14_days'
    label = unicodedata.normalize('NFKC', label or '')
    if EVENT_ENDED.search(label):
        return 'explicit_event_ended'
    if expired_event_range(label, today):
        return 'explicit_event_period_past'
    if (re.search(r'お買物券|お買い物券|ポイント[倍進呈]|購入特典|購入者限定|セール|販売催事', label)
            and not re.search(r'工作|体験|ワークショップ|撮影会|ショー|おはなし|遊び|あそび|祭り', label)):
        return 'shopping_promotion'
    if (re.search(r'休館のお知らせ|休館日です|臨時休館|休業のお知らせ|年末年始の休館|休室のお知らせ|休園のお知らせ|開館時間の変更',label)
            and not re.search(r'開催|工作|体験|おはなし会',label)):
        return 'closure_notice'
    if re.search(r'(?:放課後児童クラブ|放課後こどもクラブ|学童保育|幼稚園|保育園|こども園).{0,25}(?:入所|入園|入会|利用申請|入室)',label):
        return 'enrollment_notice'
    if re.search(r'日本酒列車|酒蔵ツアー|ペアレンティング講座|児童虐待防止推進月間講演会',label) and not re.search(r'親子体験|こども体験|子ども体験|親子工作',label):
        return 'adult_or_caregiver_program'
    if navigation_label(label):
        return 'navigation_label'
    if label and BAD.search(label):
        return 'non_event_navigation'
    return None


def defer_backlog(db, now):
    # Existing pending rows from v1.0.16 are re-evaluated in place.
    # Date-limited pages are reconsidered as the date approaches.
    with db:
        rows = db.execute("""SELECT p.url,p.state,
            COALESCE((SELECT l.label FROM watch_links l WHERE l.url=p.url ORDER BY score DESC LIMIT 1),
                     (SELECT h.title FROM watch_hits h WHERE h.url=p.url),'')
            FROM watch_pending p WHERE p.state IN ('pending','deferred_window') AND p.kind='detail'""").fetchall()
        for url, state, label in rows:
            reason = task_window(url, label, now.date())
            if reason:
                db.execute("UPDATE watch_pending SET state='deferred_window',last_error=? WHERE url=?", (reason, url))
            elif state == 'deferred_window':
                db.execute("UPDATE watch_pending SET state='pending',last_error=NULL WHERE url=?", (url,))


def remember_calendar_links(db, url, content, registry, pilot):
    # An individual day/month calendar isn't a permanent seed, but its real
    # detail links are valuable for final checking. Do not recursively enqueue it.
    if not calendar_source(url) or known_listing(db, url):
        return None
    rows = [r for r in links(content, url, registry, pilot) if r['kind'] == 'detail']
    if not rows:
        return None
    with db:
        db.execute('DELETE FROM watch_links WHERE parent=?', (url,))
        db.executemany('INSERT INTO watch_links VALUES (?,?,?,?,?,?)',
                       [(url, r['url'], r['label'], r['signature'], r['kind'], r['score']) for r in rows])
    return {'seed':url,'watch_listing':True,'links':[{'url':r['url'],'label':r['label']} for r in rows]}

def links(content, url, registry, pilot):
    if content.startswith(b'%PDF-') or urlsplit(url).path.lower().endswith('.pdf'):
        return []
    with warnings.catch_warnings():
        warnings.filterwarnings('ignore', category=XMLParsedAsHTMLWarning)
        soup = BeautifulSoup(content, 'lxml')
    main = soup.find('main') or soup.find('article') or soup
    result = {}
    for a in soup.select('a[href]'):
        target = safe_url(urljoin(url, a['href'].strip()))
        if not target or target == url or urlsplit(target).netloc != urlsplit(url).netloc:
            continue
        if not site_scope(target, registry, pilot):
            continue
        label = normalized(a.get_text(' ', strip=True) or (a.img.get('alt', '') if a.img else ''))
        if not label or len(label) > 250 or BAD.search(label) or navigation_label(label):
            continue
        # Breadcrumbs/navigation can identify a recurring listing, but should
        # not make all generic navigation targets into detail tasks.
        is_listing = listing_label(label, target)
        path = urlsplit(target).path.lower()
        exact = any(s.get('detail_pattern') and allowed(target, s) for s in source_rules(url, registry))
        in_main = a is main or main in a.parents
        navigational = any(p.name in ('nav', 'header', 'footer', 'aside') for p in a.parents)
        around = normalized(a.parent.get_text(' ', strip=True))[:500]
        score = relevance(label) + 20 * exact + 8 * bool(DETAIL.search(label)) + 8 * bool(DATE.search(around))
        if is_listing and not exact:
            kind = 'listing'
        elif in_main and not navigational and (exact or score >= 8 or ('/event/' in path and len(label) >= 5 and relevance(label) >= 0)):
            kind = 'detail'
        else:
            continue
        if kind == 'detail' and (label in ('詳細', 'こちら', '詳しくはこちら', 'もっと見る') and not exact):
            continue
        # Detect changes to the local listing row, not the whole shared page.
        signature = digest([label, around])
        row = {'url': target, 'label': label, 'signature': signature, 'kind': kind, 'score': max(1, score)}
        old = result.get(target)
        if old is None or row['score'] > old['score']:
            result[target] = row
    return sorted(result.values(), key=lambda r: r['url'])


def pending(db, url, kind, score, now, *, changed=False):
    existing = db.execute('SELECT state FROM watch_pending WHERE url=?', (url,)).fetchone()
    if existing:
        if changed:
            db.execute("UPDATE watch_pending SET state='pending',kind=?,score=MAX(score,?),attempts=0,last_error=NULL,added_at=? WHERE url=?",
                       (kind, score, now.isoformat(), url))
        elif existing[0] == 'pending':
            db.execute('UPDATE watch_pending SET score=MAX(score,?) WHERE url=?', (score, url))
        return
    # On migration do not re-fetch already structured individual details.
    done = kind == 'detail' and not changed and db.execute('SELECT 1 FROM simple_pages WHERE url=?', (url,)).fetchone()
    db.execute('INSERT INTO watch_pending(url,kind,score,state,added_at) VALUES (?,?,?,?,?)',
               (url, kind, score, 'done' if done else 'pending', now.isoformat()))


def queue_listing(db, url, label, origin):
    register(db, url, label, origin, 'candidate', 'listing link; waiting for list-page validation')


def reconsider_discoveries(db,registry,pilot,now):
    # Unknown domains stay review-only. Once a domain/scope has been separately
    # configured, existing discoveries become eligible without paying to find them again.
    hits=db.execute("SELECT url,title FROM watch_hits WHERE state='review_required'").fetchall()
    eligible_hits=[{'url':url,'title':title} for url,title in hits if site_scope(url,registry,pilot)]
    with db:
        for hit in eligible_hits:
            db.execute("UPDATE watch_sources SET state='candidate',reason='approved scope; reconsider listing' WHERE url=? AND state='review_required' AND reason LIKE 'outside approved%'",(hit['url'],))
            # A detail URL must remain a detail, not become a weekly listing.
            if not listing_label(hit['title'],hit['url']):
                db.execute("UPDATE watch_sources SET state='review_required',reason='detail; not a recurring list' WHERE url=? AND state='candidate'",(hit['url'],))
        ingest_hits(db,eligible_hits,registry,pilot,now)
        # Reconsider scoped list candidates that simply had too few links on
        # a previous run; never promote an unapproved external host.
        due=(now-timedelta(days=14)).isoformat()
        inactive=db.execute("SELECT url FROM watch_sources WHERE state='review_required' AND reason LIKE 'listing could not be established%' AND checked_at<=?",(due,)).fetchall()
        for (url,) in inactive:
            if site_scope(url,registry,pilot):
                db.execute("UPDATE watch_sources SET state='candidate',reason='periodic listing recheck' WHERE url=?",(url,))
    return len(eligible_hits)


def ingest_hits(db, hits, registry, pilot, now):
    """Retain every safe discovery; only approved sources enter the fetch queue."""
    for hit in hits:
        url = safe_url(hit.get('url', ''))
        if not url:
            continue
        title = str(hit.get('title') or url)[:300]
        is_allowed = site_scope(url, registry, pilot)
        listing = url if known_listing(db, url) or listing_label(title, url) else None
        state = 'review_required'
        with db:
            if not is_allowed:
                register(db, listing or url, title, 'dynamic', 'review_required', 'outside approved host/scope; not fetched')
            elif listing:
                queue_listing(db, listing, title, 'dynamic')
                state = 'listing_candidate'
            else:
                state = 'detail_candidate'
                pending(db, url, 'detail', 90, now)
            db.execute('''INSERT INTO watch_hits VALUES (?,?,?,?,?,?)
                ON CONFLICT(url) DO UPDATE SET title=excluded.title,last_seen=excluded.last_seen,
                state=excluded.state,listing_url=COALESCE(excluded.listing_url,watch_hits.listing_url)''',
                       (url, title, now.isoformat(), now.isoformat(), state, listing))


class Fetcher:
    """Same-host HTTPS, robots, polite bounded streaming. Conditional only for listings."""
    def __init__(self, registry, pilot, *, get=requests.get, sleep=time.sleep):
        self.registry, self.pilot, self.get, self.sleep = registry, pilot, get, sleep
        self.policies = {}

    def policy(self, url):
        p = urlsplit(url)
        host = p.netloc
        if host not in self.policies:
            with self.get(f'https://{host}/robots.txt', headers={'User-Agent': AGENT},
                          timeout=(8, 15), allow_redirects=False, stream=True) as r:
                if r.status_code not in (200, 404):
                    raise ValueError(f'robots HTTP {r.status_code}')
                data = bytearray()
                if r.status_code == 200:
                    for block in r.iter_content(chunk_size=65536):
                        data.extend(block)
                        if len(data) > 500_000:
                            raise ValueError('robots too large')
                robots = RobotFileParser()
                robots.parse(data.decode('utf-8', 'replace').splitlines() if data else ['User-agent: *', 'Disallow:'])
                self.policies[host] = robots
        return self.policies[host]

    def fetch(self, url, validators=None, *, scope=None):
        allowed_url = scope or (lambda target: site_scope(target, self.registry, self.pilot))
        if not allowed_url(url):
            raise ValueError('source not approved')
        origin = urlsplit(url).netloc
        robots = self.policy(url)
        headers = {'User-Agent': AGENT, **(validators or {})}
        for _ in range(4):
            if not robots.can_fetch(AGENT, url):
                raise ValueError('robots.txt disallows ' + url)
            delay=max(2, robots.crawl_delay(AGENT) or 0)
            if delay>30:
                raise ValueError('crawl delay exceeds pilot request window; deferred')
            self.sleep(delay)
            with self.get(url, headers=headers, timeout=(8, 20), allow_redirects=False, stream=True) as r:
                if r.status_code in (301, 302, 303, 307, 308):
                    target = safe_url(urljoin(url, r.headers.get('Location', '').strip()))
                    if not target or target == url or urlsplit(target).netloc != origin or not allowed_url(target):
                        raise ValueError('unsafe redirect')
                    url = target
                    # Validators were for the original URL, not the redirect target.
                    headers = {'User-Agent': AGENT}
                    continue
                if r.status_code == 304 and len(headers) > 1:
                    return None, r.headers
                if r.status_code != 200:
                    raise ValueError(f'HTTP {r.status_code}: {url}')
                limit = 8_000_000 if 'pdf' in r.headers.get('Content-Type', '').lower() or urlsplit(url).path.lower().endswith('.pdf') else 2_000_000
                data = bytearray()
                for block in r.iter_content(chunk_size=65536):
                    data.extend(block)
                    if len(data) > limit:
                        raise ValueError('page too large')
                return bytes(data), r.headers
        raise ValueError('too many redirects')


def detail_discovery(db, url, content, registry, pilot):
    """Discover real list links while visiting an individual event, no guessed paths."""
    found = [r for r in links(content, url, registry, pilot) if r['kind'] == 'listing']
    for row in found[:5]:
        queue_listing(db, row['url'], row['label'], 'detail_navigation')
    # If a known list already links to the detail, use it rather than guessing.
    parent = db.execute('SELECT parent FROM watch_links WHERE url=? ORDER BY parent LIMIT 1', (url,)).fetchone()
    listing = parent[0] if parent else (found[0]['url'] if len(found) == 1 else None)
    if listing:
        with db:
            db.execute('UPDATE watch_hits SET listing_url=? WHERE url=?', (listing, url))


def listing_validators(db, url, now):
    old = db.execute('SELECT state,etag,modified,digest,full_at FROM watch_sources WHERE url=?', (url,)).fetchone()
    if not old:
        raise ValueError('unregistered listing')
    _state, etag, modified, old_hash, full_at = old
    validators = {}
    if old_hash and full_at and now-datetime.fromisoformat(full_at) < FULL_INTERVAL:
        if etag:
            validators['If-None-Match'] = etag
        elif modified:
            validators['If-Modified-Since'] = modified
    return old, validators


def scan_one(db, url, registry, pilot, now, fetch, bodies):
    old, validators = listing_validators(db, url, now)
    state, _, _, old_hash, _ = old
    try:
        content, headers = fetch(url, validators)
        if content is None:
            if not validators:
                raise ValueError('304 without prior snapshot/validators')
            with db:
                db.execute("UPDATE watch_sources SET checked_at=?,last_result='not_modified' WHERE url=?", (now.isoformat(), url))
            return 'not_modified'
        body = compact_text(page_text(content, url))
        if not body:
            raise ValueError('empty listing')
        rows = links(content, url, registry, pilot)
        details = [r for r in rows if r['kind'] == 'detail' and not known_listing(db, r['url'])]
        if state == 'candidate' and len(details) < 2:
            with db:
                db.execute("UPDATE watch_sources SET state='review_required',reason='listing could not be established (fewer than two detail links)',checked_at=?,last_result='review_required' WHERE url=?", (now.isoformat(), url))
                # Still usable as an ordinary event document under the approved scope.
                pending(db, url, 'detail', 50, now)
            return 'review_required'
        # Hash main text AND normalized outgoing link metadata. No raw text stored.
        new_hash = digest([normalized(body), [(r['url'], r['kind'], r['signature']) for r in rows]])
        changed = new_hash != old_hash
        with db:
            if changed:
                previous = dict(db.execute('SELECT url,signature FROM watch_links WHERE parent=?', (url,)))
                db.execute('DELETE FROM watch_links WHERE parent=?', (url,))
                db.executemany('INSERT INTO watch_links VALUES (?,?,?,?,?,?)',
                               [(url, r['url'], r['label'], r['signature'], r['kind'], r['score']) for r in rows])
                pending(db, url, 'listing', 65, now, changed=bool(old_hash))
                for row in details:
                    target = row['url']
                    if target not in previous or previous[target] != row['signature']:
                        pending(db, target, 'detail', row['score']+20, now, changed=bool(old_hash))
                for row in [r for r in rows if r['kind'] == 'listing'][:5]:
                    db.execute('''INSERT OR IGNORE INTO watch_sources(url,title,origin,state,reason)
                                      VALUES (?,?,?,'candidate','linked listing; waiting for validation')''',
                                   (row['url'], row['label'], 'listing_navigation'))
                # A removed link is not proof of cancellation; just drop obsolete
                # unprocessed detail tasks if no remaining listing/search cites them.
                db.executemany("""DELETE FROM watch_pending WHERE kind='detail' AND state='pending'
                    AND url NOT IN (SELECT url FROM watch_links)
                    AND url NOT IN (SELECT url FROM watch_hits) AND url=?""",
                               [(u,) for u in set(previous)-{r['url'] for r in rows}])
            result = 'changed' if changed else 'same_hash'
            db.execute("""UPDATE watch_sources SET state='active',reason='',etag=?,modified=?,digest=?,
                checked_at=?,full_at=?,last_result=? WHERE url=?""",
                       (headers.get('ETag'), headers.get('Last-Modified'), new_hash,
                        now.isoformat(), now.isoformat(), result, url))
        # Reuse current body in this run only, including previous pending tasks.
        if db.execute("SELECT 1 FROM watch_pending WHERE url=? AND state='pending'", (url,)).fetchone():
            bodies[url] = body
        return result
    except ERRORS as exc:
        with db:
            db.execute("UPDATE watch_sources SET checked_at=?,last_result='failed' WHERE url=?", (now.isoformat(), url))
        return 'failed: ' + str(exc)[:150]


def scan(db, registry, pilot, now, fetch, limit, *, workers=1):
    bodies = {}
    outcomes = []
    # Prioritize least recently checked to give a growing registry fair service.
    rows = db.execute("""SELECT url,title FROM watch_sources WHERE state IN ('active','candidate')
        ORDER BY COALESCE(checked_at,''), CASE origin WHEN 'configured' THEN 0 ELSE 1 END,url""").fetchall()
    rows = [(url,title) for url,title in rows if site_scope(url,registry,pilot)][:limit]
    if workers <= 1:
        for url,title in rows:
            print('[固定一覧差分]',title,url,flush=True)
            status=scan_one(db,url,registry,pilot,now,fetch,bodies)
            outcomes.append({'url':url,'status':status})
        return outcomes,bodies
    # At most one request in flight per host. Only network fetching is parallel;
    # SQLite reads/writes, link discovery and result processing stay on the main thread.
    by_host=defaultdict(deque)
    for url,title in rows:
        by_host[urlsplit(url).netloc].append((url,title))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while by_host:
            batch=[]
            for host in list(by_host)[:workers]:
                url,title=by_host[host].popleft()
                if not by_host[host]:
                    del by_host[host]
                _,validators=listing_validators(db,url,now)
                print('[固定一覧差分]',title,url,flush=True)
                batch.append((url, pool.submit(fetch,url,validators)))
            for url,future in batch:
                def received(_url,_validators,future=future):
                    return future.result()
                status=scan_one(db,url,registry,pilot,now,received,bodies)
                outcomes.append({'url':url,'status':status})
    return outcomes,bodies


def queue_booking_details(db, catalog, registry, pilot, now, limit=12):
    """One-time detail enrichment of upcoming events with incomplete booking dates.

    A listing may identify an event without any application dates. Such a record
    never enters the booking-date delivery groups, so checking only selected
    LINE candidates cannot fill this gap. Resolve a unique official detail URL.
    """
    today, horizon = str(now.date()), str(now.date()+timedelta(days=90))
    processed = {url for url, in db.execute('SELECT url FROM simple_pages')}
    existing = dict(db.execute('SELECT url,state FROM watch_pending'))
    records = []
    for payload, in db.execute('SELECT payload FROM simple_events'):
        e = candidate_view(json.loads(payload))
        if (not suitable(e) or e.get('quality_state') == 'rejected'
                or e.get('status') in ('ended', 'cancelled', 'full', 'not_required')
                or e.get('reservation_type') not in ('advance', 'ticket', 'unknown')
                or (e.get('booking_start') and e.get('booking_end'))
                or not (today <= (e.get('start') or '') <= horizon)):
            continue
        # Only unstructured details, not indiscriminate weekly detail revisits.
        url = detail_url(e, catalog, registry, pilot)
        if url == e['source_url'] or url in processed or existing.get(url) in ('done','deferred_window'):
            continue
        records.append((bool(e.get('booking_start')), e.get('audience_type') == 'all_ages', e['start'], url))
    selected = list(dict.fromkeys(r[3] for r in sorted(records)))[:limit]
    with db:
        for url in selected:
            pending(db, url, 'detail', BOOKING_PRIORITY, now)
    return {'eligible_detail_urls': len({r[3] for r in records}), 'promoted': len(selected)}



def backlog(db, registry, pilot, bodies, now=None):
    if now is not None:
        defer_backlog(db, now)
    rows = []
    cooldown = set()
    if now is not None and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='official_attempts'").fetchone():
        cooldown = {url for url, in db.execute(
            "SELECT a.url FROM official_attempts a JOIN watch_pending p ON p.url=a.url WHERE a.status='not_found' AND a.checked_at>=? AND p.added_at<=a.checked_at",
            ((now-timedelta(days=28)).isoformat(),))}
    for url, kind, score, attempts in db.execute("""SELECT url,kind,score,attempts FROM watch_pending
        WHERE state='pending' ORDER BY attempts,score DESC,added_at,url"""):
        if url not in cooldown and safe_url(url) and site_scope(url, registry, pilot):
            label = db.execute('SELECT label FROM watch_links WHERE url=? ORDER BY score DESC LIMIT 1', (url,)).fetchone()
            if not label:
                label = db.execute('SELECT title FROM watch_hits WHERE url=?', (url,)).fetchone()
            title = label[0] if label else ''
            # New listing content offers many events, whereas calendar navigation
            # and low-information links are lower priority.
            adjustment = 45 if kind == 'listing' and url in bodies else 0
            if kind == 'detail' and daily_calendar_date(url):
                adjustment -= 35
            if kind == 'detail' and re.search(r'申込|申し込|受付開始|募集開始|予約開始|締切', title):
                adjustment += 22
            if kind == 'detail' and now is not None:
                # Date hints affect selection only. Date/weekday still undergo
                # independent confirmation from official detail fields.
                label_norm=unicodedata.normalize('NFKC',title)
                for delta in range(10):
                    day=now.date()+timedelta(days=delta)
                    if re.search(rf'(?<!\d)0?{day.month}\s*[月/-]\s*0?{day.day}(?!\d)',label_norm):
                        adjustment+=45 if delta<=3 else 18
                        break
                hit = db.execute('SELECT last_seen FROM watch_hits WHERE url=?', (url,)).fetchone()
                if hit and hit[0][:10] == str(now.date()):
                    adjustment += 35

            rows.append({'url': url, 'body': bodies.get(url, ''), 'site': urlsplit(url).netloc,
                         'score': score+adjustment+max(0,relevance(title)), 'attempts': attempts, 'kind': kind, 'label':title,
                         'booking_priority': score >= BOOKING_PRIORITY and kind == 'detail'})
    # Avoid starvation on large municipal calendars and repeated failed pages.
    ordered = [row for attempt in sorted({r['attempts'] for r in rows})
               for row in prioritize([r for r in rows if r['attempts'] == attempt])]
    # Reserve a small initial share for missing booking details, without
    # starving changed listing pages or sending repeatedly failed URLs first.
    promoted = [r for r in ordered if r['booking_priority'] and r['attempts'] == 0][:4]
    return promoted + [r for r in ordered if r not in promoted]


def finish(db, extraction):
    with db:
        for row in extraction:
            status = row['status']
            if status in ('cached', 'extracted'):
                db.execute("UPDATE watch_pending SET state='done',last_error=NULL WHERE url=?", (row['url'],))
            elif status != 'budget_or_call_limit':
                db.execute('UPDATE watch_pending SET attempts=attempts+1,last_error=? WHERE url=?',
                           (str(row.get('error') or status)[:200], row['url']))


def report(db):
    return {'sites': [{'seed': url, 'watch_listing': True,
                       'links': [{'url': u, 'label': label} for u, label in db.execute(
                           "SELECT url,label FROM watch_links WHERE parent=? AND kind='detail'", (url,))]}
                      for url, in db.execute("SELECT url FROM watch_sources WHERE state='active' UNION SELECT DISTINCT parent FROM watch_links")]}


def inventory(db):
    return {'sources': [dict(zip(('url','title','origin','state','reason','last_result','checked_at'), row, strict=True))
                        for row in db.execute('SELECT url,title,origin,state,reason,last_result,checked_at FROM watch_sources ORDER BY state,url')],
            'discoveries': [dict(zip(('url','title','state','listing_url','last_seen'), row, strict=True))
                            for row in db.execute('SELECT url,title,state,listing_url,last_seen FROM watch_hits ORDER BY url')],
            'backlog': dict(db.execute('SELECT state,COUNT(*) FROM watch_pending GROUP BY state'))}
