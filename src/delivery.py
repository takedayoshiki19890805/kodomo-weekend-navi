"""Explicit opt-in LINE delivery; preview is the default."""
import argparse
import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from src.navi import connect
from src.pipeline import ROOT, messages


def payload(events, today, recipient):
    if not recipient or not recipient.startswith('U'):
        raise ValueError('LINE user ID required')
    if not events:
        raise ValueError('No events; refusing empty delivery')
    result = messages(events, today)
    if len(result) > 5:
        raise ValueError('LINE message limit exceeded')
    return {'to': recipient, 'messages': result}


def send(data, token, *, validate_only=True):
    if not token:
        raise ValueError('LINE channel access token required')
    endpoint = 'validate/push' if validate_only else 'push'
    body = {'messages': data['messages']} if validate_only else data
    response = requests.post(
        'https://api.line.me/v2/bot/message/' + endpoint,
        headers={'Authorization': 'Bearer ' + token}, json=body, timeout=30,
    )
    response.raise_for_status()
    return response.status_code


def main():
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser()
    parser.add_argument('--demo', action='store_true')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--validate', action='store_true')
    mode.add_argument('--send', action='store_true')
    args = parser.parse_args()
    today = datetime.now(ZoneInfo('Asia/Tokyo')).date()
    if args.demo:
        from datetime import timedelta

        events = [{'title': '【テスト】親子工作教室（架空）', 'start': (today + timedelta(days=(5-today.weekday()) % 7)).isoformat(), 'status': 'not_required', 'source_url': 'https://example.com/'}]
        if today.weekday() == 6:
            events[0]['start'] = today.isoformat()
    else:
        with connect(ROOT / 'data/events.sqlite3') as db:
            events = [json.loads(row[0]) for row in db.execute('SELECT payload FROM events')]
    data = payload(events, today, os.getenv('LINE_USER_ID') or ('Upreview' if not args.send else ''))
    if args.send or args.validate:
        if args.send and not args.demo:
            parser.error('Live event delivery disabled until source review is complete')
        print('LINE HTTP', send(data, os.getenv('LINE_CHANNEL_ACCESS_TOKEN'), validate_only=not args.send))
    else:
        print(json.dumps(data['messages'], ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
