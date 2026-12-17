"""Narrow parsers for recurring play parks and public event layouts.

Extract only from live official content. No historical event payload becomes
verified merely because it was present in the database.
"""
import re
from datetime import date, timedelta

from src import official_adapter as a

IKEDA = 'https://www.city.ikeda.osaka.jp/event/1572332972709.html'
MALL = 'mitsui-shopping-park.com'
EXPO = 'www.expo70-park.jp'
PUBLIC = re.compile(r'イルミナイト万博|ラーメンEXPO', re.IGNORECASE)


def table_fields(table):
    result = {}
    for tr in table.find_all('tr'):
        cells = tr.find_all(['th','td'],recursive=False)
        if len(cells)==2:
            k,v = (a.norm(c.get_text(' ',strip=True)) for c in cells)
            if k in result and result[k]!=v:
                return {}
            result[k]=v
    return result


def published_year(soup):
    # Date labels explicitly identify the current fiscal-year schedule.
    matches = set(re.findall(r'更新日\s*[:：]?\s*(20\d{2})年\s*(\d{1,2})月\s*(\d{1,2})日',
                             a.norm(soup.get_text(' ',strip=True))))
    if len(matches)!=1:
        return None
    y,m,d=map(int,next(iter(matches)))
    try:
        return date(y,m,d)
    except ValueError:
        return None


def selected_ranges(value, year):
    """A bounded sequence of explicitly paired dates, never a whole calendar interval."""
    value=a.norm(value)
    total=re.search(r'計\s*(\d+)日間',value)
    if not total:
        return []
    value=value[:total.start()]
    matches=list(a.DATE.finditer(value))
    if not matches or len(matches)%2 or len(matches)>40:
        return []
    found=[]
    previous=None
    for match in matches:
        if not match['w']:
            return []
        # One calendar year only unless explicitly different. A missing month
        # inherits from the preceding date; weekday must independently agree.
        if match['y'] and int(match['y'])!=year:
            return []
        if match['era'] and 2018+int(match['e'])!=year:
            return []
        month=int(match['m']) if match['m'] else previous.month if previous else None
        if not month:
            return []
        try:
            day=date(year,month,int(match['d']))
        except ValueError:
            return []
        if a.WEEK[day.weekday()]!=match['w']:
            return []
        found.append(day)
        previous=day
    days=[]
    for i in range(0,len(matches),2):
        if not re.fullmatch(r'\s*[〜～~]\s*',value[matches[i].end():matches[i+1].start()]):
            return []
        first,last=found[i:i+2]
        if first>last or (last-first).days>14 or (days and first<=days[-1]):
            return []
        days.extend(first+timedelta(days=n) for n in range((last-first).days+1))
    return days if int(total[1])==len(days) else []


def public_expo(soup,url,now):
    # The main event and related attractions share one page. Never merge
    # their table fields. Read only a table with an explicit matching venue.
    main=[a.norm(h.get_text(' ',strip=True)) for h in soup.find_all('h1')]
    titles=[t for t in main if PUBLIC.match(t.replace('第12回 ','').replace('第13回 ','')) or re.match(r'第\d+回\s*ラーメンEXPO',t)]
    if not titles:
        return []
    title=titles[0]
    main_nodes=[h for h in soup.find_all('h1') if a.norm(h.get_text(' ',strip=True))==title]
    if a.BLOCK.search(title) or any(a.BLOCK.search(a.section_text(h)) for h in main_nodes):
        return []
    y=re.search(r'20\d{2}',title)
    if not y:
        return []
    year=int(y[0])
    illumination='イルミナイト' in title
    venue='太陽の広場' if illumination else 'お祭り広場'
    result=[]
    for table in soup.find_all('table'):
        fields=table_fields(table)
        if fields.get('場所')!=venue or not all(k in fields for k in ('日程','時間','料金')):
            continue
        if a.BLOCK.search(' '.join(fields.values())) or not fields['料金'].startswith(('観覧無料','入場無料')):
            continue
        days=selected_ranges(fields['日程'],year)
        if not days or days[-1]<now.date() or days[0]>now.date()+timedelta(days=120):
            continue
        # The main public programme is not presented as a guaranteed
        # reservation-free or free admission event.
        times=re.match(r'\d{1,2}:\d{2}\s*[〜～~]\s*\d{1,2}:\d{2}',fields['時間'])
        if not times:
            continue
        raw=a.raw_event(title=title[:120],city='吹田市',venue='万博記念公園 '+venue,age=None,
            price=fields['料金'][:100],
            start=str(days[0]),end=str(days[-1]),schedule_type='selected',event_dates=list(map(str,days)),
            time_slots=a.slots(times[0]),audience_type='all_ages',reservation_type='unknown',
            booking_method='unknown',status='unknown',schedule_note='指定日のみ開催・最新の入園条件を公式で確認')
        e=a.verified(raw,url,now,'expo_public')
        if e:
            result.append(e)
    return result if len(result)==1 else []


def ikeda_playpark(soup,url,now):
    if not any('池田市どこでもプレイパーク' in h.get_text() for h in soup.find_all('h1')):
        return []
    updated=published_year(soup)
    if not updated:
        return []
    fiscal=updated.year-int(updated.month<4)
    # Require the explicit attendance/age/price fields in the outer table.
    outer={}
    for t in soup.find_all('table'):
        f=table_fields(t)
        if all(k in f for k in ('対象','費用','参加方法')):
            outer=f
            break
    if ('乳幼児は保護者同伴' not in outer.get('対象','') or '無料' not in outer.get('費用','')
            or '出入り自由' not in outer.get('参加方法','') or a.BLOCK.search(' '.join(outer.values()))):
        return []
    result=[]
    for t in soup.find_all('table'):
        trs=t.find_all('tr')
        if not trs or [a.norm(c.get_text()) for c in trs[0].find_all(['th','td'],recursive=False)]!=['日程','場所','時間']:
            continue
        for row in trs[1:]:
            cells=row.find_all(['td','th'],recursive=False)
            if len(cells)!=3:
                continue
            day_text,venue,time=(a.norm(c.get_text(' ',strip=True)) for c in cells)
            days=a.dates(day_text,fiscal=fiscal)
            slots=a.slots(time)
            if (len(days)!=1 or not slots or not venue or len(venue)>80 or a.BLOCK.search(' '.join((day_text,venue,time)))):
                continue
            day=days[0][0]
            if not now.date()<=day<=now.date()+timedelta(days=120):
                continue
            raw=a.raw_event(title='池田市どこでもプレイパーク',city='池田市',venue=venue,age=outer['対象'][:100],
                price=outer['費用'][:100],start=str(day),end=str(day),schedule_type='selected',event_dates=[str(day)],time_slots=slots,
                audience_type='family',reservation_type='none',booking_method='none',status='not_required',
                booking_note='当日出入り自由・混雑時は人数制限あり',schedule_note='雨天中止・最新情報は公式で確認')
            e=a.verified(raw,url,now,'ikeda_playpark')
            if e:
                result.append(e)
    return result


def mall_workshop(soup,url,now):
    # Scoped to EXPOCITY detail pages. Explicit full date and on-site
    # child participation evidence are mandatory; do not infer from a sale.
    title_nodes=[h for h in soup.find_all('h1') if a.ACTIVITY.search(a.norm(h.get_text()))]
    if len(title_nodes)!=1:
        return []
    title=a.norm(title_nodes[0].get_text(' ',strip=True))
    if re.search(r'ポイント|クーポン|セール|抽選会|プレゼント',title):
        return []
    candidates=[table_fields(t) for t in soup.find_all('table')]
    # Some mall pages use definition lists with separate labels.
    candidates.append(a.fields_from(soup))
    selected=[]
    for f in candidates:
        d=f.get('日程') or f.get('date')
        time=f.get('時間') or f.get('time')
        venue=f.get('場所') or f.get('venue')
        if d and time and venue:
            selected.append((d,time,venue))
    if not selected or len(set(selected))!=1:
        return []
    d,time,venue=selected[0]
    match=re.fullmatch(r'(20\d{2})/(\d{1,2})/(\d{1,2})\(([月火水木金土日])\)\s*[〜～~]\s*(\d{1,2})/(\d{1,2})\(([月火水木金土日])\)',a.norm(d))
    if not match:
        return []
    try:
        day=date(*map(int,match.group(1,2,3)))
    except ValueError:
        return []
    if (day.month!=int(match[5]) or day.day!=int(match[6]) or a.WEEK[day.weekday()]!=match[4]
            or match[4]!=match[7] or not now.date()<=day<=now.date()+timedelta(days=120)):
        return []
    # Limit to text before the next heading, avoiding neighbouring events.
    # The event section may include child headings, so collect until a new event list.
    chunks=[]
    for node in title_nodes[0].next_elements:
        if getattr(node,'name',None) in ('h1','h2') and re.search(r'最新のイベント|イベント一覧|関連イベント',node.get_text()):
            break
        if isinstance(node,a.NavigableString) and title_nodes[0] not in node.parents and not any(p.name in ('script','style','footer','nav') for p in node.parents):
            chunks.append(str(node))
    body=a.norm(' '.join(chunks))
    age=re.search(r'就学前の子どもは保護者同伴|未就学児は保護者同伴|小学生以下は保護者同伴',body)
    if not age:
        return []
    if a.BLOCK.search(title+' '+body) or '当日分の参加券' not in body or re.search(r'事前予約|事前申込必須',body):
        return []
    ticket=re.search(r'チケット配布\s*[>＞]?\s*(\d{1,2}:\d{2})',body)
    times=a.slots(time)
    if not ticket or not times:
        return []
    raw=a.raw_event(title=title[:120],city='吹田市',venue=('ららぽーとEXPOCITY '+venue)[:100],age=age[0],
        price=None,start=str(day),end=str(day),schedule_type='selected',event_dates=[str(day)],time_slots=times,
        audience_type='family',reservation_type='none',booking_method='none',status='not_required',
        booking_note='当日参加券を'+ticket[1]+'から配布・詳細は公式',schedule_note='複数回制。各回と注意事項は公式で確認')
    e=a.verified(raw,url,now,'mall_workshop')
    return [e] if e else []


def parse(soup,url,now):
    if url==IKEDA:
        return ikeda_playpark(soup,url,now)
    if url.startswith('https://'+MALL+'/lalaport/expocity/event/'):
        return mall_workshop(soup,url,now)
    if url.startswith('https://'+EXPO+'/event/'):
        return public_expo(soup,url,now)
    return []
