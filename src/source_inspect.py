"""Read-only discovery diagnostics; never approve a source or call AI."""
import json
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

from src.crawl import AGENT, fetch


def candidate_links(html, seed):
    links = {}
    for a in BeautifulSoup(html, 'lxml').select('a[href]'):
        url = urljoin(seed, a['href'].strip())
        p = urlsplit(url)
        if p.scheme == 'https' and p.netloc == urlsplit(seed).netloc and not p.query and not p.fragment:
            label = a.get_text(' ', strip=True)
            if not label:
                label = ' '.join(img.get('alt', '') for img in a.select('img[alt]')).strip()
            if label in ('詳細はこちら', '詳しくはこちら', '詳細', 'もっと見る', 'こちら'):
                # Event cards frequently use the same link caption. Use the
                # immediate surrounding card text, not the site-wide navbar.
                for parent in (a.parent, a.parent.parent):
                    context = parent.get_text(' ', strip=True)
                    if len(label) < len(context) <= 500:
                        label = context
                        break
            if p.path.lower().endswith('.pdf') and not any(word in label for word in ('子育て', 'イベント', '募集', '講座', '催し', '広報')):
                # Some municipal PDF links contain only a page number. The
                # adjacent heading helps rank the appropriate section.
                heading = a.find_previous(['h2', 'h3', 'h4', 'h5'])
                if heading:
                    label = heading.get_text(' ', strip=True) + ' ' + label
            if label and url != seed:
                links.setdefault(url, label[:250])
    return links


def inspect_sources(registry, ids):
    for source in registry:
        if source['id'] not in ids:
            continue
        seed = source['url']
        p = urlsplit(seed)
        try:
            r = requests.get(f'{p.scheme}://{p.netloc}/robots.txt', timeout=20,
                             headers={'User-Agent': AGENT}, allow_redirects=False)
            if r.status_code not in (200, 404):
                raise ValueError(f'robots HTTP {r.status_code}')
            robots = RobotFileParser()
            robots.parse(r.text.splitlines() if r.status_code == 200 else ['User-agent: *', 'Disallow:'])
            links = candidate_links(fetch(seed, robots), seed)
            print(json.dumps({'site': source['id'], 'links': links}, ensure_ascii=False, indent=2))
        except (ValueError, requests.RequestException) as exc:
            print(source['id'], str(exc))
