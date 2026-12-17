"""Monthly library tables with explicit occurrence dates and audience separation."""
import re
from datetime import date, timedelta

from src import official_adapter as a

SETTSU_LIBRARY='https://settsu-library.jp/calendar.html'
UNKNOWN={'reservation_type':'unknown','booking_method':'unknown','status':'unknown'}
LIST_DAYS=r'\d{1,2}日(?:\s*[・、,]\s*\d{1,2}日)*'


def month_context(table):
    heading=table.find_previous('h3')
    if heading is None:
        return None
    title=a.norm(heading.get_text(' ',strip=True))
    facility=re.fullmatch(r'(摂津市民図書館|鳥飼図書センター)\s*催し一覧',title)
    if not facility:
        return None
    pieces=[]
    for node in heading.next_elements:
        if node is table:
            break
        if getattr(node,'name',None) in ('h1','h2','h3','table'):
            return None
        if isinstance(node,a.NavigableString) and heading not in node.parents:
            pieces.append(str(node))
    caption=table.find('caption')
    if caption:
        pieces.append(caption.get_text(' ',strip=True))
    years=set(re.findall(r'(20\d{2})年\s*(\d{1,2})月',a.norm(' '.join(pieces))))
    if len(years)!=1:
        return None
    year,month=map(int,next(iter(years)))
    return facility[1],year,month


def explicit_days(value,year,month,weekday):
    out=[]
    for n in re.findall(r'(\d{1,2})日',value):
        try:
            day=date(year,month,int(n))
        except ValueError:
            return []
        if day.weekday()!=a.WEEK.index(weekday):
            return []
        out.append(day)
    return sorted(set(out))


def start_time(text):
    hit=re.search(r'(?:午前|午後)?\s*\d{1,2}(?:時(?:\d{1,2}分)?|:\d{2})\s*(?:[〜～~]|から)',text)
    values=a.clock_parts(hit[0]) if hit else []
    return [{'start':values[0],'end':None}] if len(values)==1 else []


def parse(soup,url,now):
    if url!=SETTSU_LIBRARY:
        return []
    events=[]
    for table in soup.find_all('table'):
        ctx=month_context(table)
        if not ctx:
            continue
        facility,year,month=ctx
        rows=table.find_all('tr')
        if not rows or [a.norm(x.get_text()).replace(' ','') for x in rows[0].find_all(['th','td'],recursive=False)]!=['行事名','日時','場所']:
            continue
        for row in rows[1:]:
            cells=row.find_all(['td','th'],recursive=False)
            if len(cells)!=3 or any(c.get('rowspan','1')!='1' or c.get('colspan','1')!='1' for c in cells):
                continue
            name,text,venue=(a.norm(c.get_text(' ',strip=True)) for c in cells)
            if a.BLOCK.search(name+' '+text) or not venue or len(venue)>120:
                continue
            days=[]
            age=None
            times=[]
            booking=dict(UNKNOWN)
            if name=='映画会':
                child='子ども向け'
                weekday=re.search(r'毎週([月火水木金土日])曜',text)
                if not weekday:
                    continue
                # Shared dates only when the separate child's session is
                # explicitly stated before the adult's session.
                same=re.search(r'子ども向け\s*(.*?)\s*大人向け',text)
                split=re.search(rf'({LIST_DAYS})\s*\(子ども向け\)',text)
                shared=re.search(rf'{month}月の開催日\s*({LIST_DAYS})',text)
                if same and shared:
                    days=explicit_days(shared[1],year,month,weekday[1])
                    times=start_time(same[1])
                elif split:
                    days=explicit_days(split[1],year,month,weekday[1])
                    times=start_time(text.split('開催日')[0])
                    child_venue=re.search(r'\(子ども向け\)\s*(.*)$',venue)
                    if child_venue:
                        venue=child_venue[1]
                    else:
                        continue
                name+='（子ども向け）'
                age=child
            elif re.search(r'おはなし会|おはなし玉手箱|おはなしぽっぽ',name):
                special=re.search(r'日時\s*[:：]\s*(.*?)(?=\s*内容\s*[:：]|$)',text)
                listed=re.search(rf'{month}月の開催日\s*({LIST_DAYS})',text)
                weekday=re.search(r'毎週([月火水木金土日])曜',text)
                if special:
                    found=a.dates(special[1],fiscal=year-int(month<4))
                    if len(found)!=1 or found[0][0].month!=month or not found[0][1]['w']:
                        continue
                    days=[found[0][0]]
                    times=a.slots(special[1]) or start_time(special[1])
                elif listed and weekday:
                    days=explicit_days(listed[1],year,month,weekday[1])
                    times=start_time(text.split(f'{month}月の開催日')[0])
                target=re.search(r'対象\s*[:：]\s*(.*?)(?=\s*(?:定員|入場料|参加費|※)|$)',text)
                age=target[1] if target else '子ども向けおはなし会'
                if '当日先着' in text:
                    booking={'reservation_type':'none','booking_method':'first_come','status':'not_required','booking_note':'当日先着・定員は公式参照'}
            if not days or not age or not times:
                continue
            # The ordinary story time deliberately omits special event dates.
            # Keep independent rows rather than adding missing Saturdays.
            for day in days:
                if not now.date()<=day<=now.date()+timedelta(days=120):
                    continue
                raw=a.raw_event(title=name[:120],city='摂津市',venue=(facility+' '+venue)[:100],age=age[:100],
                    price='無料' if re.search(r'入場料無料|参加費無料',text) else None,
                    start=str(day),end=str(day),event_dates=[str(day)],schedule_type='selected',
                    time_slots=times,audience_type='children',**booking)
                e=a.verified(raw,url,now,'settsu_library_monthly')
                if e:
                    events.append(e)
    return events
