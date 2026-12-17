"""Free, bounded discovery audit; no AI calls or delivery."""
import argparse
import hashlib
import json
import re
from datetime import datetime, timedelta
from urllib.parse import unquote, urlsplit
from urllib.robotparser import RobotFileParser
from zoneinfo import ZoneInfo

import requests
from pypdf.errors import PyPdfError

from src.crawl import AGENT, fetch
from src.discovery import relevance, save_attempt
from src.integrated import page_text
from src.multi_crawl import allowed, sources
from src.navi import connect
from src.pipeline import ROOT
from src.source_inspect import candidate_links


def candidates(content, source, today=None):
    today = today or datetime.now(ZoneInfo('Asia/Tokyo')).date()
    rows = []
    for url, label in candidate_links(content, source['url']).items():
        exact = bool(source.get('detail_pattern') and allowed(url, source))
        path = unquote(urlsplit(url).path)
        if source.get('scope') and not path.startswith(source['scope']):
            continue
        score = relevance(label) + 10 * exact + 5 * bool(re.search('親子|子ども|こども|工作|体験|クリスマス|イベント|募集|講座|おはなし', label))
        score += 3 * bool(re.search(r'event|calendar|\.pdf$', path, re.IGNORECASE))
        score -= 20 * bool(re.search('クーポン|ポイント還元|注意事項|利用規約', label))
        score += 12 * bool(re.search('申込|申し込|予約|募集|受付|カレンダー|月間予定|広報', label))
        if any(re.search(rf'(?<!\d){d.month}\s*[/月]\s*0?{d.day}(?!\d)', label) for d in (today + timedelta(days=i) for i in range(15))):
            score += 18
        if re.search(r'/index\.html$|/$|calendar', path, re.IGNORECASE) and re.search('イベント|カレンダー|講座|子育て', label):
            score += 8
        if source.get('newsletter'):
            if re.search('すくすく|施設の催し|パパママ|いばらきっず|子育て|イベント|募集', label):
                score += 25
            if re.search(rf'(?:{today.year}年|令和{today.year-2018}年)', label):
                score += 15
            next_month = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
            if any(re.search(rf'(?<!\d){month}月号', label) for month in (today.month,next_month.month)):
                score += 25
            if 'HTML版' in label:
                score += 12
            if '全ページ' in label or '一括' in label:
                score -= 25
        if re.search('利用規約|貸出案内|採用|商品|ポイント|住まいづくり|予防接種|健診', label):
            score -= 35
        rows.append({'url': url, 'label': label, 'score': score, 'pattern_match': exact})
    return sorted(rows, key=lambda row: -row['score'])


def audit(db, registry, folder, max_pages=10):
    cache = folder / 'audit-cache'
    cache.mkdir(parents=True, exist_ok=True)
    report = []
    for source in registry:
        row = {'site': source['id'], 'seed': source['url'], 'links': [], 'pages': [], 'errors': []}
        report.append(row)
        print('[無料巡回]', source['name'], flush=True)
        try:
            p = urlsplit(source['url'])
            r = requests.get(f'{p.scheme}://{p.netloc}/robots.txt', timeout=20, headers={'User-Agent': AGENT}, allow_redirects=False)
            if r.status_code not in (200, 404):
                raise ValueError(f'robots HTTP {r.status_code}')
            robots = RobotFileParser()
            robots.parse(r.text.splitlines() if r.status_code == 200 else ['User-agent: *', 'Disallow:'])
            seed = fetch(source['url'], robots)
            row['links'] = candidates(seed, source)
            selected = [x['url'] for x in row['links'] if x['score'] > 0][:max_pages]
            # Reserve part of the bounded queue for detail pages discovered
            # from a calendar/listing, not just the root navigation.
            initial = 1 if source.get('newsletter') else max(1, max_pages*2//3)
            queue = [source['url'], *selected[:initial if max_pages else 0]]
            for url in queue:
                entry = {'url': url}
                row['pages'].append(entry)
                try:
                    content = seed if url == source['url'] else fetch(url, robots)
                    name = hashlib.sha256(url.encode()).hexdigest()
                    (cache / (name + '.bin')).write_bytes(content)
                    body = page_text(content, url)
                    save_attempt(db, url, body)
                    entry.update(status='saved', chars=len(body), cache=name + '.bin')
                    if url != source['url'] and not content.startswith(b'%PDF-'):
                        extra = candidates(content, {**source, 'url': url})
                        known = {x['url'] for x in row['links']}
                        row['links'].extend(x for x in extra if x['url'] not in known)
                        new_links = [x['url'] for x in extra if x['score'] >= 20 and x['url'] not in queue]
                        if source.get('newsletter'):
                            new_links = new_links[:2]
                        queue.extend(u for u in new_links if len(queue) < 1 + max_pages)
                except (ValueError, requests.RequestException, OSError, PyPdfError) as exc:
                    entry.update(status='failed', error=str(exc)[:300])
                if len(row['pages']) == len(queue):
                    queue.extend(u for u in selected if u not in queue and len(queue) < 1 + max_pages)
                print(' ', entry['status'], url, flush=True)
        except (ValueError, requests.RequestException, OSError, PyPdfError) as exc:
            row['errors'].append(str(exc)[:300])
        finally:
            output = {'date': datetime.now(ZoneInfo('Asia/Tokyo')).isoformat(), 'sites': report}
            temp = folder / 'audit-report.tmp'
            temp.write_text(json.dumps(output, ensure_ascii=False, indent=2))
            temp.replace(folder / 'audit-report.json')
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--personal-pilot', action='store_true')
    p.add_argument('--max-pages', type=int, choices=range(31), default=10)
    p.add_argument('--folder', default=ROOT / 'data/pilot', type=type(ROOT))
    args = p.parse_args()
    registry = [s for s in sources() if s.get('approved') or args.personal_pilot]
    if not registry:
        p.error('No approved sources; personal pilot requires explicit opt-in')
    args.folder.mkdir(parents=True, exist_ok=True)
    with connect(args.folder / 'crawl.sqlite3') as db:
        rows = audit(db, registry, args.folder, args.max_pages)
    print(json.dumps([{'site': r['site'], 'links': len(r['links']), 'saved': sum(x['status'] == 'saved' for x in r['pages']), 'errors': r['errors']} for r in rows], ensure_ascii=False, indent=2))
    print(args.folder / 'audit-report.json')


if __name__ == '__main__':
    main()
