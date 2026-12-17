"""Manual pilot: extract from operator-reviewed official page text."""
import argparse
import hashlib
import json
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from dotenv import load_dotenv

from src.pipeline import ROOT, messages, normalize
from src.schedule import enrich
from src.structure import EVENT_SCHEMA, PROMPT, SCHEMA, VERSION, shape, validate_facts


class Extraction(list):
    """List-compatible response with explicit batch completion metadata."""
    def __init__(self, events, completed_sources):
        super().__init__(events)
        self.completed_sources = frozenset(x for x in completed_sources if type(x) is int)


def extract_page(body, key, model='gpt-5.4-mini', *, feedback=None):
    if not 1 <= len(body) <= 12000:
        raise ValueError('Text must contain 1..12000 characters')
    response = requests.post(
        'https://api.openai.com/v1/responses',
        headers={'Authorization': 'Bearer ' + key},
        json={'model': model, 'store': False, 'max_output_tokens': 9000,
              'instructions': PROMPT + ('\nPrevious validation failed; re-read the source and resolve these issues without inventing data: ' + feedback[:600] if feedback else ''),
              'input': f'Current date in Japan: {datetime.now(ZoneInfo("Asia/Tokyo")).date()}. This is not date evidence. Return a JSON object.\n\n' + body,
              'text': {'format': {'type': 'json_schema', 'name': 'event_extraction_v3', 'strict': True, 'schema': SCHEMA}}}, timeout=60,
    )
    response.raise_for_status()
    result = response.json()
    if result.get('status') != 'completed':
        raise ValueError('Incomplete response')
    content = ''.join(c['text'] for item in result['output'] if item['type'] == 'message'
                      for c in item['content'] if c['type'] == 'output_text')
    decoded = json.loads(content)
    shape(decoded, SCHEMA)
    # A source must be explicitly completed, including an empty standalone page.
    expected = set(range(len(re.findall(r'^SOURCE \d+$', body, re.MULTILINE)) or 1))
    completed = set(decoded['completed_sources'])
    if completed != expected or any(e['source_index'] not in expected for e in decoded['events']):
        raise ValueError('Incomplete or invalid source coverage')
    for e in decoded['events']:
        e['_contract'] = VERSION
    return Extraction(decoded['events'], completed), result.get('usage', {})


def canonical_evidence(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', text or ''))


def verified_events(raw, body, url, *, partial=False, errors=None):
    if not isinstance(raw, list) or len(raw) > 30:
        raise ValueError('Invalid event list')
    events = {}
    text = canonical_evidence(body)
    def exact(value):
        return isinstance(value, str) and bool(canonical_evidence(value)) and canonical_evidence(value) in text
    for item in raw:
        try:
            raw_item = dict(item)
            strict = raw_item.pop('_contract', None) == VERSION
            if strict:
                shape(raw_item, EVENT_SCHEMA)
                validate_facts(raw_item, exact)
            fields = raw_item.get('field_evidence') or {}
            if not isinstance(fields, dict):
                raise TypeError('Invalid field evidence')
            fields = {k: v for k, v in fields.items() if v is not None}
            valid = {k: v for k, v in fields.items() if exact(v)}
            # Reject unsupported primary evidence; separately quoted title and
            # event date can recover a record when the combined quote failed.
            if not exact(raw_item.get('evidence')):
                if exact(valid.get('title')) and any(valid.get(k) for k in ('start', 'date', 'dates', 'schedule')):
                    raw_item['evidence'] = valid['title']
                else:
                    raise ValueError('Missing exact evidence')
            for key in fields.keys() - valid.keys():
                if key in ('title', 'start', 'end', 'date', 'dates'):
                    raise ValueError('Missing event identity/date evidence')
                if key in ('schedule', 'schedule_type', 'event_dates', 'weekdays'):
                    raw_item['schedule_type'] = 'unknown'
                    raw_item['event_dates'] = []
                elif key in ('time', 'event_time', 'event_times'):
                    raw_item['event_times'] = None
                    raw_item['time_slots'] = []
                elif key == 'status':
                    raw_item['status'] = 'unknown'
                elif key == 'reservation_type':
                    raw_item['reservation_type'] = 'unknown'
                elif key in ('booking', 'booking_note'):
                    for field in ('booking_start', 'booking_end', 'booking_start_time', 'booking_end_time'):
                        if field not in valid:
                            raw_item[field] = None
                    raw_item['booking_note'] = None
                elif key not in ('title', 'start', 'end'):
                    # Unsupported optional facts must not cause a valid event
                    # to disappear, nor survive as authoritative facts.
                    raw_item[key] = [] if key in ('time_slots', 'excluded_dates') else None
            raw_item['field_evidence'] = valid
            # Booking dates require a source quotation that identifies an
            # application period. Do not treat the event date as a deadline.
            if valid:
                for field in ('booking_start', 'booking_end'):
                    if raw_item.get(field) and not (valid.get(field) or valid.get('booking') or valid.get('booking_note')):
                        raw_item[field] = None
                        raw_item[field+'_time'] = None
            event = normalize(raw_item, url)
            enrich(event, raw_item)
            if strict:
                event.update(schema_version=3, extraction_version=VERSION, quality_state='verified',
                             **{k: raw_item[k] for k in ('audience_type', 'event_status', 'booking_start_kind', 'booking_end_kind',
                                                        'age_min_years', 'age_max_years', 'grade_min', 'grade_max',
                                                        'guardian_required', 'price_yen', 'price_unit')})
            if strict:
                identity = [event[k] for k in ('title', 'city', 'venue', 'start', 'end', 'event_dates', 'booking_start', 'booking_end', 'booking_start_time', 'booking_end_time', 'age', 'price', 'time_slots', 'event_times', 'parent_title')]
                event['id'] = hashlib.sha256(json.dumps([url, identity], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
            elif event.get('time_slots') or event.get('event_times'):
                event['id'] = hashlib.sha256(json.dumps([event['id'], event['time_slots'], event['event_times']], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            events[event['id']] = event
        except (ValueError, TypeError, KeyError) as exc:
            if not partial:
                raise
            if errors is not None:
                errors.append(str(exc))
    if raw and not events:
        raise ValueError("All events failed evidence validation" + (": " + "; ".join(errors[:3]) if errors else ""))
    return list(events.values())


def main():
    load_dotenv(ROOT / '.env')
    parser = argparse.ArgumentParser()
    parser.add_argument('text', type=Path)
    parser.add_argument('--url', required=True)
    parser.add_argument('--allow-paid', action='store_true')
    args = parser.parse_args()
    body = args.text.read_text(encoding='utf-8')
    normalize({'title': 'source'}, args.url)
    key = os.getenv('OPENAI_API_KEY')
    if not args.allow_paid or not key:
        parser.error('Requires API key and --allow-paid')
    folder = ROOT / 'data' / 'pilot'
    folder.mkdir(parents=True, exist_ok=True)
    model = os.getenv('OPENAI_MODEL') or 'gpt-5.4-mini'
    digest = hashlib.sha256(json.dumps([args.url, body, model, VERSION]).encode()).hexdigest()
    target = folder / (digest + '.json')
    if target.exists():
        result = json.loads(target.read_text())
        print('Cached extraction; no API request')
    else:
        raw, usage = extract_page(body, key, model)
        result = {'events': verified_events(raw, body, args.url), 'usage': usage}
        target.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    today = datetime.now(ZoneInfo('Asia/Tokyo')).date()
    preview = folder / 'preview.json'
    preview.write_text(json.dumps(messages(result['events'], today), ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    print('Preview:', preview)


if __name__ == '__main__':
    main()
