"""Recent search yield, used only as a tie breaker for regional coverage."""
import json
from datetime import date, timedelta


def scores(path, today):
    if not path.exists():
        return {}
    totals = {}
    for line in path.read_text().splitlines():
        try:
            row = json.loads(line)
            day = date.fromisoformat(row['date'])
            city = row['query'].split()[0]
            if not today - timedelta(days=90) <= day < today:
                continue
            count = max(0, int(row['verified_events']))
            calls = max(1, int(row.get('tool_calls', 1)))
        except (ValueError, KeyError, TypeError, IndexError):
            continue
        hits, cost = totals.get(city, (0, 0))
        totals[city] = hits + count, cost + calls
    return {city: hits / cost for city, (hits, cost) in totals.items()}
