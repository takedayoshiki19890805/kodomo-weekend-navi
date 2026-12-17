"""Free audit of saved extraction evidence. No API calls or DB writes."""
import argparse
import json
from datetime import date, timedelta
from pathlib import Path

from src.structure import booking_issues, period


def audit(snapshot):
    events = snapshot['events']
    today = date.fromisoformat(snapshot['date'])
    mon = today - timedelta(days=today.weekday()) + timedelta(days=7)
    sun = mon + timedelta(days=6)
    deliverable = {e['id'] for e in snapshot.get('deliverable_events', [])}
    problems = []
    for e in events:
        issues = booking_issues(e)
        if issues:
            quotes = e.get('field_evidence') or {}
            problems.append({'title': e['title'], 'url': e['source_url'],
                             'booking_start': e.get('booking_start'), 'booking_end': e.get('booking_end'),
                             'quotes': {k: quotes[k] for k in ('booking', 'booking_start', 'booking_end') if quotes.get(k) and period(quotes[k])},
                             'issues': issues})
    candidates = {key: [{'title': e['title'], 'date': e[key], 'in_previous_delivery_inventory': e['id'] in deliverable,
                         'freshness': e.get('freshness'), 'url': e['source_url']}
                        for e in events if e.get(key) and str(mon) <= e[key] <= str(sun)]
                  for key in ('booking_start', 'booking_end')}
    return {'audit_only': True, 'date': str(today), 'records': len(events), 'next_week': [str(mon), str(sun)],
            'explicit_range_issues': len(problems), 'problems': problems, 'stored_date_candidates': candidates,
            'limitation': 'Evidence excerpts only; no source-page completeness or live AI accuracy measured.'}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('report', type=Path)
    p.add_argument('--output', type=Path, default=Path('data/pilot/structure-audit.json'))
    args = p.parse_args()
    result = audit(json.loads(args.report.read_text()))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
