"""Conservative schedule metadata for the pilot."""
import re
from datetime import date


def enrich(event, raw):
    kind = raw.get('schedule_type')
    kind = kind if kind in ('daily', 'selected') else 'unknown'
    dates = raw.get('event_dates') or []
    if not isinstance(dates, list) or len(dates) > 366:
        raise ValueError('Invalid event dates')
    dates = sorted({date.fromisoformat(d).isoformat() for d in dates})
    if any(not event['start'] or not event['end'] or not event['start'] <= d <= event['end'] for d in dates):
        raise ValueError('Event date outside range')
    if kind == 'selected' and not dates:
        kind = 'unknown'
    event.update(schedule_type=kind, event_dates=dates)
    for key in ('event_times', 'parent_title'):
        event[key] = raw.get(key) if isinstance(raw.get(key), str) else None
    reservation = raw.get('reservation_type')
    event['reservation_type'] = reservation if reservation in ('advance', 'ticket', 'none') else 'unknown'


def eligible(event):
    age = event.get('age') or ''
    return not bool(re.fullmatch(r'(高校生|中学生|成人|大人)(のみ|限定|以上)?', age.strip()))
