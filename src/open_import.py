"""Conservative import of licensed structured event records, without AI."""
import argparse
import hashlib
import json
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from src.navi import connect
from src.open_data import API, CATALOG, get, read_csv, resources
from src.pilot_delivery import prepare
from src.pipeline import ROOT, messages, normalize, replace_events
from src.schedule import enrich

CITIES = ('吹田市', '摂津市', '茨木市', '高槻市', '豊中市', '箕面市', '池田市', '島本町', '豊能町', '能勢町')


def valid_date(value):
    if not value or value == '9999-12-31':
        return None
    return date.fromisoformat(value).isoformat()


def resolve_city(row):
    explicit = (row.get('所在地_市区町村') or '').strip()
    if explicit:
        return explicit if explicit in CITIES else None
    address = ' '.join((row.get(k) or '') for k in ('所在地', '住所', '開催場所住所', '所在地_連結表記', '所在地_番地以下'))
    # Only use an explicit address or uniquely named, established venue.
    city = next((c for c in CITIES if c in address), None)
    if city:
        return city
    if address and re.search(r'[市区町村]', address):
        return None
    venue = (row.get('場所名称') or '').strip()
    for name, city in (('万博記念公園', '吹田市'), ('安満遺跡公園', '高槻市'), ('ニフレル', '吹田市'),
                       ('ららぽーとEXPOCITY', '吹田市'), ('箕面公園', '箕面市'), ('カップヌードルミュージアム 大阪池田', '池田市')):
        if venue == name or venue.startswith(name+' '):
            return city
    return None


def convert(row, today):
    city = resolve_city(row)
    if city not in CITIES:
        return None, 'location_unknown_or_outside'
    start = valid_date(row.get('開始日'))
    end = valid_date(row.get('終了日'))
    if not start or not end or end < today.isoformat():
        return None, 'missing_or_past_dates'
    if not row.get('イベント名') or not row.get('場所名称'):
        return None, 'missing_title_or_venue'
    if row.get('状態') in ('中止', '延期', '取消'):
        return None, 'cancelled_or_postponed'
    age = (row.get('対象者') or '') + ' ' + (row.get('対象者備考') or '')
    if not any(word in age for word in ('親子', '子ども', '子供', 'こども', '幼児', '小学生', '全年齢', 'どなたでも')):
        return None, 'audience_unconfirmed'
    method = (row.get('参加申込方法') or '').strip()
    no_booking = method in ('なし', '不要', '申込不要', '予約不要', 'なし（自由観覧）')
    raw = {'title': row['イベント名'], 'city': city, 'venue': row['場所名称'], 'start': start, 'end': end,
           'age': age.strip(), 'price': row.get('料金(詳細)') or row.get('料金(基本)'),
           'booking_start': valid_date(row.get('申込開始日')), 'booking_end': valid_date(row.get('参加申込終了日')),
           'status': 'not_required' if no_booking else 'unknown', 'reservation_type': 'none' if no_booking else 'unknown',
           'booking_note': method, 'schedule_note': row.get('開始日時特記事項'),
           'schedule_type': 'daily' if row.get('開催パターン') in ('毎日', '連日') and not row.get('開始日時特記事項') else 'unknown',
           'booking_start_time': row.get('申込開始時刻'), 'booking_end_time': row.get('参加申込終了時間'),
           'event_times': '～'.join(filter(None, (row.get('開始時間'), row.get('終了時間'))))}
    event = normalize(raw, CATALOG)
    enrich(event, raw)
    event.update(source_license='CC BY 4.0', attribution='大阪府 イベント一覧（加工）', official_url=row.get('コンテンツURL'), source_kind='open_data')
    return event, 'accepted'


def collect_open(db, today):
    urls = resources(json.loads(get(API, params={'id': '270008_event'})))
    if not urls:
        raise ValueError('No CSV resources')
    events, counts = [], {}
    for url in urls:
        for row in read_csv(get(url))[1]:
            try:
                event, reason = convert(row, today)
            except ValueError:
                event, reason = None, 'invalid_fields'
            counts[reason] = counts.get(reason, 0) + 1
            if event:
                events.append(event)
    digest = hashlib.sha256(json.dumps(events, sort_keys=True).encode()).hexdigest()
    replace_events(db, CATALOG, digest, events)
    return events, counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--preview', action='store_true', required=True)
    parser.parse_args()
    today = datetime.now(ZoneInfo('Asia/Tokyo')).date()
    folder = ROOT / 'data/pilot'
    folder.mkdir(parents=True, exist_ok=True)
    with connect(folder / 'crawl.sqlite3') as db:
        events, counts = collect_open(db, today)
    clean = prepare(events, today, url_check=lambda url: url == CATALOG)
    result = messages(clean, today)
    result[0]['text'] += '\n出典：大阪府 イベント一覧（CC BY 4.0、加工）\n' + CATALOG
    report = {'counts': counts, 'events': clean, 'messages': result}
    target = folder / 'open-data-preview.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(counts, ensure_ascii=False), target)


if __name__ == '__main__':
    main()
