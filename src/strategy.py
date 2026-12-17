"""Planning, attribution and candidate ranking for a bounded weekly run."""
import re
from collections import Counter
from datetime import timedelta
from urllib.parse import urlsplit

from src.discovery import relevance
from src.navi import classify


def dynamic_queue(candidates, today, outcomes, fresh_urls):
    """Prefer near-term child activities and new candidates, not old repeated hits."""
    last = {r.get('url'): r.get('status') for r in outcomes}
    unique = {c['url']: c for c in candidates if c['url'] not in fresh_urls}
    def score(c):
        title = c.get('title') or ''
        path = urlsplit(c['url']).path
        points = relevance(title)
        if re.search('受付|申込|募集|予約|月間|広報|カレンダー', title):
            points += 15
        for d in (today + timedelta(days=i) for i in range(15)):
            if re.search(rf'(?<!\d){d.month}[/月]0?{d.day}(?!\d)', title):
                points += 15
                break
        if re.search(r'\.pdf$|event|calendar', path, re.IGNORECASE):
            points += 5
        if last.get(c['url']) in ('failed', 'review_required'):
            points -= 15
        if c.get('discovered_on') == str(today):
            points += 15
        return points
    ordered = sorted(unique.values(), key=lambda c: (-score(c), c['url']))
    # Round-robin hosts so one large city does not consume the entire allowance.
    by_host = {}
    for c in ordered:
        by_host.setdefault(urlsplit(c['url']).netloc, []).append(c)
    result = []
    while any(by_host.values()):
        for queue in by_host.values():
            if queue:
                result.append(queue.pop(0))
    return result


def merge_queue(prior, new, today):
    # Old unresolved citations remain eligible for a bounded period; do not
    # keep requesting years-old cancelled or obsolete listings.
    oldest = str(today - timedelta(days=120))
    merged = {c['url']: dict(c) for c in prior if not c.get('last_seen') or c['last_seen'] >= oldest}
    for c in new:
        old = merged.get(c['url'], {})
        merged[c['url']] = {**old, **c,
                            'queries': list(dict.fromkeys(old.get('queries', []) + c.get('queries', []))),
                            'discovered_on': old.get('discovered_on') or str(today),
                            'last_seen': str(today)}
    return list(merged.values())


def group_counts(events, today):
    return {k: len(v) for k, v in classify(events, today).items()}


def review_domains(outcomes):
    return dict(Counter(urlsplit(r['url']).netloc for r in outcomes if r.get('status') == 'review_required'))
