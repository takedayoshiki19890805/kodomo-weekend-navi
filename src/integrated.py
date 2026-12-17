"""Approved dynamic pages, shared extraction cache and conservative request ledger."""
import io
import json
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests
from pypdf.errors import PyPdfError

from src.crawl import AGENT, body_text, fetch
from src.discovery import save_attempt
from src.efficiency import compact_text
from src.extraction_cache import fingerprint, matches
from src.live import extract_page, verified_events
from src.multi_crawl import allowed
from src.operations import checked, location, unverified
from src.pipeline import replace_events


def source_for(url, registry):
    return next((s for s in registry if s.get('approved') and (
        (s.get('detail_pattern') and allowed(url, s)) or
        url in s.get('approved_urls', []))), None)


def page_text(content, url):
    if content.startswith(b'%PDF-') or urlsplit(url).path.lower().endswith('.pdf'):
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(content))
        if len(reader.pages) > 60:
            raise ValueError('PDF exceeds 60 pages')
        return '\n\n'.join(page.extract_text(extraction_mode='layout') or page.extract_text() or '' for page in reader.pages)
    return body_text(content)


def chunks(body, limit=12000, overlap=1000):
    if not body.strip() or limit <= overlap or overlap < 0:
        raise ValueError('Invalid text or chunk limits')
    result = []
    start = 0
    while start < len(body):
        end = min(start + limit, len(body))
        result.append(body[start:end])
        if end == len(body):
            break
        start = end - overlap
    return result


def collect(db, candidates, registry, key, model, month, max_calls=5, month_limit=30, budget=None, max_pages=20):
    db.execute('CREATE TABLE IF NOT EXISTS extracted(url TEXT PRIMARY KEY, digest TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS multi_usage(month TEXT, tokens INTEGER)')
    db.commit()
    used = db.execute('SELECT COUNT(*) FROM multi_usage WHERE month=?', (month,)).fetchone()[0]
    calls = 0
    fresh = set()
    report = []
    fetched = 0
    policies = {}
    for candidate in candidates:
        url = candidate['url']
        print(f'[解析] {url}', flush=True)
        source = source_for(url, registry)
        row = {'url': url, 'status': 'review_required'}
        report.append(row)
        if not source:
            continue
        if fetched >= max_pages:
            row['status'] = 'page_limit'
            continue
        fetched += 1
        try:
            p = urlsplit(url)
            if p.netloc not in policies:
                r = requests.get(f'{p.scheme}://{p.netloc}/robots.txt', timeout=15,
                                 headers={'User-Agent': AGENT}, allow_redirects=False)
                if r.status_code not in (200, 404):
                    raise ValueError(f'robots HTTP {r.status_code}')
                robots = RobotFileParser()
                robots.parse(r.text.splitlines() if r.status_code == 200 else ['User-agent: *', 'Disallow:'])
                policies[p.netloc] = robots
            body = page_text(fetch(url, policies[p.netloc]), url)
            save_attempt(db, url, body)
            if matches(db, url, body, model):
                fresh.add(url)
                checked(db, url)
                row['status'] = 'cached'
                continue
            unverified(db, url, 'changed_or_not_extracted')
            body = compact_text(body)
            parts = chunks(body)
            if len(parts) > 10:
                raise ValueError('Too many text chunks')
            digest = fingerprint(body, model)
            if calls + len(parts) > max_calls or used + len(parts) > month_limit:
                row['status'] = 'budget_skipped'
                continue
            if budget is not None and budget.reserved + 10 * len(parts) > budget.limit:
                row['status'] = 'budget_skipped'
                continue
            found = {}
            usage = {'total_tokens': 0}
            row['calls'] = 0
            for part in parts:
                if budget is not None and not budget.reserve('extract', 10):
                    raise ValueError('Budget exhausted')
                calls += 1
                used += 1
                row['calls'] += 1
                with db:
                    cursor = db.execute('INSERT INTO multi_usage VALUES (?,0)', (month,))
                raw, part_usage = extract_page(part, key, model)
                tokens = int(part_usage.get('total_tokens', 0))
                if hasattr(budget, 'settle'):
                    budget.settle(part_usage)
                usage['total_tokens'] += tokens
                with db:
                    db.execute('UPDATE multi_usage SET tokens=? WHERE rowid=?',
                               (tokens, cursor.lastrowid))
                for event in verified_events(raw, part, url, partial=True, errors=row.setdefault('rejected', [])):
                    found[event['id']] = event
            events = list(found.values())
            for event in events:
                event.update(location(event))
                if event.get('quality_state') != 'verified':
                    event['city'] = event.get('city') or source.get('city')
            if row.get('rejected'):
                row.update(status='retry_required', verified_partial=len(events), usage=usage)
                # Keep old records but do not present them as newly verified.
                continue
            replace_events(db, url, digest, events)
            checked(db, url)
            fresh.add(url)
            row.update(status='extracted', events=len(events), usage=usage)
        except (ValueError, requests.RequestException, KeyError, TypeError, OSError, PyPdfError) as exc:
            row.update(status='failed', error=type(exc).__name__, detail=str(exc)[:300])
            unverified(db, url, 'fetch_or_extract_failed')
            if isinstance(exc, requests.HTTPError):
                max_calls = calls
    return [json.loads(r[0]) for r in db.execute('SELECT payload FROM events')
            if json.loads(r[0]).get('source_url') in fresh], report
