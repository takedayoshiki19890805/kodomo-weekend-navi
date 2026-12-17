"""Rank public detail links before spending extraction allowance."""
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup


def relevance(text):
    score = 0
    if re.search('親子|おやこ|子ども|こども|子供|キッズ|幼児|未就学|小学生|あかちゃん|赤ちゃん', text):
        score += 20
    if re.search('工作|づくり|作り|ワークショップ|体験|あそび|遊び|おはなし|えほん|絵本|クリスマス|くりすます|イルミ|ショー|フェスタ|祭り', text):
        score += 12
    if re.search('シニア|成人講座|古文書|審議会|研究協力|就労相談|利用規約|クーポン|ポイント還元|注意事項', text):
        score -= 35
    return score


def ranked_links(html, source, today, allowed):
    soup = BeautifulSoup(html, 'lxml')
    found = {}
    for a in soup.select('a[href]'):
        url = urljoin(source['url'], a['href'].strip())
        if not allowed(url, source):
            continue
        text = a.get_text(' ', strip=True)
        parent = a.parent.get_text(' ', strip=True)[:500]
        score = relevance(text)
        for day in range(1, 32):
            if abs(day-today.day) <= 4 and re.search(rf'(?<!\d){today.month}\s*[/月]\s*{day}(?!\d)', parent):
                score += 8
        if re.search('親子|子ども|こども|工作|体験|クリスマス|イルミ|ショー', text):
            score += 5
        if re.search('クーポン|ポイント還元|休館|注意事項', text):
            score -= 20
        found[url] = max(score, found.get(url, -100))
    return sorted(found, key=lambda u: -found[u])


def save_attempt(db, url, body):
    db.execute('CREATE TABLE IF NOT EXISTS page_attempts(url TEXT PRIMARY KEY, body TEXT NOT NULL)')
    with db:
        db.execute('INSERT OR REPLACE INTO page_attempts VALUES (?,?)', (url, body))
