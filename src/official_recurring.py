"""Official layouts for multi-day family activities and relative registration.

Never copy past event records into the verified set. Every date, relative
rule, venue and eligibility comes from the current official response.
"""
import re
from datetime import timedelta
from urllib.parse import urlsplit

from src import official_adapter as a
from src.official_extra import published_year
from src.official_monthly import publication_dates, unique_heading


def mall_family(soup,url,now):
    title=unique_heading(soup)
    if not a.ACTIVITY.search(title):
        return []
    node=next((h for h in soup.find_all('h1') if a.norm(h.get_text(' ',strip=True))==title),None)
    if not node:
        return []
    # The labelled detail block is bounded by the next labelled field.
    # A main event may contain both free and paid sub-activities.
    parts=[]
    for x in node.next_elements:
        if getattr(x,'name',None) in ('h1','h2') and re.search(r'関連イベント|イベント一覧|基本情報',x.get_text()):
            break
        if isinstance(x,a.NavigableString) and node not in x.parents and not any(p.name in ('nav','footer','script','style') for p in x.parents):
            parts.append(str(x))
    body=a.norm(' '.join(parts))
    if a.BLOCK.search(title+' '+body):
        return []
    def field(label):
        m=re.search(r'〖'+label+r'〗\s*(.*?)(?=〖[^〗]+〗|$)',body)
        return m[1].strip() if m else ''
    period=field('開催期間')
    venue=field('実施場所')
    age=field('対象')
    if not venue or len(venue)>100 or (not a.CHILD.search(age) and 'お子様' not in age) or len(age)>100:
        return []
    found=a.dates(period)
    if len(found)!=2 or not all(m['w'] for _,m in found):
        return []
    start,end=found[0][0],found[1][0]
    if not re.fullmatch(r'\s*[〜～~]\s*',period[found[0][1].end():found[1][1].start()]):
        return []
    if start>end or (end-start).days>7 or end<now.date() or start>now.date()+timedelta(days=120):
        return []
    if re.search(r'休館|休止|除く|休み|指定日|一部日程',period):
        return []
    if not re.search(r'参加無料|参加費無料|無料で参加',body) or not re.search(r'当日配布整理券|当日整理券|当日受付',body):
        return []
    if re.search(r'事前(?:予約|申込|申し込)|要予約',body):
        return []
    # Mixed sub-events: show only verified fee information, not an
    # unconditional free or guaranteed reservation claim.
    note='当日整理券・企画別の参加条件は公式で確認'
    raw=a.raw_event(title=title[:120],city='箕面市',venue=('みのおキューズモール '+venue)[:100],
                    age=age,price='無料企画あり・企画別条件あり',start=str(start),end=str(end),
                    event_dates=[str(start+timedelta(days=d)) for d in range((end-start).days+1)],
                    schedule_type='selected',audience_type='family',reservation_type='none',
                    booking_method='first_come',status='not_required',booking_note=note)
    event=a.verified(raw,url,now,'mall_family')
    return [event] if event else []


def relative_events(soup,url,now):
    title=unique_heading(soup)
    fields=a.fields_from(soup)
    rules=fields.get('booking','')
    rule=re.search(r'各開催日の(\d{1,2})週間前の(\d{1,2})時から申込み開始',rules)
    if not rule or not a.ACTIVITY.search(title) or not all(fields.get(k) for k in ('date','age','venue')):
        return []
    if not a.CHILD.search(fields['age']) or re.search(r'成人|大人のみ|保護者のみ|中学生以上|高校生以上|託児|一時保育',fields['age']):
        return []
    if a.BLOCK.search(title+' '+a.norm((soup.find('main') or soup).get_text(' ',strip=True))):
        return []
    # Dated publication and weekdays independently identify the listed dates.
    found=publication_dates(fields['date'],published_year(soup))
    if len(found)<2 or not all(m['w'] for _,m in found) or not 1<=int(rule[1])<=12 or not 0<=int(rule[2])<=23:
        return []
    if len({d for d,_ in found})!=len(found):
        return []
    result=[]
    for event_day,_ in found:
        if not now.date()<=event_day<=now.date()+timedelta(days=120):
            continue
        raw=a.raw_event(title=title[:120],city=a.CITIES[urlsplit(url).netloc],
                        venue=fields['venue'][:100],age=fields['age'][:100],price=fields.get('price'),
                        start=str(event_day),end=str(event_day),event_dates=[str(event_day)],schedule_type='selected',
                        time_slots=a.slots(fields.get('time','')),audience_type='children',
                        reservation_type='advance',booking_start=str(event_day-timedelta(weeks=int(rule[1]))),
                        booking_start_time=f'{int(rule[2]):02}:00',booking_method='first_come' if '先着' in rules else 'unknown',
                        status='unknown',booking_note='受付開始後の空き状況・対象回は公式で確認')
        event=a.verified(raw,url,now,'recurring_relative')
        if event:
            result.append(event)
    return result


def toyono_ticket(soup,url,now):
    # On this official hall site a free invitation quota and general ticket
    # sales coexist. A sold-out free quota is not a sold-out performance.
    title=unique_heading(soup)
    if not re.search(r'コンサート',title):
        return []
    node=next((h for h in soup.find_all('h1') if a.norm(h.get_text(' ',strip=True))==title),None)
    if node is None:
        return []
    body=a.section_text(node)
    # Only the narrowly identified free-invitation closure may be removed
    # from the cancellation/closure check; any other closure blocks delivery.
    closed=re.search(r'18歳以下の方の無料招待枠は定員に達しました',body)
    if not closed or not re.search(r'チケット発売中(?!止)',body) or not re.search(r'サンタ|親子|子ども向け|こども向け',body):
        return []
    if a.BLOCK.search(body.replace(closed[0],'')) or a.BLOCK.search(title):
        return []
    when=re.search(r'日時\s*[=:]\s*(.*?)(?=場所\s*[=:])',body)
    where=re.search(r'場所\s*[=:]\s*(ユーベルホール)',body)
    if not when or not where:
        return []
    found=a.dates(when[1])
    title_dates=a.dates(title)
    if len(found)!=1 or len(title_dates)!=1 or found[0][0]!=title_dates[0][0] or not found[0][1]['w']:
        return []
    day=found[0][0]
    if not now.date()<=day<=now.date()+timedelta(days=120):
        return []
    time=re.search(r'(\d{1,2}:\d{2})\s*開演',when[1])
    valid=a.clock_parts(time[1]) if time else []
    raw=a.raw_event(title=title[:120],city='豊能町',venue=where[1],age='子ども向け企画あり・入場条件は公式確認',
                    price='有料券・無料招待枠終了',start=str(day),end=str(day),
                    event_dates=[str(day)],schedule_type='selected',audience_type='family',
                    time_slots=[{'start':valid[0],'end':None}] if valid else [],
                    reservation_type='ticket',booking_method='unknown',status='open',
                    booking_note='無料招待枠満了・有料券の空席は公式で確認')
    event=a.verified(raw,url,now,'public_ticket')
    return [event] if event else []


def parse(soup,url,now):
    if urlsplit(url).netloc=='www.town.toyono.osaka.jp' and urlsplit(url).path.startswith('/jubel-hall/event/'):
        return toyono_ticket(soup,url,now)
    if urlsplit(url).netloc=='qs-mall.jp':
        return mall_family(soup,url,now)
    if urlsplit(url).netloc=='www.city.toyonaka.osaka.jp':
        return relative_events(soup,url,now)
    return []
