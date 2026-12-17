import argparse
import hashlib
import json
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from src.schedule import actual_dates

ROOT = Path(__file__).resolve().parents[1]
AGENT = 'KodomoWeekendNavi/0.1'


def connect(path):
    db = sqlite3.connect(path)
    db.executescript('''CREATE TABLE IF NOT EXISTS snapshots(url TEXT PRIMARY KEY, digest TEXT, body TEXT, checked TEXT DEFAULT CURRENT_TIMESTAMP); CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, payload TEXT NOT NULL);''')
    return db


def collect(db, source):
    if not source.get('approved'):
        return 'skipped: review required'
    url = source['url']
    p = urlparse(url)
    robots = RobotFileParser()
    policy = requests.get(f'{p.scheme}://{p.netloc}/robots.txt', timeout=20, headers={'User-Agent': AGENT}, allow_redirects=False)
    if policy.status_code != 200:
        return 'skipped: robots unavailable'
    robots.parse(policy.text.splitlines())
    if not robots.can_fetch(AGENT, url):
        return 'skipped: robots'
    response = requests.get(url, timeout=20, headers={'User-Agent': AGENT}, allow_redirects=False)
    if response.status_code != 200:
        return 'skipped: HTTP status ' + str(response.status_code)
    response.raise_for_status()
    soup = BeautifulSoup(response.content, 'lxml')
    for node in soup(['script', 'style', 'nav', 'footer', 'header']):
        node.decompose()
    body = soup.get_text(' ', strip=True)
    return store_snapshot(db, url, body)


def store_snapshot(db, url, body):
    digest = hashlib.sha256(body.encode()).hexdigest()
    old = db.execute('SELECT digest FROM snapshots WHERE url=?', (url,)).fetchone()
    db.execute('INSERT OR REPLACE INTO snapshots(url,digest,body) VALUES(?,?,?)', (url,digest,body))
    db.commit()
    return 'unchanged' if old and old[0] == digest else 'changed'


def classify(events, today):
    monday = today - timedelta(days=today.weekday())
    sat, sun = monday + timedelta(days=5), monday + timedelta(days=6)
    next_mon, next_sun = monday + timedelta(days=7), monday + timedelta(days=13)
    result = {k: [] for k in ('weekend','booking_start','booking_end','urgent','open','booking_soon')}
    for e in events:
        if e.get('event_status') == 'cancelled' or e.get('status') in ('cancelled', 'full') or (e.get('end') and e['end'] < today.isoformat()):
            continue
        def d(k, e=e):
            return date.fromisoformat(e[k]) if e.get(k) else None
        bs, be = d('booking_start'), d('booking_end')
        weekend = actual_dates(e, max(today, sat), sun)
        if weekend and e.get('status') != 'ended':
            result['weekend'].append(e)
        if bs and today <= bs <= sun and e.get('status') == 'upcoming':
            result['booking_soon'].append(e)
        if e.get('status') != 'ended' and bs and next_mon <= bs <= next_sun:
            result['booking_start'].append(e)
        if e.get('status') != 'ended' and be and next_mon <= be <= next_sun:
            result['booking_end'].append(e)
        if be and today <= be <= sun and e.get('status') != 'ended':
            result['urgent'].append(e)
        if e.get('status') == 'open' and (not bs or bs <= today) and (not be or today <= be):
            result['open'].append(e)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['collect','preview','demo'])
    args = parser.parse_args()
    if args.command == 'demo':
        events = json.loads((ROOT/'data/demo.json').read_text())
        today = date(2026,12,17)
    else:
        db = connect(ROOT/'data/events.sqlite3')
        if args.command == 'collect':
            for s in json.loads((ROOT/'config/sources.json').read_text()):
                try:
                    print(s['name'], collect(db,s))
                except requests.RequestException as exc:
                    print(s['name'], 'ERROR', exc)
            return
        events = [json.loads(row[0]) for row in db.execute('SELECT payload FROM events')]
        today = date.today()
    groups = classify(events,today)
    limits = {'weekend':10,'booking_start':5,'booking_end':5,'urgent':3,'open':10}
    print(json.dumps({k:{'total':len(v),'cards':v[:limits[k]]} for k,v in groups.items()},ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
