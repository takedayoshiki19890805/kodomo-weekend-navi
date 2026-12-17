"""Bounded extraction of official multi-event sections and Japanese CMS fields.

The year/weekday and section boundaries are checked independently. A monthly
page does not imply daily availability or that applications are still open.
"""
import re
from datetime import date, timedelta

from src import official_adapter as a
from src.official_extra import published_year

IBARAKI = 'https://www.city.ibaraki.osaka.jp/'
SETTSU = 'https://www.city.settsu.osaka.jp/'
SHIMAMOTO = 'https://www.town.shimamoto.lg.jp/site/library/'
UNKNOWN = {'reservation_type':'unknown','booking_method':'unknown','status':'unknown'}
MONTH = re.compile(r'(?:(20\d{2})年|令和(\d{1,2})年)\s*(\d{1,2})月')


def unique_heading(soup):
    titles = [a.norm(h.get_text(' ',strip=True)) for h in soup.find_all('h1') if a.norm(h.get_text(' ',strip=True))]
    return titles[0] if len(titles)==1 else ''


def within(day, now):
    return now.date()<=day<=now.date()+timedelta(days=120)


def section(heading, stop):
    """Collect a bounded section, preserving block-level label boundaries."""
    chunks=[]
    cell=heading.find_parent(['td','th'])
    for node in heading.next_elements:
        if cell is not None and cell not in node.parents:
            break
        if getattr(node,'name',None) in stop:
            break
        if (isinstance(node,a.NavigableString) and heading not in node.parents
                and not any(p.name in ('script','style','footer','nav','header') for p in node.parents)):
            chunks.append(a.norm(str(node)))
    return a.norm(' '.join(chunks))


def monthly_context(title):
    match=MONTH.search(title)
    if not match:
        return None
    try:
        return date(int(match[1]) if match[1] else 2018+int(match[2]),int(match[3]),1)
    except ValueError:
        return None


def publication_dates(text, updated):
    """Yearless days only with a corroborating weekday and dated publication."""
    dates=a.dates(text)
    if dates:
        return dates
    if not updated:
        return []
    results=[]
    for fiscal in (updated.year-1,updated.year):
        possible=a.dates(text,fiscal=fiscal)
        if possible and all(m['w'] for _,m in possible) and all(updated-timedelta(days=31)<=d<=updated+timedelta(days=120) for d,_ in possible):
            results.append(possible)
    return results[0] if len(results)==1 else []


def labelled(text, label, stop=r'時間|場所|対象|定員|材料費|参加費|費用|持ち物|内容|講師|問い合わせ|申込'):
    match=re.search(rf'{label}\s*[:：]\s*(.*?)(?=\s*(?:{stop})\s*[:：]|$)',text)
    return match[1].strip() if match else ''


def child_age(value):
    return bool(a.CHILD.search(value) and not re.search(r'(?:保護者|成人|大人)(?:のみ|限定)|中学生以上|高校生以上|託児|一時保育',value))


def shimamoto(soup,url,now):
    title=unique_heading(soup)
    context=monthly_context(title)
    if not context or not re.search(r'図書館のイベント',title):
        return []
    out=[]
    for h in soup.find_all('h2'):
        name=a.norm(h.get_text(' ',strip=True))
        if not re.search(r'おはなし[か会]|かみしばい|紙芝居|読み聞かせ',name):
            continue
        headings=[]
        for node in h.next_elements:
            if getattr(node,'name',None) in ('h1','h2'):
                break
            if getattr(node,'name',None)=='h3' and a.norm(node.get_text()).startswith('開催日'):
                headings.append(node)
        if len(headings)!=1:
            continue
        dt=a.norm(headings[0].get_text(' ',strip=True))
        found=a.dates(dt,fiscal=context.year-int(context.month<4))
        if not found or any(d.month!=context.month or d.year!=context.year for d,_ in found):
            continue
        # A shared weekday at the end must agree with every listed date.
        shared=re.search(r'すべて([月火水木金土日])曜',dt)
        if not all((m['w'] or shared) and (not shared or d.weekday()==a.WEEK.index(shared[1])) for d,m in found):
            continue
        body=section(headings[0],('h1','h2','h3'))
        time=labelled(body,'時間',r'場所')
        venue=re.search(r'場所\s*[:：]\s*([^。※]+)',body)
        if not venue or not a.slots(time) or a.BLOCK.search(body):
            continue
        venue=venue[1].strip()
        if not venue.startswith('図書館内') or '幼児コーナー' not in venue:
            continue
        for day,_ in found:
            # Explicit closure notices affect only the date they name.
            if not within(day,now) or re.search(rf'{day.month}月{day.day}日[^。※]{{0,70}}休館',body):
                continue
            raw=a.raw_event(title=name[:120],city='島本町',venue='島本町立図書館 幼児コーナー',
                age=None,start=str(day),end=str(day),schedule_type='selected',event_dates=[str(day)],
                time_slots=a.slots(time),audience_type='children',**UNKNOWN)
            e=a.verified(raw,url,now,'monthly_sections')
            if e:
                out.append(e)
    return out


def settsu(soup,url,now):
    title=unique_heading(soup)
    context=monthly_context(title)
    venue=re.match(r'([^()（）]+公民館)講座',title)
    if not context or not venue or '受付分' not in title:
        return []
    # Shared booking policy precedes the individual course headings.
    heading=next((h for h in soup.find_all('h2') if '講座案内' in h.get_text()),None)
    if not heading:
        return []
    common=section(heading,('h1','h2','h3'))
    booking=re.search(r'受付は\s*(\d{1,2})月\s*(\d{1,2})日から[^。]*先着順',common)
    if not booking or int(booking[1])!=context.month or a.BLOCK.search(common):
        return []
    try:
        start=date(context.year,context.month,int(booking[2]))
    except ValueError:
        return []
    out=[]
    for h in soup.find_all('h3'):
        name=a.norm(h.get_text(' ',strip=True))
        body=section(h,('h1','h2','h3'))
        if not a.ACTIVITY.search(name) or a.BLOCK.search(name+' '+body):
            continue
        text=labelled(body,'とき')
        age=labelled(body,'対象',r'定員|材料費|参加費|費用|持ち物').split('※')[0].strip()
        dates=a.dates(text,fiscal=context.year-int(context.month<4))
        if (len(dates)!=1 or not dates[0][1]['w'] or not child_age(age)
                or not within(dates[0][0],now) or dates[0][0]<start or dates[0][0]>start+timedelta(days=90)):
            continue
        day=dates[0][0]
        price=labelled(body,'(?:材料費|参加費|費用)')
        raw=a.raw_event(title=name[:120],city='摂津市',venue=venue[1],age=age[:100],price=price[:100] or None,
            start=str(day),end=str(day),schedule_type='selected',event_dates=[str(day)],time_slots=a.slots(text),
            audience_type='family' if '保護者' in age else 'children',reservation_type='advance',booking_method='first_come',
            status='unknown',booking_start=str(start),booking_note='先着順・受付状況は公式へ確認')
        e=a.verified(raw,url,now,'monthly_sections')
        if e:
            out.append(e)
    return out


def cms_fields(soup):
    # The main metadata definition list and event-detail table are distinct.
    meta={}
    for dt in soup.find_all('dt'):
        k=a.norm(dt.get_text(' ',strip=True))
        nxt=dt.find_next_sibling()
        if nxt and nxt.name=='dd' and k in ('開催日・期間','開催場所・会場','申込み'):
            value=a.norm(nxt.get_text(' ',strip=True))
            if k in meta and meta[k]!=value:
                return {},{}
            meta[k]=value
    details={}
    for tr in soup.find_all('tr'):
        cells=tr.find_all(['td','th'],recursive=False)
        if len(cells)==2:
            k=a.norm(cells[0].get_text(' ',strip=True))
            if k in ('対象','定員','申込み','費用','参加費','内容'):
                if k in details:
                    return {},{}
                details[k]=cells[1]
    return meta,details


def ibaraki(soup,url,now):
    title=unique_heading(soup)
    updated=published_year(soup)
    meta,details=cms_fields(soup)
    if not title or not updated or '開催日・期間' not in meta or not a.ACTIVITY.search(title):
        return []
    date_text=meta['開催日・期間']
    found=publication_dates(date_text,updated)
    closed=set()
    booking_row=a.norm(details['申込み'].get_text(' ',strip=True)) if '申込み' in details else ''
    for m in re.finditer(r'(?<!\d)([1-9])は申込終了しました',booking_row):
        closed.add(int(m[1]))
    stripped_booking=re.sub(r'(?<!\d)[1-9]は申込終了しました','',booking_row)
    if (not found or a.BLOCK.search(title+' '+stripped_booking) or a.BLOCK.search(meta.get('申込み',''))
            or any(a.BLOCK.search(a.norm(v.get_text(' ',strip=True))) for k,v in details.items() if k!='申込み')):
        # Even one partial closure requires a separate interpretation of each
        # session. Do not claim that all sessions remain available.
        return []
    def value(key):
        return a.norm(details[key].get_text(' ',strip=True)) if key in details else ''
    venue=meta.get('開催場所・会場','')
    if not venue or len(venue)>120:
        return []
    if len(found)==1 and child_age(value('対象')):
        day=found[0][0]
        if not within(day,now):
            return []
        book=meta.get('申込み','')
        period=a.booking(book,day) if book else UNKNOWN
        if not period:
            return []
        if period.get('booking_method')=='unknown' and '先着' in value('定員'):
            period=dict(period,booking_method='first_come')
        time_slots=a.slots(date_text)
        if closed:
            # Only if the public numbered form links independently identify
            # every session and the reported numbers have an exact mapping.
            numbered={}
            for link in details['申込み'].find_all('a'):
                text=a.norm(link.get_text(' ',strip=True))
                m=re.match(r'([1-9])[、,.]\s*',text)
                if m and a.slots(text):
                    numbered[int(m[1])]=a.slots(text)
            if not time_slots or set(numbered)!=set(range(1,len(time_slots)+1)) or any(numbered[i]!=[slot] for i,slot in enumerate(time_slots,1)) or not closed<=set(numbered):
                return []
            time_slots=[slot for i,slot in enumerate(time_slots,1) if i not in closed]
            if not time_slots:
                return []
            period=dict(period,booking_note='一部の回は受付終了。残りの回も空きは公式で確認')
        raw=a.raw_event(title=title[:120],city='茨木市',venue=venue,age=value('対象')[:100],
            price=(value('費用') or value('参加費'))[:100] or None,start=str(day),end=str(day),schedule_type='selected',
            event_dates=[str(day)],time_slots=time_slots,audience_type='family' if '保護者' in value('対象') else 'children',**period)
        e=a.verified(raw,url,now,'ibaraki_cms')
        return [e] if e else []
    # For multiple occurrences, each child-specific section must match a
    # separately listed day. Do not flatten the date range or mix age/venue.
    out=[]
    content=details.get('内容')
    if closed or not content or meta.get('申込み') or value('申込み') or '図書館' not in venue or re.search(r'[、,]',venue) or 'おはなし会' not in title:
        return []
    for h in content.find_all('h3'):
        name=a.norm(h.get_text(' ',strip=True))
        text=section(h,('h1','h2','h3','h4'))
        child=re.search(r'対象\s*[:：]\s*([^。※]+)',text)
        days=publication_dates(text,updated)
        # Restrict each heading to its own date/time and age.
        if len(days)!=1 or days[0][0] not in {d for d,_ in found} or not child or not child_age(child[1]):
            continue
        day=days[0][0]
        if not within(day,now) or not re.search(r'おはなし|紙芝居|読み聞かせ',name):
            continue
        raw=a.raw_event(title=(title.split('）')[0]+'）'+name if '）' in title else title+' '+name)[:120],
            city='茨木市',venue=venue,age=child[1].split('定員')[0][:100],start=str(day),end=str(day),
            schedule_type='selected',event_dates=[str(day)],time_slots=a.slots(text[:child.start()]),audience_type='children',**UNKNOWN)
        e=a.verified(raw,url,now,'monthly_sections')
        if e:
            out.append(e)
    return out


def parse(soup,url,now):
    if url.startswith(SHIMAMOTO):
        return shimamoto(soup,url,now)
    if url.startswith(SETTSU):
        return settsu(soup,url,now)
    if url.startswith(IBARAKI):
        return ibaraki(soup,url,now)
    return []

def recognized(soup,url):
    title=unique_heading(soup)
    if url.startswith(SHIMAMOTO) and '図書館のイベント' in title:
        return True
    if url.startswith(SETTSU) and '公民館講座' in title and '受付分' in title:
        return True
    return url.startswith(IBARAKI) and '開催日・期間' in cms_fields(soup)[0]
