"""Booking state calculated independently of event dates (JST)."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

JST = ZoneInfo('Asia/Tokyo')


def booking_status(event, today):
    now = today.astimezone(JST) if isinstance(today, datetime) and today.tzinfo else today
    day = now.date() if isinstance(now, datetime) else now
    status = event.get('status', 'unknown')
    if event.get('event_status') == 'cancelled' or status == 'cancelled':
        return 'cancelled'
    if status in ('full', 'ended'):
        return status
    if event.get('reservation_type') == 'none' or status == 'not_required':
        return 'not_required'
    start, end = event.get('booking_start'), event.get('booking_end')
    iso = day.isoformat()
    if end and end < iso:
        return 'ended'
    if start and start > iso:
        return 'upcoming'
    if isinstance(now, datetime):
        for field, boundary, result in [('booking_end_time', end, 'ended'), ('booking_start_time', start, 'upcoming')]:
            value = event.get(field)
            if boundary == iso and value:
                if result == 'ended' and value == '24:00':
                    continue
                try:
                    limit = time.fromisoformat(value)
                except ValueError:
                    return 'unknown'
                if (result == 'ended' and now.time() >= limit) or (result == 'upcoming' and now.time() < limit):
                    return result
    if start and end and start <= iso <= end:
        return 'open'
    # Explicitly open at source with no contradictory boundary. Freshness is
    # checked by the integrated pipeline; do not infer from a start alone.
    if status == 'open' and (not start or start <= iso) and (not end or iso <= end):
        return 'open'
    return 'unknown'
