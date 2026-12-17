"""Inspect recorded usage without resetting conservative reservations."""
import argparse
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from src.budget import Budget
from src.meter import Meter
from src.navi import connect
from src.pipeline import ROOT


def report(db, month):
    budget = Budget(db, month)
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = {'month': month, 'reserved_yen': budget.reserved, 'actual_billed_yen': None}
    if 'meter_base' in tables and 'meter_calls' in tables:
        meter = Meter(db, month, 800)
        result['reserved_yen'] = meter.reserved
        result['estimated_only'] = True
        result['metered_by_kind'] = {kind: {'calls': calls, 'estimated_yen': round(yen, 3)}
                                     for kind, calls, yen in db.execute('SELECT kind, COUNT(*), SUM(yen) FROM meter_calls WHERE month=? GROUP BY kind', (month,))}
    if 'multi_usage' in tables:
        calls, tokens = db.execute('SELECT COUNT(*), COALESCE(SUM(tokens),0) FROM multi_usage WHERE month=?', (month,)).fetchone()
        result.update(extraction_calls=calls, extraction_total_tokens=tokens)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--month', default=datetime.now(ZoneInfo('Asia/Tokyo')).strftime('%Y-%m'))
    args = p.parse_args()
    with connect(ROOT / 'data/pilot/crawl.sqlite3') as db:
        print(json.dumps(report(db, args.month), indent=2))


if __name__ == '__main__':
    main()
