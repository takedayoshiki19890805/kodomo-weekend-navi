"""Bounded multi-page batches and conservative date evidence checks."""
import re
from collections import deque
from datetime import date


def explicit_date(text):
    match = re.search(r'(?:令和|R)\s*(\d{1,2})[年.\s]+(\d{1,2})[月/]\s*(\d{1,2})', text or '', re.IGNORECASE)
    if match:
        y, m, d = map(int, match.groups())
        try:
            return str(date(y + 2018, m, d))
        except ValueError:
            return None
    return None


def correct_dates(event):
    e = dict(event)
    evidence = e.get('field_evidence') or {}
    for field in ('booking_start', 'booking_end'):
        quote = evidence.get(field) or ''
        # A period quote can contain both endpoints; do not treat the first
        # endpoint as the closing date. The range parser handles this later.
        value = explicit_date(quote) if not (field == 'booking_end' and re.search(r'から|[〜～~]', quote)) else None
        if value:
            e[field] = value
    if e.get('booking_end') and ('キャンセル待ち' in (e.get('booking_note') or '')):
        e['booking_end'] = None
        e['booking_end_time'] = None
    if e.get('booking_start') and e.get('booking_end') and e['booking_start'] > e['booking_end']:
        e['booking_end'] = None
        e['booking_end_time'] = None
    return e


def prioritize(rows):
    groups = {}
    for row in sorted(rows, key=lambda r: -(r['score'] + 10 * bool(re.search('予約|申込|募集|受付', r['body'])) + min(12, r.get('date_signals', 0)))):
        groups.setdefault(row['site'], deque()).append(row)
    while any(groups.values()):
        for queue in groups.values():
            if queue:
                yield queue.popleft()


def batches(rows):
    batch = []
    size = 0
    for row in prioritize(rows):
        n = len(row['body']) + 100
        if n > 12000:
            continue
        if batch and (size + n > 12000 or len(batch) >= 4):
            yield batch
            batch, size = [], 0
        batch.append(row)
        size += n
    if batch:
        yield batch


def compact_text(body):
    """Remove only repeated blank lines and exact navigation-only lines."""
    navigation = {'ホーム', 'トップページ', 'サイトマップ', 'ページの先頭へ', 'メニュー', '検索', '閉じる'}
    return '\n'.join(line for line in body.splitlines() if line.strip() and line.strip() not in navigation)


def date_signals(body):
    """Candidate signals, not verified event dates."""
    return re.findall(r'(?:令和\s*\d+年|R\d+[.]|20\d{2}年)?\s*\d{1,2}[月/]\s*\d{1,2}(?:日)?', body)
