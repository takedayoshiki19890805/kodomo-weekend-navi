"""Independent, opt-in AI extraction benchmark; never changes event records."""
import argparse
import fcntl
import json
import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from src.live import extract_page, verified_events
from src.meter import Meter
from src.navi import connect
from src.pipeline import ROOT

FIXTURES = ROOT / 'config' / 'structure_benchmark.json'
FIELDS = ('start', 'end', 'booking_start', 'booking_end', 'booking_start_time', 'booking_end_time', 'booking_end_kind')


def evaluate(expected, actual):
    remaining = list(actual)
    correct = total = matched = 0
    differences = []
    for want in expected:
        # Match title and event date when possible; retain date errors in score.
        got = next((e for e in remaining if e['title'] == want['title'] and e.get('start') == want.get('start')), None)
        if got is None:
            got = next((e for e in remaining if e['title'] == want['title']), None)
        fields = [k for k in FIELDS if k in want]
        total += len(fields)
        if got is None:
            differences.append({'title': want['title'], 'issue': 'missing_event'})
            continue
        remaining.remove(got)
        matched += 1
        for k in fields:
            if got.get(k) == want[k]:
                correct += 1
            else:
                differences.append({'title': want['title'], 'field': k, 'expected': want[k], 'actual': got.get(k)})
    return {'expected': len(expected), 'actual': len(actual), 'matched': matched,
            'field_correct': correct, 'field_total': total, 'extra_titles': [e['title'] for e in remaining],
            'differences': differences}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--allow-paid', action='store_true')
    p.add_argument('--max-cases', type=int, choices=range(1, 9), default=3)
    p.add_argument('--run-limit-yen', type=int, choices=range(10, 81), default=30)
    p.add_argument('--folder', type=Path, default=ROOT/'data/pilot')
    args = p.parse_args()
    cases = json.loads(FIXTURES.read_text())
    if not args.allow_paid:
        print(json.dumps({'mode': 'plan_only', 'cases': [c['id'] for c in cases], 'paid_requests': 0}, ensure_ascii=False, indent=2))
        return
    load_dotenv(ROOT/'.env')
    key = os.getenv('OPENAI_API_KEY')
    model = os.getenv('OPENAI_MODEL') or 'gpt-5.4-mini'
    if not key or model not in ('gpt-5.4-mini', 'gpt-5.4-mini-2026-03-17'):
        p.error('Missing key or unsupported metered model')
    args.folder.mkdir(parents=True, exist_ok=True)
    with (args.folder/'.unified.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            p.error('Collection already running')
        with connect(args.folder/'crawl.sqlite3') as db:
            meter = Meter(db, datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m'), 800)
            before = meter.reserved
            meter.limit = min(800, before+args.run_limit_yen)
            results = []
            for case in cases[:args.max_cases]:
                if not meter.reserve('structure_benchmark', 10):
                    break
                try:
                    raw, usage = extract_page(case['text'], key, model)
                    meter.settle(usage)
                    actual = verified_events(raw, case['text'], 'https://example.org/benchmark')
                    results.append({'id': case['id'], **evaluate(case['expected'], actual)})
                except (requests.RequestException, ValueError, TypeError, KeyError, OSError) as exc:
                    # Record failure and stop rather than spend on repeated errors.
                    results.append({'id': case['id'], 'error': type(exc).__name__, 'detail': str(exc)[:300]})
                    break
            report = {'mode': 'paid_benchmark', 'model': model, 'cases': results,
                      'estimated_yen': round(meter.reserved-before, 3), 'planned': args.max_cases,
                      'note': 'Synthetic and report-excerpt fixtures, not representative live-site accuracy.'}
            (args.folder/'structure-benchmark.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
            print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
