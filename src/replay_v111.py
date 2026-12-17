"""Reprocess a saved v1 report without network, API calls or delivery writes."""
import argparse
import json
from datetime import date
from pathlib import Path

from src.multi_crawl import sources
from src.navi import classify
from src.pilot_delivery import prepare
from src.pipeline import messages
from src.quality_v109 import clean_events, gap_query
from src.v1 import coverage


def replay(snapshot):
    today = date.fromisoformat(snapshot['date'])
    old = snapshot['events']
    revised = prepare(clean_events(old), today, url_check=lambda u: u.startswith('https://'))
    fresh = [e for e in revised if e.get('freshness') == 'fresh']
    old_ids = {e['id']: e for e in old}
    revised_ids = {e['id'] for e in revised}
    query_plan = []
    for _ in range(10):
        q = gap_query(today, fresh, set(query_plan))
        if not q:
            break
        query_plan.append(q)
    return {
        'replay_only': True, 'date': str(today), 'fixed_sources': len(sources()),
        'old_inventory_count': len(old), 'new_inventory_count': len(revised),
        'old_coverage': snapshot['coverage'], 'revised_coverage': coverage(revised, today),
        'fresh_only_coverage': coverage(fresh, today),
        'removed_titles': [e['title'] for i, e in old_ids.items() if i not in revised_ids],
        'changed_booking_ends': [{'title': e['title'], 'old': old_ids[e['id']].get('booking_end'), 'new': e.get('booking_end')}
                                 for e in revised if old_ids[e['id']].get('booking_end') != e.get('booking_end')],
        'displayed_card_counts': {k: len(v) for k, v in classify(fresh, today).items()},
        'query_plan': query_plan, 'messages': messages(fresh, today),
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('report', type=Path)
    p.add_argument('--output', type=Path, default=Path('data/pilot/v1.0.11-replay.json'))
    args = p.parse_args()
    result = replay(json.loads(args.report.read_text()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps({k: v for k, v in result.items() if k not in ('messages', 'query_plan')}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
