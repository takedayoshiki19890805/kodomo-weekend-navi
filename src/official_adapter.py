"""Read narrowly supported official event formats without paid AI.

Only labelled, unambiguous event fields enter the structured path. Unsupported
formats remain in the AI backlog. No form submission, guessed URLs or access
outside the existing site/robots policy.
"""
import hashlib
import json
import re
import unicodedata
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

from src import simple_pilot
from src.booking import booking_status
from src.navi import classify

ANNUAL_ROOT = 'https://www.city.toyonaka.osaka.jp/kosodate/area_parenting_supp/kodomoen_shienjigyo/'
ANNUAL = {
    ANNUAL_ROOT+'koguma_iruka.html': '親子の遊びのひろば年間予定',
    ANNUAL_ROOT+'oyababy-nenkan.html': 'ママとベビー年間予定',
}
CITIES = {
    'www.city.toyonaka.osaka.jp':'豊中市','www.city.suita.osaka.jp':'吹田市',
    'www.lib.suita.osaka.jp':'吹田市','www.city.takatsuki.osaka.jp':'高槻市',
    'www.city.ibaraki.osaka.jp':'茨木市','www.city.ikeda.osaka.jp':'池田市',
    'www.city.minoh.lg.jp':'箕面市','www.city.settsu.osaka.jp':'摂津市',
    'www.town.shimamoto.lg.jp':'島本町','www.town.toyono.osaka.jp':'豊能町',
    'www.town.nose.osaka.jp':'能勢町','www.lib.toyonaka.osaka.jp':'豊中市',
    'www.expo70-park.jp':'吹田市','mitsui-shopping-park.com':'吹田市',
    'settsu-library.jp':'摂津市','www.nifrel.jp':'吹田市','www.seibu-la.co.jp':'高槻市','qs-mall.jp':'箕面市',
}
DATE = re.compile(r'(?:(?:(?P<era>令和)(?P<e>\d{1,2})年(?:\((?P<ey>20\d{2})年?\))?|(?P<y>20\d{2})年)\s*)?(?:(?P<m>\d{1,2})月\s*)?(?P<d>\d{1,2})日(?:\s*\(?(?P<w>[月火水木金土日])(?:曜(?:日)?)?\)?)?')
SLASH_DATE = re.compile(r'(?P<y>20\d{2})[/.-](?P<m>\d{1,2})[/.-](?P<d>\d{1,2})(?:\s*\(?(?P<w>[月火水木金土日])(?:曜(?:日)?)?\)?)?')
CLOCK = re.compile(r'(?P<ap>午前|午後)?\s*(?P<h>\d{1,2})(?:(?:[:：](?P<m>\d{2}))|時(?:(?P<j>\d{1,2})分|(?P<half>半))?)')
WEEK = '月火水木金土日'
CHILD = re.compile(r'親子|乳幼児|未就学|就学前|未就園|こども|子ども|子供|小学生|小学校|小[・、]中学生|\d{1,2}歳|\d{1,2}か月')
ACTIVITY = re.compile(r'体験|観察|工作|たこ|凧|あそび|遊び|おはなし|紙芝居|劇|アトリエ|折り紙|飾りづくり|スライム|プレイパーク|コンサート|クリスマス|サンタ|科学|実験|観望|しめ縄|ドラム|あそぼう|読み聞かせ|講座|教室|フェス|まつり|祭|スポーツ|ヨガ')
BLOCK = re.compile(r'(?:開催|イベント)(?:を)?中止(?:しました|となりました|いたします)|中止のお知らせ|受付終了|受付は終了しました|申込終了|申込みは終了しました|募集終了|満員御礼|満席となりました|満員となりました|定員に達しました|定員に達したため|受付を終了しました|申込(?:み)?を締め切りました|申込(?:み)?受付を終了')
RANGE_SEP = re.compile(r'から|[〜～~]|より')
HEAD = {'日程':'date','日時':'date','開催日時':'date','開催日':'date','実施日時':'date','とき':'date','開催日程':'date','開催日・期間':'date',
        '時間':'time','開催時間':'time','場所':'venue','会場':'venue','開催場所':'venue','開催場所・会場':'venue','ところ':'venue',
        '対象':'age','対象・定員':'age','対象者':'age','定員':'capacity','料金':'price','費用':'price',
        '参加費':'price','申込':'booking','申し込み':'booking','申込み':'booking','申込方法':'booking',
        '申込み方法':'booking','申し込み方法':'booking','申込み・お問い合わせ':'booking','申込期間':'booking','申込受付期間':'booking',
        '予約':'booking','参加方法':'booking'}


def norm(value):
    return re.sub(r'\s+', ' ',unicodedata.normalize('NFKC',value or '')).strip()


def supported(url):
    p=urlsplit(url)
    if p.scheme!='https' or p.netloc not in CITIES or p.fragment:
        return False
    if p.netloc=='mitsui-shopping-park.com':
        return bool(re.fullmatch(r'/lalaport/expocity/event/\d+\.html',p.path)) and not p.query
    if p.netloc=='www.nifrel.jp':
        return bool(re.fullmatch(r'/eventnews/20\d{2}/\d{2}/[^/]+\.html',p.path)) and not p.query
    if p.netloc=='www.seibu-la.co.jp':
        return bool(re.fullmatch(r'/park/ama-sitepark/event/[^/]+/',p.path)) and not p.query
    if p.netloc=='qs-mall.jp':
        return bool(re.fullmatch(r'/minoh/event/detail/\d+',p.path))
    if url in ANNUAL or url=='https://settsu-library.jp/calendar.html':
        return True
    if p.netloc=='www.expo70-park.jp':
        return bool(re.fullmatch(r'/event/\d+/',p.path)) and not p.query
    return not p.query and p.path.endswith('.html') and 'calendar' not in p.path and not p.path.endswith('/index.html')


def fiscal_date(match, fiscal, inherit=None, *, anchor=None):
    m=int(match['m']) if match['m'] else (inherit.month if inherit else None)
    d=int(match['d'])
    if not m:
        return None
    year=None
    if match.groupdict().get('era'):
        year=2018+int(match['e'])
        if match['ey'] and int(match['ey'])!=year:
            return None
    elif match['y']:
        year=int(match['y'])
    elif fiscal:
        year=fiscal+int(m<=3)
    elif anchor:
        # A booking date must be no later than the event and reasonably close.
        # Require a unique plausible calendar year rather than guessing.
        options=[]
        for y in (anchor.year-1,anchor.year):
            try:
                day=date(y,m,d)
            except ValueError:
                continue
            if anchor-timedelta(days=180)<=day<=anchor:
                options.append(y)
        if len(options)!=1:
            return None
        year=options[0]
    if not year:
        return None
    try:
        day=date(year,m,d)
    except ValueError:
        return None
    if match['w'] and WEEK[day.weekday()]!=match['w']:
        return None
    return day


def dates(value, *, fiscal=None, anchor=None):
    value=norm(value)
    found=[]
    slash=list(SLASH_DATE.finditer(value))
    japanese=[m for m in DATE.finditer(value) if not any(m.start()<x.end() and x.start()<m.end() for x in slash)]
    for match in sorted(slash+japanese,key=lambda m:m.start()):
        # Do not interpret bare day numbers unless a preceding date establishes month.
        day=fiscal_date(match,fiscal,found[-1][0] if found else None,anchor=anchor)
        if not day:
            return []
        found.append((day,match))
    return found


def clock_parts(value):
    items=[]
    previous_ap=None
    for m in CLOCK.finditer(norm(value)):
        h=int(m['h'])
        minute=30 if m['half'] else int(m['m'] or m['j'] or 0)
        ap=m['ap'] or previous_ap
        if ap=='午後' and h<12:
            h+=12
        elif ap=='午前' and h==12 and m['ap']:
            h=0
        if not 0<=h<=23 or not 0<=minute<=59:
            return []
        items.append(f'{h:02}:{minute:02}')
        previous_ap=ap
    return items


def slots(value):
    value=norm(value)
    matches=list(CLOCK.finditer(value))
    s=clock_parts(value)
    if 2<=len(s)<=24 and len(s)%2==0 and len(s)==len(matches):
        pairs=[]
        for i in range(0,len(s),2):
            if s[i]>=s[i+1] or not re.fullmatch(r'\s*(?:から|より|[〜～~])\s*',value[matches[i].end():matches[i+1].start()]):
                break
            if i and not re.fullmatch(r'\s*(?:まで)?\s*(?:[、,・/]|第[一二三四五12345]部|\(\d+\)|第\d+回)\s*',value[matches[i-1].end():matches[i].start()]):
                break
            pairs.append({'start':s[i],'end':s[i+1]})
        if len(pairs)*2==len(s):
            return pairs
    # Two separately numbered start times are not a continuous session.
    if 2<=len(s)<=12 and len(s)==len(matches) and all(
            re.match(r'\s*から',value[m.end():]) and re.search(r'\(\d+\)\s*$',value[:m.start()])
            for m in matches):
        return [{'start':v,'end':None} for v in s]
    return []


def booking(value, event_day, *, fiscal=None):
    value=norm(value)
    if not value or BLOCK.search(value):
        return None
    # On-site only is not an advance reservation.
    if re.match(r'^(?:(?:事前)?(?:申し込み|申込み|申込|予約)(?:は)?\s*)?(?:不要|必要ありません|いりません)',value) or '当日受付' in value:
        if re.search(r'事前申込|事前予約|予約制',value) and not re.search(r'事前(?:予約|申込[み]?|申し込み)(?:は)?不要',value):
            return None
        return {'reservation_type':'none','booking_method':'first_come' if '先着' in value or '当日受付' in value else 'none',
                'status':'not_required','booking_note':'当日受付・詳細は公式ページ' if '当日受付' in value or '当日' in value else None}
    # A separate, labelled application window takes precedence over later
    # lottery announcements and descriptive telephone opening hours.
    window=re.search(r'(?:申込(?:み)?|申し込み)?受付期間\s*[:：]\s*(.+?)(?=\s*(?:申込(?:み)?方法|申し込み方法|※|当選者|抽選結果)\s*[:：]?|$)',value)
    if window:
        value=window[1]+' '+('抽選' if '抽選' in value else '先着' if '先着' in value else '')+' 受付期間'
    # Explicit availability without a dated window. Opening hours are not
    # booking boundaries; never infer an end date from the event day.
    if not dates(value,fiscal=fiscal,anchor=event_day) and re.search(r'(?:申込(?:み)?|申し込み|予約)?受付中(?!止)|募集中',value):
        return {'reservation_type':'advance','booking_method':'first_come' if '先着' in value else 'unknown',
                'status':'open','booking_note':'受付中・申込方法は公式ページ'}
    found=dates(value,fiscal=fiscal,anchor=event_day)
    start=end=st=et=None
    if len(found)==2:
        (a,am),(b,bm)=found
        if not RANGE_SEP.search(value[am.end():bm.start()]) or not re.search(r'まで|期間|受付|申込|申し込',value):
            return None
        if a>b or b>event_day:
            return None
        start,end=a,b
        times=clock_parts(value[am.end():bm.start()])
        st=times[0] if len(times)==1 else None
        times=clock_parts(value[bm.end():])
        et=times[0] if len(times)==1 else None
    elif len(found)==1:
        a,am=found[0]
        if a>event_day:
            return None
        tail=value[am.end():]
        times=clock_parts(tail)
        # Do not interpret unrelated date mentions as booking boundaries.
        if re.match(r'^\s*(?:(?:午前|午後)?\s*\d{1,2}(?::\d{2}|時(?:\d{1,2}分)?)\s*)?(?:まで|〆切|締切)',tail):
            end=a
            et=times[0] if len(times)==1 else None
        elif re.match(r'^\s*(?:(?:午前|午後)?\s*\d{1,2}(?::\d{2}|時(?:\d{1,2}分)?)\s*)?(?:から|より)',tail):
            start=a
            st=times[0] if len(times)==1 else None
        else:
            return None
    else:
        return None
    return {'reservation_type':'advance','booking_method':'lottery' if '抽選' in value else 'first_come' if re.search(r'先着|申込順',value) else 'unknown',
            'status':'unknown','booking_start':str(start) if start else None,'booking_end':str(end) if end else None,
            'booking_start_time':st,'booking_end_time':et,'booking_note':'定員に達し次第終了' if re.search(r'定員.*次第終了',value) else None}


def raw_event(**fields):
    raw={}
    for k,schema in simple_pilot.EVENT['properties'].items():
        raw[k]=None if isinstance(schema['type'],list) else [] if schema['type']=='array' else 'unknown' if 'enum' in schema else ''
    raw.update(fields)
    return raw


def verified(raw,url,now,kind):
    e=simple_pilot.canonical(raw,url,now)
    if e['format_issues'] or not simple_pilot.suitable(e):
        return None
    e.update(quality_state='verified',verification_method='official_structure',adapter=kind,
             last_checked=now.isoformat(),last_check_result='official_structure',verification_version='official-1')
    return e


def annual_tables(soup,url,now):
    result=[]
    for table in soup.find_all('table'):
        rows=table.find_all('tr')
        if not rows:
            continue
        labels=[norm(c.get_text(' ',strip=True)) for c in rows[0].find_all(['th','td'],recursive=False)]
        if len(labels)!=4 or not (labels[0].startswith('実施') and labels[1].startswith('実施園') and '対象' in labels[2] and '申込期間' in labels[3]):
            continue
        caption=table.find('caption')
        heading=table.find_previous(['h2','h3','h4'])
        prefix=' '.join([norm(caption.get_text(' ',strip=True)) if caption else '',
                         norm(heading.get_text(' ',strip=True)) if heading else '',
                         *[norm(p.get_text(' ',strip=True)) for p in table.find_all_previous('p',limit=3)]])
        years=set(re.findall(r'(20\d{2})年度',prefix))
        if len(years)!=1:
            continue
        fiscal=int(next(iter(years)))
        if url.endswith('koguma_iruka.html'):
            groups=[g for g in ('こぐまグループ','いるかグループ') if g in prefix]
            if len(groups)!=1:
                # Prefer the table's own caption/nearest heading over prior text.
                own=norm((caption.get_text(' ',strip=True) if caption else '')+' '+(heading.get_text(' ',strip=True) if heading else ''))
                groups=[g for g in ('こぐまグループ','いるかグループ') if g in own]
            if len(groups)!=1:
                continue
            program=groups[0]
            age_prefix='1歳6か月〜2歳未満と保護者' if program=='こぐまグループ' else '2歳〜3歳未満と保護者'
        else:
            if 'はじめてのママとベビー' not in prefix and '年間予定表' not in prefix:
                continue
            program='はじめてのママとベビー'
            age_prefix='第一子と母親'
        for row in rows[1:]:
            cells=row.find_all(['th','td'],recursive=False)
            if len(cells)!=4 or any(c.get('rowspan','1')!='1' or c.get('colspan','1')!='1' for c in cells):
                continue
            day_text,venue_text,age_text,book_text=[norm(c.get_text(' ',strip=True)) for c in cells]
            if BLOCK.search(' '.join((day_text,venue_text,age_text,book_text))):
                continue
            found=dates(day_text,fiscal=fiscal)
            if len(found)!=2 or not RANGE_SEP.search(day_text[found[0][1].end():found[1][1].start()]):
                continue
            first,last=found[0][0],found[1][0]
            weekday=re.search(r'毎週([月火水木金土日])曜',day_text)
            if not weekday or first>last or (last-first).days!=21 or first.weekday()!=WEEK.index(weekday[1]):
                continue
            # Four-week course; never interpret a month-long range as daily.
            occurrence=[str(first+timedelta(days=i*7)) for i in range(4)]
            if not now.date()<=last<=now.date()+timedelta(days=120):
                continue
            period=booking(book_text,first,fiscal=fiscal)
            if not period or not period.get('booking_start') or not period.get('booking_end'):
                continue
            venue=re.split(r'\s*TEL\s*[:：]|\s*電話[:：]',venue_text,maxsplit=1,flags=re.IGNORECASE)[0].strip()
            if not venue or 'こども園' not in venue or not re.search(r'子ども|こども',age_text):
                continue
            period['booking_note']='電話または園へ直接申込'+('（土日祝除く）' if '土日祝除く' in labels[3] else '')
            period['booking_method']='lottery' if '抽選' in ' '.join(labels) or '抽選' in (period.get('booking_note') or '') or '抽選' in book_text else 'unknown'
            # Preserve cohort and application channel; use only necessary factual labels.
            cohort=re.split(r'[・•]\s*\d+組',age_text,maxsplit=1)[0].strip(' ・')[:90]
            raw=raw_event(title=program+'（'+venue.split('（')[0].split('(')[0]+'）',city='豊中市',
                          venue=venue[:100],age=age_prefix+'／'+cohort,start=str(first),end=str(last),
                          schedule_type='selected',event_dates=occurrence,time_slots=slots(day_text),
                          audience_type='family',schedule_note='全4回・日程詳細は公式表で確認',**period)
            e=verified(raw,url,now,'toyonaka_annual')
            if e:
                result.append(e)
    return result


def section_text(heading):
    parts=[]
    for node in heading.next_elements:
        if isinstance(node,Tag) and node.name in ('h1','h2','h3','h4'):
            break
        if isinstance(node,NavigableString) and heading not in node.parents:
            if any(p.name in ('script','style','nav','footer') for p in node.parents):
                continue
            parts.append(str(node))
            if len(' '.join(parts))>500:
                break
    return norm(' '.join(parts))


def fields_from(soup):
    found={}
    conflict=set()
    def add(label,value):
        k=HEAD.get(norm(label).rstrip('：:'))
        value=norm(value)
        if k and value:
            if k in found and found[k]!=value:
                conflict.add(k)
            else:
                found[k]=value
    for h in soup.find_all(['h2','h3','h4']):
        add(h.get_text(' ',strip=True),section_text(h))
    for dt in soup.find_all('dt'):
        dd=dt.find_next_sibling()
        if dd and dd.name=='dd':
            add(dt.get_text(' ',strip=True),dd.get_text(' ',strip=True))
    for tr in soup.find_all('tr'):
        cells=tr.find_all(['th','td'],recursive=False)
        if len(cells)==2:
            add(cells[0].get_text(' ',strip=True),cells[1].get_text(' ',strip=True))
    for li in soup.find_all('li'):
        value=norm(li.get_text(' ',strip=True))
        for label in sorted(HEAD,key=len,reverse=True):
            if re.match(re.escape(label)+r'\s*[:：\s]',value) or (label=='定員' and re.match(r'定員\d',value)):
                add(label,re.sub('^'+re.escape(label)+r'\s*[:：]?\s*','',value))
                break
    return {} if conflict & {'date','booking','age','venue'} else found


def single_event(soup,url,now):
    host=urlsplit(url).netloc
    titles=[norm(h.get_text(' ',strip=True)) for h in soup.find_all('h1') if norm(h.get_text(' ',strip=True))]
    titles=[t for t in titles if not re.search(r'イベント一覧|ホームページ$|サイトマップ|公園はイベントがいっぱい',t)]
    if len(titles)!=1:
        # Expo includes related-event headings. Use the heading immediately
        # preceding the unique event-details table, only on that known host.
        if host!='www.expo70-park.jp':
            return []
        tables=[t for t in soup.find_all('table') if re.search(r'日程',t.get_text()) and re.search(r'対象',t.get_text()) and re.search(r'場所',t.get_text())]
        if len(tables)!=1:
            return []
        h=tables[0].find_previous('h1')
        if not h or not norm(h.get_text(' ',strip=True)):
            return []
        titles=[norm(h.get_text(' ',strip=True))]
    title=titles[0]
    f=fields_from(soup)
    if host=='www.expo70-park.jp':
        if 'moricara' not in f.get('venue','').lower() and '自然観察学習館' not in f.get('venue',''):
            return []
        headings=[h for h in soup.find_all(['h2','h3','h4']) if re.search(r'お申し込み方法',h.get_text(' ',strip=True))]
        if len(headings)==1:
            f['booking']=section_text(headings[0]).split('自然観察学習館 moricara')[0]
    if not all(f.get(k) for k in ('date','venue','age')):
        return []
    primary=soup.find('main') or soup.find('article')
    if primary and BLOCK.search(norm(primary.get_text(' ',strip=True))):
        return []
    if len(f['venue'])>160 or len(f['age'])>160 or BLOCK.search(' '.join([title,*f.values()])):
        return []
    if re.search(r'託児|一時保育|(?:乳幼児|未就学児|子ども)の保護者(?:のみ|対象|$)',f['age']) or re.search(r'成人|大人のみ|保護者のみ|中学生以上|高校生以上',f['age']):
        return []
    if not CHILD.search(f['age']) and not (host=='www.expo70-park.jp' and 'どなたでも' in f['age'] and re.search(r'小学生以下.*保護者',f.get('price','')) and ACTIVITY.search(title)):
        return []
    title_nodes=[h for h in soup.find_all('h1') if norm(h.get_text(' ',strip=True))==title]
    if not (ACTIVITY.search(title) or CHILD.search(title)) or (title_nodes and BLOCK.search(section_text(title_nodes[0]))):
        return []
    days=dates(f['date'])
    if not days and host=='www.city.toyonaka.osaka.jp':
        from src.official_extra import published_year
        updated=published_year(soup)
        # An explicit dated title, explicit publication year, and weekday
        # independently agree. Do not borrow a year from today's date.
        if updated:
            fiscal=updated.year-int(updated.month<4)
            title_days=dates(title,fiscal=fiscal)
            field_days=dates(f['date'],fiscal=fiscal)
            if (len(title_days)==len(field_days)==1 and title_days[0][0]==field_days[0][0]
                    and field_days[0][1]['w']
                    and updated<=field_days[0][0]<=updated+timedelta(days=120)):
                days=field_days
    if len(days)!=1:
        return []
    day=days[0][0]
    if not now.date()<=day<=now.date()+timedelta(days=120):
        return []
    period=booking(f['booking'],day) if f.get('booking') else {'reservation_type':'unknown','booking_method':'unknown','status':'unknown'}
    if not period:
        return []
    price=f.get('price')
    if price and re.fullmatch(r'(いりません|不要|無料)[。.]?',price):
        price='無料'
    if period['booking_method']=='unknown':
        if re.search(r'先着|申込順',f.get('capacity','')):
            period['booking_method']='first_come'
        elif '抽選' in f.get('capacity',''):
            period['booking_method']='lottery'
    raw=raw_event(title=title[:120],city=CITIES[host],venue=f['venue'][:100],age=f['age'][:100],
                  price=price[:100] if price else None,start=str(day),end=str(day),schedule_type='selected',
                  event_dates=[str(day)],time_slots=slots(f.get('time') or f['date']),
                  audience_type='family' if '親子' in title or '保護者' in f['age'] else 'children' if CHILD.search(f['age']) else 'all_ages',**period)
    e=verified(raw,url,now,'labelled_detail')
    return [e] if e else []


def parse(content,url,now):
    if not supported(url) or not content or content.startswith(b'%PDF-'):
        return []
    soup=BeautifulSoup(content,'lxml')
    if url in ANNUAL:
        return annual_tables(soup,url,now)
    from src import (
        official_extra,
        official_library,
        official_monthly,
        official_recurring,
    )
    if url==official_library.SETTSU_LIBRARY:
        return official_library.parse(soup,url,now)
    result=official_recurring.parse(soup,url,now)
    if result:
        return result
    result=official_extra.parse(soup,url,now)
    if result:
        return result
    if official_monthly.recognized(soup,url):
        return official_monthly.parse(soup,url,now)
    return single_event(soup,url,now)


def init(db):
    db.execute('CREATE TABLE IF NOT EXISTS official_events(id TEXT PRIMARY KEY,url TEXT NOT NULL,payload TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS official_attempts(url TEXT PRIMARY KEY,status TEXT NOT NULL,checked_at TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS official_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
    if not db.execute("SELECT 1 FROM official_meta WHERE key='layout_v124'").fetchone():
        db.execute("DELETE FROM official_attempts WHERE status='unsupported_or_no_current_event'")
        db.execute("INSERT INTO official_meta VALUES ('layout_v124','done')")
    db.commit()


def fetch_details(urls, fetch, workers=1):
    if workers<=1:
        for url in urls:
            print('[公式定型欄]',url,flush=True)
            try:
                yield url,fetch(url)[0],None
            except (ValueError,requests.RequestException,OSError) as exc:
                yield url,None,exc
        return
    # Only network I/O in threads; one URL per host per batch.
    queues=defaultdict(deque)
    for url in urls:
        queues[urlsplit(url).netloc].append(url)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while queues:
            batch=[]
            for host in list(queues)[:workers]:
                url=queues[host].popleft()
                if not queues[host]:
                    del queues[host]
                print('[公式定型欄]',url,flush=True)
                batch.append((url,pool.submit(fetch,url)))
            for url,future in batch:
                try:
                    yield url,future.result()[0],None
                except (ValueError,requests.RequestException,OSError) as exc:
                    yield url,None,exc


def collect(db,registry,pilot,now,fetch,rows,seed_urls=(),limit=24,*,workers=1):
    """Parse current pages only; persist structured facts, never source text."""
    from src.official_extra import IKEDA
    from src.official_library import SETTSU_LIBRARY
    from src.watch import BOOKING_PRIORITY, detail_discovery, pending, report

    init(db)
    old=[json.loads(p) for p, in db.execute('SELECT payload FROM official_events')]
    ai=[json.loads(p) for p, in db.execute('SELECT payload FROM simple_events')]
    # Annual schedules must be read every run, even if their listing hash did
    # not change. Previously known high-value details are revalidated first.
    live=[e for e in old+ai if simple_pilot.suitable(e) and e.get('quality_state')!='rejected'
          and (e.get('end') or e.get('start') or '')>=str(now.date())]
    choices=[]
    # Interleave useful events, known schedules, and new reservation-rich links.
    for e in live:
        e['status']=booking_status(e,now)
    catalog=report(db) if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='watch_sources'").fetchone() else {'sites':[]}
    ordered=simple_pilot.select_candidates(live,now.date())
    for e in ordered:
        choices.append(simple_pilot.detail_url(e,catalog,registry,pilot))
        choices.append(e['source_url'])
    for group in classify(live,now.date()).values():
        choices.extend(e['source_url'] for e in group)
    recent_unsupported={u for u, in db.execute(
        "SELECT a.url FROM official_attempts a LEFT JOIN watch_pending p ON p.url=a.url WHERE a.status!='parsed' AND (a.checked_at>=? OR (a.status='not_found' AND a.checked_at>=?)) AND (p.added_at IS NULL OR p.added_at<=a.checked_at)",
        ((now-timedelta(days=7)).isoformat(),(now-timedelta(days=28)).isoformat()))}
    priority=[r['url'] for r in rows if r.get('booking_priority') and r['url'] not in recent_unsupported]
    pending_urls=[r['url'] for r in rows if r['url'] not in recent_unsupported]
    old_urls={e['source_url'] for e in old}
    useful=[url for url in choices if supported(url) and (url in old_urls or url not in recent_unsupported)]
    # Retain room for previously unseen event sources in each run.
    def allowed_urls(seq):
        return list(dict.fromkeys(u for u in seq if supported(u) and simple_pilot.approved(u,registry,pilot)))
    seeds=allowed_urls([*ANNUAL,IKEDA,SETTSU_LIBRARY,*[u for u in seed_urls if u not in recent_unsupported or u in old_urls]])
    known=allowed_urls(useful)
    new=allowed_urls([*priority,*pending_urls])
    # Give each newly discovered source a useful chance before filling the
    # remainder with old candidates. Seed URLs are revalidated, not facts.
    fresh=[u for u in new if u not in seeds and u not in known]
    quota=min(len(fresh),max(5,limit//3))
    kept=list(dict.fromkeys([*seeds,*known]))[:max(0,limit-quota)]
    selected=list(dict.fromkeys([*kept,*fresh[:quota],*seeds,*known,*new]))[:limit]
    events=[]
    outcomes=[]
    for url,content,error in fetch_details(selected,fetch,workers):
        try:
            if error:
                raise error
            found=parse(content,url,now)
            if found:
                detail_discovery(db,url,content,registry,pilot)
                # Replacement only in isolated adapter table. AI records are not deleted.
                with db:
                    db.execute('DELETE FROM official_events WHERE url=?',(url,))
                    db.executemany('INSERT OR REPLACE INTO official_events VALUES (?,?,?)',
                                   [(e['id'],url,json.dumps(e,ensure_ascii=False)) for e in found])
                events.extend(found)
                if all(e['adapter'] in ('labelled_detail','mall_workshop','expo_public','ibaraki_cms','mall_family','recurring_relative','public_ticket') for e in found):
                    with db:
                        db.execute("UPDATE watch_pending SET state='done',last_error=NULL WHERE url=?",(url,))
            elif url in old_urls:
                pending(db,url,'detail',BOOKING_PRIORITY,now,changed=True)
            outcomes.append({'url':url,'status':'parsed' if found else 'unsupported_or_no_current_event',
                             'events':len(found),'digest':hashlib.sha256(content).hexdigest() if content else None})
        except (ValueError,requests.RequestException,OSError) as exc:
            outcomes.append({'url':url,'status':'failed','error':str(exc)[:150]})
            if (isinstance(exc, requests.HTTPError) and exc.response is not None and exc.response.status_code in (404,410)) or re.match(r'HTTP (?:404|410):',str(exc)):
                with db:
                    db.execute("INSERT OR REPLACE INTO official_attempts VALUES (?,?,?)",(url,'not_found',now.isoformat()))
                continue
        with db:
            db.execute('INSERT OR REPLACE INTO official_attempts VALUES (?,?,?)',(url,outcomes[-1]['status'],now.isoformat()))
    return events,outcomes
