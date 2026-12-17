"""Conservative corrections and offline regression replay."""
import re
from datetime import date, timedelta


def correct(event):
    e = dict(event)
    evidence = e.get('field_evidence') or {}
    text = '\n'.join([e.get('schedule_note') or '', *evidence.values()])
    excluded = set(e.get('excluded_dates') or [])
    # Explicit closure ranges, including year rollover. Do not infer unspecified closures.
    pattern = r'(\d{1,2})月(\d{1,2})日(?:（[^）]*）)?\s*[〜～]\s*(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:（[^）]*）)?の期間は[^。\n]*(?:休演|休館|休止|休園)'
    for m in re.finditer(pattern, text):
        try:
            month, day, year, em, ed = m.groups()
            end_year = int(year or e['start'][:4])
            start_year = end_year - (int(month) > int(em))
            a, b = date(start_year, int(month), int(day)), date(end_year, int(em), int(ed))
            if 0 <= (b-a).days <= 366:
                excluded.update(str(a+timedelta(days=i)) for i in range((b-a).days+1))
        except (ValueError, TypeError, KeyError):
            continue
    e['excluded_dates'] = sorted(excluded)
    if e.get('parent_title') and e.get('display_title') == e['parent_title']:
        e['display_title'] = e['title']
    return e


def relevant(e):
    title = e['title']
    age = e.get('age') or ''
    if re.search(r'ポイント.*クーポン|クーポン.*ポイント|ポイント還元|決済キャンペーン|スタンプカード|福袋プレゼント|お買物券|ポイントカード', title):
        return False
    return not (re.search(r'栄養相談会|保健師さん来訪|シニア|元気の会|古文書|就労相談', title) and not re.search(r'親子|子ども|こども|幼児|小学生', title + age))
