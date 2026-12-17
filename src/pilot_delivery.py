"""Review and deliver an existing pilot snapshot without calling OpenAI."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from src.booking import booking_status
from src.crawl import detail_url
from src.delivery import send
from src.navi import classify
from src.pipeline import ROOT, messages
from src.quality import correct, relevant
from src.schedule import eligible


def prepare(events, today, now=None, url_check=detail_url):
    clean = []
    for original in events:
        if not url_check(original['source_url']) or not eligible(original) or not relevant(original):
            continue
        e = dict(original) if original.get('quality_state') == 'verified' else correct(original)
        e['status'] = booking_status(e, now or today)
        e['booking_status'] = e['status']
        if (
            e.get('quality_state') != 'verified'
            and e.get('schedule_type') == 'selected'
            and e.get('start') != e.get('end')
            and set(e.get('event_dates', [])) == {e.get('start'), e.get('end')}
            and (datetime.fromisoformat(e['end']) - datetime.fromisoformat(e['start'])).days > 1
        ):
            e['schedule_type'] = 'unknown'
        clean.append(e)
    # Only merge children without separate booking requirements into an active parent.
    weekend = classify(clean, today)['weekend']
    parents = {(e['source_url'], e['title']) for e in weekend if not e.get('parent_title')}
    return [e for e in clean if not (e in weekend and e.get('reservation_type') == 'none'
            and not e.get('booking_start') and not e.get('booking_end')
            and (e['source_url'], e.get('parent_title')) in parents)]


def main():
    p = argparse.ArgumentParser()
    mode = p.add_mutually_exclusive_group()
    mode.add_argument('--validate', action='store_true')
    mode.add_argument('--send', action='store_true')
    p.add_argument('--reviewed', help='Exact preview SHA256 after reviewing messages')
    p.add_argument('--multi', action='store_true')
    args = p.parse_args()
    load_dotenv(ROOT / '.env')
    now = datetime.now(ZoneInfo('Asia/Tokyo'))
    today = now.date()
    folder = ROOT / 'data/pilot'
    source = folder / 'crawl-events.json'
    url_check = detail_url
    if args.multi:
        from src.multi_crawl import allowed, sources
        source = folder / 'multi-events.json'
        registry = [s for s in sources() if s['approved']]

        def url_check(url):
            return any(allowed(url, s) for s in registry)

    events = prepare(json.loads(source.read_text()), today, now, url_check)
    result = messages(events, today)
    if len(result) < 2:
        p.error('No event cards available')
    result[0]['text'] = '【個人用試験配信】公式情報を確認してお出かけください。\n' + result[0]['text']
    digest = hashlib.sha256(json.dumps(result, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    if args.send or args.validate:
        token = os.getenv('LINE_CHANNEL_ACCESS_TOKEN')
        recipient = os.getenv('LINE_USER_ID', '')
        if not recipient.startswith('U'):
            p.error('Missing LINE_USER_ID')
        if args.send and (args.reviewed != digest or datetime.now().timestamp() - source.stat().st_mtime > timedelta(days=1).total_seconds()):
            p.error('Review current preview and refresh snapshot within 24 hours before sending')
        data = {'to': recipient, 'messages': result}
        print('LINE validation HTTP', send(data, token))
        if args.send:
            print('LINE push HTTP', send(data, token, validate_only=False))
    else:
        (folder / 'line-review.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print('Review SHA256:', digest)


if __name__ == '__main__':
    main()
