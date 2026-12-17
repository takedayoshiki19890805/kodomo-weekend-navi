"""Offline evaluation of previously saved search results; no paid requests."""
import argparse
import json
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from src.dynamic_search import merge_candidates
from src.integrated import source_for
from src.multi_crawl import sources
from src.pipeline import ROOT
from src.v1 import dynamic_registry, registry_for_pilot


def evaluate(snapshot, registry):
    reports = snapshot.get('search', [])
    candidates = merge_candidates(reports)
    active = dynamic_registry(candidates, registry_for_pilot(registry, True), True)
    rows = snapshot.get('extraction', [])
    return {'queries': len(reports), 'tool_calls': sum(r.get('tool_calls', 0) for r in reports),
            'unique_candidates': len(candidates), 'outcomes': dict(Counter(r['status'] for r in rows)),
            'query_results': [{'query': r['query'], 'candidates': len(r.get('candidates', [])), 'usage': r.get('usage', {})} for r in reports],
            'review_domains': dict(Counter(urlsplit(c['url']).netloc for c in candidates if not source_for(c['url'], active)))}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--folder', type=Path, default=ROOT / 'data/pilot')
    args = p.parse_args()
    result = evaluate(json.loads((args.folder / 'v1-preview.json').read_text()), sources())
    (args.folder / 'dynamic-audit.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
