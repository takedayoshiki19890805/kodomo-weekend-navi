"""Conservative postprocessing and gap-driven discovery."""
import re
import unicodedata
from datetime import date, timedelta

from src.efficiency import correct_dates
from src.navi import classify
from src.v1 import CITIES


def norm(s):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', s or '')).lower()


def clean_events(events):
    result = []
    for raw in events:
        strict = raw.get('quality_state') == 'verified'
        e = dict(raw) if strict else correct_dates(raw)
        title = e.get('display_title') or e['title']
        if re.search('スタンプカード|クーポン|ポイント還元', title):
            continue
        if not strict and (e.get('reservation_type') == 'none' or e.get('booking_method') == 'none'):
            for field in ('booking_start', 'booking_end', 'booking_start_time', 'booking_end_time'):
                e[field] = None
            e['status'] = e['booking_status'] = 'not_required'
        evidence = e.get('field_evidence') or {}
        note = unicodedata.normalize('NFKC', '\n'.join(filter(None, (evidence.get('booking_end'), evidence.get('booking_start'), evidence.get('booking'), e.get('booking_note')))))
        m = re.search(r'(20\d{2}年|令和\d+年)?(\d{1,2})月(\d{1,2})日[^\n]*?(?:から|[〜～~])[ \t]*(\d{1,2})月(\d{1,2})日', note)
        if not strict and m and e.get('booking_start') and 'キャンセル待ち' not in note and not (e.get('reservation_type') == 'none' or e.get('booking_method') == 'none'):
            bs = date.fromisoformat(e['booking_start'])
            if (bs.month, bs.day) == (int(m[2]), int(m[3])):
                try:
                    end = date(bs.year + (int(m[4]) < bs.month), int(m[4]), int(m[5]))
                    if end >= bs and (not e.get('end') or str(end) <= e['end']):
                        e['booking_end'] = str(end)
                except ValueError:
                    pass
        if not strict and not e.get('event_times'):
            ev = e.get('field_evidence') or {}
            e['event_times'] = ev.get('time') or ev.get('event_time')
        duplicate = next((x for x in result if e.get('city') == x.get('city') and e.get('start') and e['start'] == x.get('start') and e.get('end') == x.get('end') and norm(e['title']) == norm(x['title']) and all(not e.get(k) or not x.get(k) or e[k] == x[k] for k in ('event_dates', 'time_slots', 'event_times', 'booking_start', 'booking_end', 'age')) and norm(e.get('venue')) and norm(x.get('venue')) and (norm(e['venue']) in norm(x['venue']) or norm(x['venue']) in norm(e['venue']))), None)
        if duplicate is None:
            result.append(e)
        else:
            duplicate['source_urls'] = sorted(set(duplicate.get('source_urls', [duplicate['source_url']]) + e.get('source_urls', [e['source_url']])))
    return result


def gap_query(today, events, seen):
    """Discovery uses natural Japanese month/year terms, not brittle exact-date matches."""
    groups = classify(events, today)
    sat = today + timedelta(days=5-today.weekday())
    mon = sat + timedelta(days=2)
    next_month = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
    third_month = (next_month.replace(day=28) + timedelta(days=4)).replace(day=1)
    months = f'{today.year}年{today.month}月 {next_month.year}年{next_month.month}月 {third_month.month}月'
    weekend = f'{sat.year}年{sat.month}月{sat.day}日 {sat+timedelta(days=1):%m月%d日}'
    counts = {c: sum(e.get('city') == c for e in groups['weekend']) for c in CITIES}
    missing = sorted(CITIES, key=lambda c: counts[c])
    booking_regions = sorted(CITIES, key=lambda c: sum(e.get('city') == c for e in groups['booking_start'] + groups['booking_end'] + groups['open']))
    ordered = [
        f'北摂 大阪 {months} 親子体験 子ども教室 参加募集 予約受付開始 広報 公式（受付開始日は {mon}〜{mon+timedelta(days=6)} を優先、検索語には月単位）',
        f'北摂 大阪 {weekend} 親子イベント 商業施設 ショッピングモール 住宅展示場 マルシェ 工作 キャラクターショー 公式',
        f'北摂 大阪 {months} 科学 鉄道 自然体験 食育 スポーツ 親子 参加申込 締切 募集中 主催者',
        f'{missing[0]} {weekend} こども 家族 おでかけ 体験 祭り 公式',
        f'{booking_regions[0]} {months} 親子 申込開始 市報 広報誌 子育て 施設の催し 児童館 月間予定 公式（{mon} の週の受付を優先）',
        f'北摂 大阪 {months} 予約制 ワークショップ 幼児 小学生 親子 民間施設 体験教室 主催者公式',
        f'{missing[1]} {weekend} 親子 子供 工作 おはなし イベント 公式',
        f'{booking_regions[1]} {months} 親子 図書館 子育て支援 センター 申込開始 締切 月間予定（{mon} の週を優先）',
    ]
    ordered.extend(f'{c} {months} 親子 子供 イベント 参加募集 体験 月間スケジュール 主催者' for c in booking_regions)
    return next((q for q in ordered if q not in seen), None)
