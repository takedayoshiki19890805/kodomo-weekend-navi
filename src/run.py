"""Integrated preview, with explicit source approval and bounded paid requests."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from src.budget import Budget
from src.dynamic_search import merge_candidates, search
from src.history import scores
from src.integrated import collect, source_for
from src.multi_crawl import deduplicate, run, sources
from src.navi import connect
from src.pilot_delivery import prepare
from src.pipeline import ROOT, messages

CITIES = ('吹田市', '摂津市', '茨木市', '高槻市', '豊中市', '箕面市', '池田市', '島本町', '豊能町', '能勢町')


def plan(today, events, history=None):
    sat = today + timedelta(days=(5 - today.weekday()) % 7)
    sun = sat + timedelta(days=1)
    period = f'{sat} {sun}'
    base = [f'北摂 大阪 {period} イベント マルシェ',
            f'北摂 大阪 {period} 商業施設 住宅展示場 工作 ショー',
            f'北摂 大阪 {today:%Y年%m月} 親子 受付開始 募集開始',
            f'北摂 大阪 {today:%Y年%m月} 体験 申込締切']
    counts = {city: sum(e.get('city') == city for e in events) for city in CITIES}
    return base + [f'{city} {period} イベント 祭り 体験' for city in sorted(CITIES, key=lambda city: (counts[city], -(history or {}).get(city, 0)))]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--preview', action='store_true', required=True)
    p.add_argument('--allow-paid', action='store_true')
    p.add_argument('--max-queries', type=int, choices=range(11), default=6)
    p.add_argument('--monthly-allowance', type=int, default=800, choices=range(1, 1001))
    args = p.parse_args()
    today = datetime.now(ZoneInfo('Asia/Tokyo')).date()
    approved = [s for s in sources() if s['approved']]
    registry = [s for s in approved if s['detail_pattern']]
    if not args.allow_paid:
        print(json.dumps({'approved_sites': [s['id'] for s in registry],
                          'queries': plan(today, [])[:args.max_queries]}, ensure_ascii=False, indent=2))
        return
    load_dotenv(ROOT / '.env')
    key = os.getenv('OPENAI_API_KEY')
    if not key:
        p.error('Missing API key')
    folder = ROOT / 'data/pilot'
    folder.mkdir(parents=True, exist_ok=True)
    if not approved:
        p.error('No approved sources. Review config/multi_sources.json before paid collection.')
    reports, extraction = [], []
    ledger = folder / 'search-history.jsonl'
    history = scores(ledger, today)
    model = os.getenv('OPENAI_MODEL') or 'gpt-5.4-mini'
    with connect(folder / 'crawl.sqlite3') as db:
        budget = Budget(db, today.strftime('%Y-%m'), args.monthly_allowance)
        events, report = run(db, registry, True, key, model, 3, 2, 30, budget=budget)
        remaining = max(0, 5 - sum(r['calls'] for r in report))
        seen = set()
        for _ in range(args.max_queries):
            query = next((q for q in plan(today, events, history) if q not in seen), None)
            if query is None or sum(r['tool_calls'] for r in reports) >= 20:
                break
            if not budget.reserve('search', 30):
                break
            seen.add(query)
            item = search(query, key, os.getenv('OPENAI_SEARCH_MODEL') or 'gpt-5.4-mini')
            reports.append(item)
            before = {e['id'] for e in events}
            candidates = merge_candidates(reports)
            new = [c for c in candidates if c['url'] not in {r['url'] for r in extraction}]
            dynamic, rows = collect(db, new, approved, key, model, today.strftime('%Y-%m'),
                                    max_calls=remaining, budget=budget)
            remaining = max(0, remaining - sum(r.get('calls', 0) for r in rows))
            extraction.extend(rows)
            events = deduplicate(events + dynamic)
            with ledger.open('a') as stream:
                stream.write(json.dumps({'date': str(today), **item,
                                         'verified_events': len({e['id'] for e in events} - before)}, ensure_ascii=False) + '\n')
        candidates = merge_candidates(reports)
        allowance = {'reserved_yen': budget.reserved, 'limit_yen': budget.limit,
                     'warning': budget.reserved >= 600, 'estimated_only': True}
    events = deduplicate(events)
    clean = prepare(events, today, datetime.now(ZoneInfo('Asia/Tokyo')),
                    url_check=lambda url: source_for(url, approved) is not None)
    result = messages(clean, today)
    if not clean:
        result[0]['text'] = '【収集未完了・配信不可】承認済み情報を取得できませんでした。'
    output = {'allowance': allowance, 'fixed': report, 'search': reports, 'candidates': candidates, 'extraction': extraction, 'events': clean,
              'messages': result, 'preview_sha256': hashlib.sha256(json.dumps(result, sort_keys=True).encode()).hexdigest()}
    (folder / 'integrated-preview.json').write_text(json.dumps(output, ensure_ascii=False, indent=2))
    print('Events:', len(clean), 'Candidates:', len(candidates), 'No LINE send')
    print('Saved:', folder / 'integrated-preview.json')


if __name__ == '__main__':
    main()
