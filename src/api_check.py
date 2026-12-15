"""Opt-in, small paid extraction test using fictional data."""
import argparse
import os

from dotenv import load_dotenv

from src.pipeline import ROOT, extract, normalize

BODY = '【架空】親子工作教室。開催日2027年1月9日。対象3歳以上。無料。予約不要。'


def main():
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser()
    parser.add_argument('--allow-paid', action='store_true')
    args = parser.parse_args()
    key, model = os.getenv('OPENAI_API_KEY'), os.getenv('OPENAI_MODEL')
    if not args.allow_paid or not key or not model:
        parser.error('Set OPENAI_API_KEY and OPENAI_MODEL; use --allow-paid')
    events = [normalize(e, 'https://example.com/') for e in extract(BODY, key, model)]
    if not events or any(not e['evidence'] or e['evidence'] not in BODY for e in events):
        raise ValueError('Extraction evidence missing')
    print('OpenAI extraction OK:', len(events), 'event(s)')


if __name__ == '__main__':
    main()
