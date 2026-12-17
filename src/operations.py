"""Conservative source freshness and operational reporting."""
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit


def checked(db, url, when=None):
    db.execute('CREATE TABLE IF NOT EXISTS source_checked(url TEXT PRIMARY KEY, checked TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS source_unverified(url TEXT PRIMARY KEY, reason TEXT)')
    with db:
        db.execute('INSERT OR REPLACE INTO source_checked VALUES (?,?)', (url, (when or datetime.now(UTC)).isoformat()))
        db.execute('DELETE FROM source_unverified WHERE url=?', (url,))


def unverified(db, url, reason):
    db.execute('CREATE TABLE IF NOT EXISTS source_unverified(url TEXT PRIMARY KEY, reason TEXT)')
    with db:
        db.execute('INSERT OR REPLACE INTO source_unverified VALUES (?,?)', (url, reason))


def freshness(db, events, now, days=8):
    db.execute('CREATE TABLE IF NOT EXISTS source_checked(url TEXT PRIMARY KEY, checked TEXT)')
    dates = dict(db.execute('SELECT url,checked FROM source_checked'))
    db.execute('CREATE TABLE IF NOT EXISTS source_unverified(url TEXT PRIMARY KEY, reason TEXT)')
    blocked = dict(db.execute('SELECT url,reason FROM source_unverified'))
    result = []
    for event in events:
        e = dict(event)
        stamp = dates.get(e['source_url'])
        e['last_checked'] = stamp
        e['freshness'] = ('unverified' if e['source_url'] in blocked else 'unknown' if not stamp else 'fresh' if -timedelta(minutes=1) <= now - datetime.fromisoformat(stamp) <= timedelta(days=days) else 'stale')
        if e['source_url'] in blocked:
            e['verification_issue'] = blocked[e['source_url']]
        result.append(e)
    return result


def location(event):
    e = dict(event)
    venue = e.get('venue') or ''
    host = urlsplit(e['source_url']).hostname
    if host == 'www.expo70-park.jp' and any(part in venue.lower() for part in ('moricara', '万博記念公園', '自然観察学習館', '自然文化園', '太陽の広場', 'お祭り広場', '東の広場', 'expo’70パビリオン', 'expo70パビリオン', '日本庭園', '下の広場', '上の広場')):
        e['city'] = '吹田市'
    if host == 'mitsui-shopping-park.com' and '/lalaport/expocity/' in e['source_url'] and 'EXPOCITY' in venue.upper():
        e['city'] = '吹田市'
    return e


def metrics(rows, searches):
    from collections import Counter
    return {'outcomes': dict(Counter(r['status'] for r in rows)), 'extracted_records': sum(r.get('events', 0) for r in rows if r['status'] == 'extracted'), 'search_requests': len(searches), 'search_tools': sum(s.get('tool_calls', 0) for s in searches)}
