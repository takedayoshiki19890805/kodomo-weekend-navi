"""Discover licensed Osaka event CSV resources without paid API calls."""
import argparse
import csv
import io
import json
from urllib.parse import urlsplit

import requests

from src.pipeline import ROOT

CATALOG = 'https://data.bodik.jp/dataset/270008_event'
API = 'https://data.bodik.jp/api/3/action/package_show'


def resources(payload):
    data = payload['result']
    if not payload.get('success') or data['name'] != '270008_event' or data.get('license_id') != 'cc-by-40-intl':
        raise ValueError('Dataset identity or license not verified')
    return [r['url'] for r in data['resources'] if r.get('format', '').upper() == 'CSV'
            and urlsplit(r['url']).scheme == 'https' and urlsplit(r['url']).netloc == 'data.bodik.jp']


def read_csv(content):
    try:
        body = content.decode('utf-8-sig')
    except UnicodeDecodeError:
        body = content.decode('cp932')
    reader = csv.DictReader(io.StringIO(body))
    rows = list(reader)
    return reader.fieldnames, rows


def inspect_csv(content):
    columns, rows = read_csv(content)
    return {'columns': columns, 'row_count': len(rows), 'sample': rows[:3]}


def get(url, **kwargs):
    with requests.get(url, timeout=30, allow_redirects=False, stream=True, **kwargs) as response:
        if response.status_code != 200:
            raise ValueError(f'HTTP {response.status_code}')
        content = bytearray()
        for part in response.iter_content(65536):
            content.extend(part)
            if len(content) > 10_000_000:
                raise ValueError('Resource too large')
        return bytes(content)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inspect', action='store_true', required=True)
    parser.parse_args()
    urls = resources(json.loads(get(API, params={'id': '270008_event'})))
    if not urls:
        raise ValueError('No supported CSV resource')
    report = {'source': CATALOG, 'license': 'CC BY 4.0', 'resources': []}
    for url in urls:
        report['resources'].append({'url': url, **inspect_csv(get(url))})
    folder = ROOT / 'data/pilot'
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / 'open-data-inspection.json'
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(target)


if __name__ == '__main__':
    main()
