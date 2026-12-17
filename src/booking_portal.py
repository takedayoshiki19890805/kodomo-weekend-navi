"""Public booking metadata linked from a specific official event page.

Pilot: Toyonaka's electronic application system only. GET public metadata;
never log in, submit a form, follow a login provider, or enumerate form IDs.
"""
import re
import unicodedata
from datetime import datetime
from urllib.parse import parse_qs, urlsplit

import requests
from bs4 import BeautifulSoup

from src.booking import booking_status

HOST = 'apply.e-tumo.jp'
PARENT = 'www.city.toyonaka.osaka.jp'
TENANT = '/toyonaka-city-u'
FORM_PATHS = {TENANT+'/offer/offerList_detail', TENANT+'/offer/offerDetail_initDisplay'}
LOGIN_PATH = TENANT+'/profile/userLogin_initDisplay'
DATE_TIME = r'(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日\s*(\d{1,2})時\s*(\d{1,2})分'
RANGE = re.compile(DATE_TIME+r'\s*[~〜～]\s*'+DATE_TIME)


def form_id(url):
    try:
        p = urlsplit(url)
    except ValueError:
        return None
    if p.scheme != 'https' or p.netloc != HOST or p.path not in FORM_PATHS or p.fragment:
        return None
    q = parse_qs(p.query, keep_blank_values=True)
    ids = q.get('tempSeq', [])
    if (set(q) <= {'tempSeq','accessFrom'} and q.get('accessFrom',[''])==['']
            and len(ids)==1 and re.fullmatch(r'[0-9]{1,12}',ids[0])):
        return ids[0]
    return None


def permitted_redirect(url, expected_id):
    """Public form description or tenant's public metadata/login landing page."""
    if form_id(url) == expected_id:
        return True
    p = urlsplit(url)
    if p.scheme != 'https' or p.netloc != HOST or p.path != LOGIN_PATH or p.fragment:
        return False
    q = parse_qs(p.query, keep_blank_values=True)
    return (set(q)=={'nextURL'} and len(q['nextURL'])==1 and 0<len(q['nextURL'][0])<=2048)


def linked_form(html, parent_url):
    if urlsplit(parent_url).netloc != PARENT or html.startswith(b'%PDF-'):
        return None
    soup = BeautifulSoup(html,'lxml')
    main = soup.find('main') or soup.find('article') or soup
    links = {a['href'] for a in main.select('a[href]') if form_id(a['href'])}
    # One linked form only. Do not associate an arbitrary form from a multi-event listing.
    by_id = {form_id(u):u for u in sorted(links)}
    return next(iter(by_id.values())) if len(by_id)==1 else None


def title_key(text):
    text = unicodedata.normalize('NFKC',text)
    text = re.sub(r'【要申込】|\[要申込\]|〖要申込〗|\(\d{1,2}月\d{1,2}日(?:[^()]*)\)|[「」『』]|\s+', '',text)
    return text


def matches_title(title, html):
    # Only event headings, not menu/footer or a search result page.
    soup=BeautifulSoup(html,'lxml')
    main=soup.find('main') or soup.find('article') or soup
    a=title_key(title)
    dates=set(re.findall(r'\d{1,2}月\d{1,2}日',unicodedata.normalize('NFKC',title)))
    for h in main.select('h1,h2,h3'):
        heading=h.get_text(' ',strip=True)
        b=title_key(heading)
        heading_dates=set(re.findall(r'\d{1,2}月\d{1,2}日',unicodedata.normalize('NFKC',heading)))
        if len(a)>=6 and a==b and (not dates or not heading_dates or dates==heading_dates):
            return True
    return False


def metadata(form_html, event_html):
    """Read only labelled public procedure name and a fully specified range."""
    soup=BeautifulSoup(form_html,'lxml')
    lines=[unicodedata.normalize('NFKC',v.strip()) for v in soup.stripped_strings if v.strip()]
    title_indexes=[i for i,line in enumerate(lines) if line=='手続き名' and i+1<len(lines)]
    periods=[i for i,line in enumerate(lines) if line in ('受付時期','受付期間') and i+1<len(lines)]
    if len(title_indexes)!=1 or len(periods)!=1:
        return None
    title=lines[title_indexes[0]+1]
    if not matches_title(title,event_html):
        return None
    match=RANGE.match(' '.join(lines[periods[0]+1:periods[0]+5]))
    if not match:
        return None
    try:
        start=datetime(*map(int,match.groups()[:5]))
        end=datetime(*map(int,match.groups()[5:]))
    except ValueError:
        return None
    if end<start:
        return None
    return {'title':title,'booking_start':start.isoformat(timespec='minutes'),
            'booking_end':end.isoformat(timespec='minutes')}


def supplement(url, html, fetch):
    """Fetch public metadata for one explicitly linked form; no credentials."""
    form=linked_form(html,url)
    if not form:
        return None
    expected=form_id(form)
    raw,_=fetch(form,scope=lambda target: permitted_redirect(target,expected))
    if raw is None:
        return None
    found=metadata(raw,html)
    if not found:
        return None
    return {**found,'url':form}


def block(data):
    return ('\n【公式主催者ページから直接リンクされた電子申込システムの公開情報（同一名称確認済み）】\n'
            f"対象イベント: {data['title']}\n"
            f"申込受付開始日時: {data['booking_start']} (JST)\n"
            f"申込受付終了日時: {data['booking_end']} (JST)\n"
            f"申込情報URL: {data['url']}\n"
            '※定員・残席情報はこの日時情報だけでは確認できない。')


def enrich_existing(db, registry, pilot, now, fetch, *, limit=6):
    """Once per 28 days, inspect already structured Toyonaka detail pages.

    Fill missing booking dates from a uniquely linked same-title public form
    without an AI request. This creates only candidates for later live checking.
    """
    import json
    from datetime import timedelta

    from src.simple_pilot import approved, calendar_source, suitable

    db.execute('CREATE TABLE IF NOT EXISTS portal_enrichment(url TEXT PRIMARY KEY, checked_at TEXT NOT NULL)')
    cutoff = (now-timedelta(days=28)).isoformat()
    checked = {url for url, in db.execute('SELECT url FROM portal_enrichment WHERE checked_at>=?', (cutoff,))}
    today, horizon = str(now.date()), str(now.date()+timedelta(days=90))
    by_url = {}
    for payload, in db.execute('SELECT payload FROM simple_events'):
        e = json.loads(payload)
        url = e['source_url']
        if (urlsplit(url).netloc == PARENT and url not in checked and not calendar_source(url)
                and approved(url, registry, pilot) and suitable(e) and e.get('quality_state') != 'rejected'
                and e.get('reservation_type') in ('advance','ticket')
                and e.get('status') not in ('cancelled','full','ended')
                and not (e.get('booking_start') and e.get('booking_end'))
                and today <= (e.get('start') or '') <= horizon):
            by_url.setdefault(url, []).append(e)
    results = []
    for url, events in sorted(by_url.items(), key=lambda item: min(e['start'] for e in item[1]))[:limit]:
        row = {'event_url':url, 'phase':'enrichment','status':'unmatched','updated':0}
        results.append(row)
        try:
            content,_ = fetch(url)
            data = supplement(url, content, fetch) if content else None
        except (ValueError, OSError, requests.RequestException) as exc:
            row.update(status='unavailable',error=str(exc)[:150])
            # Transient errors can be tried again on a later run, not this run.
            continue
        if data:
            row.update(status='matched',**data)
            start, end = data['booking_start'], data['booking_end']
            matches = [e for e in events if title_key(e['title']) == title_key(data['title'])]
            # A common page may describe multiple occurrences: do not guess.
            if len(matches) == 1:
                e = matches[0]
                fields = {'booking_start':start[:10],'booking_end':end[:10],
                          'booking_start_time':start[11:],'booking_end_time':end[11:]}
                date_labels = re.findall(r'(\d{1,2})月(\d{1,2})日', unicodedata.normalize('NFKC',data['title']))
                event_day = datetime.fromisoformat(e['start']).date()
                if (end[:10] <= (e.get('end') or e['start'])
                        and (not date_labels or [(event_day.month,event_day.day)] == [tuple(map(int,d)) for d in date_labels])
                        and all(not e.get(k) or e[k]==v for k,v in fields.items())):
                    # This is not a live verification of the event or remaining seats.
                    e.update(fields, booking_source_url=data['url'], quality_state='candidate', status='unknown')
                    e['status']=booking_status(e,now)
                    e['booking_status']=e['status']
                    with db:
                        db.execute('UPDATE simple_events SET payload=? WHERE id=?',(json.dumps(e,ensure_ascii=False),e['id']))
                    row['updated']=1
        with db:
            db.execute('INSERT OR REPLACE INTO portal_enrichment VALUES (?,?)',(url,now.isoformat()))
    return results
