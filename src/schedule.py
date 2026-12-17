"""Conservative schedule metadata for the pilot."""
import re
import unicodedata
from datetime import date, timedelta


def enrich(event, raw):
    kind = raw.get('schedule_type')
    kind = kind if kind in ('daily', 'selected', 'weekly') else 'unknown'
    dates = raw.get('event_dates') or []
    if not isinstance(dates, list) or len(dates) > 366:
        raise ValueError('Invalid event dates')
    dates = sorted({date.fromisoformat(d).isoformat() for d in dates})
    if any(not event['start'] or not event['end'] or not event['start'] <= d <= event['end'] for d in dates):
        raise ValueError('Event date outside range')
    if kind == 'selected' and not dates:
        kind = 'unknown'
    weekdays = raw.get('weekdays') or []
    if not isinstance(weekdays, list) or any(type(d) is not int or not 0 <= d <= 6 for d in weekdays):
        raise ValueError('Invalid weekdays')
    excluded = raw.get('excluded_dates') or []
    if not isinstance(excluded, list) or len(excluded) > 366:
        raise ValueError('Invalid excluded dates')
    excluded = sorted({date.fromisoformat(d).isoformat() for d in excluded})
    if kind == 'weekly' and not weekdays:
        kind = 'unknown'
    event.update(schedule_type=kind, event_dates=dates, weekdays=sorted(set(weekdays)), excluded_dates=excluded)
    for key in ('booking_start_time', 'booking_end_time', 'schedule_note', 'booking_note', 'display_title', 'summary'):
        event[key] = raw.get(key) if isinstance(raw.get(key), str) else None
    event['booking_method'] = raw.get('booking_method') if raw.get('booking_method') in ('first_come', 'lottery', 'ticket', 'none') else 'unknown'
    event['event_status'] = 'cancelled' if event.get('status') == 'cancelled' else 'unknown'
    event['booking_status'] = event.get('status', 'unknown')
    event['schema_version'] = 2
    slots = raw.get('time_slots') or []
    if not isinstance(slots, list) or any(not isinstance(slot, dict) for slot in slots):
        raise ValueError('Invalid time slots')
    event['time_slots'] = slots
    evidence = raw.get('field_evidence') or {}
    if not isinstance(evidence, dict) or any(not isinstance(v, str) for v in evidence.values()):
        raise ValueError('Invalid field evidence')
    event['field_evidence'] = evidence
    for key in ('event_times', 'parent_title'):
        event[key] = raw.get(key) if isinstance(raw.get(key), str) else None
    reservation = raw.get('reservation_type')
    event['reservation_type'] = reservation if reservation in ('advance', 'ticket', 'none') else 'unknown'


def eligible(event):
    """0–12歳を対象とし、明示された年齢下限・成人限定を除外する。"""
    age = unicodedata.normalize('NFKC', event.get('age') or '').strip()
    if re.search(r'(親子|乳幼児|未就学|小学生|子ども|こども|子供)', age):
        return True
    if re.search(r'(?<!\d)(1[3-9]|[2-9]\d)\s*(?:歳|才|さい)(?:以上|から|〜|~|限定|のみ)', age):
        return False
    return not bool(re.search(r'^(?:高校生|中学生|成人|大人|シニア|高齢者)(?:のみ|限定|以上|向け|対象)?(?:$|[（(、 ,])', age))


def actual_dates(event, first, last):
    """Return confirmed dates inside a bounded query window, without mutating the event."""
    if not event.get('start'):
        return []
    start = date.fromisoformat(event['start'])
    end = date.fromisoformat(event.get('end') or event['start'])
    first, last = max(first, start), min(last, end)
    kind = event.get('schedule_type')
    if kind == 'unknown' and start != end:
        return []
    if kind == 'selected':
        candidates = [date.fromisoformat(d) for d in event.get('event_dates', [])]
    else:
        candidates = [first + timedelta(days=i) for i in range((last - first).days + 1)]
    return sorted({d for d in candidates if first <= d <= last
                   and d.isoformat() not in event.get('excluded_dates', [])
                   and (kind != 'weekly' or d.weekday() in event.get('weekdays', []))})
