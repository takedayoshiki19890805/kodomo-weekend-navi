"""Conservative final-check guards; no source copying and no extra AI calls."""
import json
import re
import unicodedata
from collections import defaultdict
from difflib import SequenceMatcher
from urllib.parse import urlsplit

from src.booking import booking_status

DATES = ('booking_start', 'booking_end')
TIMES = ('booking_start_time', 'booking_end_time')


def key(value):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', value or '').casefold())


def same_title(before, after):
    a, b = key(before), key(after)
    if not a or not b:
        return False
    return (a == b or (min(len(a), len(b)) >= 5 and (a in b or b in a))
            or SequenceMatcher(None, a, b, autojunk=False).ratio() >= .65)


def suitability_issue(event):
    title = event.get('title') or ''
    note = event.get('booking_note') or ''
    schedule = event.get('schedule_note') or ''
    age = event.get('age') or ''
    # Childcare availability is not evidence that the activity is for children.
    if re.search(r'一時保育|託児', note) and not re.search(r'親子|こども|子ども|子供|キッズ|乳幼児|未就園児', title):
        return 'childcare_not_participant'
    if (re.search(r'講演会|成人講座|一般講座', title) and not age
            and not re.search(r'親子|こども|子ども|子供|キッズ', title)):
        return 'lecture_audience_unconfirmed'
    # A directory of events at various venues is not a single daily event.
    if (event.get('schedule_type') == 'daily' and re.search(r'各園|市内各|町内各', title+' '+(event.get('venue') or ''))
            and re.search(r'(?:園|施設)ごとに.*(?:開催日|日程|条件|時間)', schedule+' '+note)):
        return 'aggregate_schedule'
    return None


def identity_issue(old, new, reason):
    # A verifier must not discover another event in lieu of checking a candidate.
    if not same_title(old.get('title'), new.get('title')):
        return 'title_identity_changed'
    if re.search(r'候補は別イベント|候補とは別のイベント|候補と異なるイベント', reason or ''):
        return 'different_event_in_reason'
    if re.search(r'(?:子ども|こども|子供|親子)向けではない|(?:成人|大人|保護者)向けのみ', reason or ''):
        return 'audience_conflict'
    return suitability_issue(new)


def reconcile_fields(event, reason, now, *, reported_status=None):
    """A structured value contradicted by its own check is not a confirmed fact.

    Clear only unambiguously contradicted fields; never manufacture a new date.
    The actual source must be checked again in a later run.
    """
    e = dict(event)
    flags = []
    for field, time_field in zip(DATES, TIMES, strict=True):
        # E.g. 'booking_endは締切未確定なのでnull相当だが...'
        if e.get(field) and re.search(rf'{field}[^。\n]{{0,45}}(?:null|未確定|不明|明記なし)', reason or '', re.IGNORECASE):
            e[field] = e[time_field] = None
            flags.append(field)
    if e.get('status') == 'open' and re.search(r'(?:受付中|空きあり|空き状況)[^。\n]{0,32}(?:明記がない|明記はなく|記載がない|確認できない)', reason or ''):
        e['status'] = 'unknown'
        flags.append('status')
    if flags and reported_status not in (None,'open') and e['status']=='open':
        e['status'] = reported_status
    e['status'] = booking_status(e, now)
    e['booking_status'] = e['status']
    return e, flags


def fixed_city(event, registry):
    """Use explicitly configured location of the exact facility, not host alone."""
    e = dict(event)
    p = urlsplit(e['source_url'])
    rules = [r for r in registry if r.get('city') and urlsplit(r['url']).netloc == p.netloc
             and ((r.get('scope') and p.path.startswith(r['scope']))
                  or (r.get('detail_pattern') and re.fullmatch(r['detail_pattern'], p.path)))]
    cities = {r['city'] for r in rules}
    # Correct the facility name mistaken for a municipality. Do not override a
    # valid named different city (some organisers host activities elsewhere).
    if len(cities) == 1 and any(key(e.get('city')) == key(r.get('name')) for r in rules):
        e['city'] = next(iter(cities))
    return e


def occurrence_key(e):
    # Same source, venue, known dates and schedule; never merge distinct slots.
    return json.dumps([e['source_url'], key(e['title']), key(e.get('city')), key(e.get('venue')),
                       *[e.get(k) for k in ('start','end','schedule_type','event_dates','weekdays','excluded_dates','time_slots')]],
                      ensure_ascii=False, sort_keys=True)


def reconcile_verified(events, now):
    """Coalesce identical occurrences. Conflicting verification facts stay unknown."""
    groups = defaultdict(list)
    by_id = defaultdict(list)
    for e in events:
        by_id[e['id']].append(e)
    conflicting_ids = {eid for eid, group in by_id.items() if len({occurrence_key(e) for e in group}) > 1}
    for e in events:
        if e['id'] not in conflicting_ids:
            groups[occurrence_key(e)].append(e)
    out = []
    conflicts = [{'title':by_id[eid][0]['title'],'ids':[eid],'fields':['schedule_identity'],'withheld':True}
                 for eid in sorted(conflicting_ids)]
    for group in groups.values():
        if len(group) == 1:
            out.extend(group)
            continue
        merged = dict(max(group, key=lambda e: (bool(e.get('age')), bool(e.get('price')))))
        merged['source_urls'] = list(dict.fromkeys(u for e in group for u in [e['source_url'],*e.get('source_urls',[])]))
        differing = []
        for field, time_field in zip(DATES, TIMES, strict=True):
            if len({e.get(field) for e in group}) > 1:
                merged[field] = merged[time_field] = None
                differing.append(field)
            elif len({e.get(time_field) for e in group}) > 1:
                merged[time_field] = None
                differing.append(time_field)
        for field in ('status','booking_method','reservation_type'):
            if len({e.get(field) for e in group}) > 1:
                merged[field] = 'unknown'
                differing.append(field)
        for field in ('age','price'):
            known = {e[field] for e in group if e.get(field)}
            if len(known) > 1:
                merged[field] = None
                differing.append(field)
        if differing:
            merged['status'] = 'unknown'
            if any(e.get('status') in ('full','cancelled','ended') for e in group):
                # Never deliver an occurrence with conflicting closure evidence.
                conflicts.append({'title':merged['title'],'ids':[e['id'] for e in group],'fields':differing,'withheld':True})
                continue
            merged['status'] = booking_status(merged, now)
            merged['booking_status'] = merged['status']
        conflicts.append({'title':merged['title'],'ids':[e['id'] for e in group],'fields':differing,'withheld':False})
        out.append(merged)
    return out, conflicts
