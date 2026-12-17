"""Offline source review inventory; no implicit approval or paid requests."""
import json
from pathlib import Path

from src.multi_crawl import sources
from src.pipeline import ROOT


def inventory(registry, candidates):
    return {'sources': registry, 'candidates': candidates,
            'approved_count': sum(bool(s.get('approved')) for s in registry)}


def main():
    folder = ROOT / 'data/pilot'
    folder.mkdir(parents=True, exist_ok=True)
    candidate_file = folder / 'dynamic-candidates.json'
    candidates = json.loads(candidate_file.read_text()) if candidate_file.exists() else []
    result = inventory(sources(), candidates)
    target = Path(folder / 'source-review.json')
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2))
    print(target)


if __name__ == '__main__':
    main()
