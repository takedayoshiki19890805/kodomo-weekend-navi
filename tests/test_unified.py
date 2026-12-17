from src.budget import Budget
from src.discovery import save_attempt
from src.navi import connect
from src.unified import cached_candidates, run_cached


def test_cached_queue(tmp_path):
    with connect(tmp_path / 'test.db') as db:
        save_attempt(db, 'https://example.org/a', 'event text')
        report = {'sites': [{'site': 'a', 'links': [{'url': 'https://example.org/a', 'score': 20}], 'pages': [{'url': 'https://example.org/a', 'status': 'saved'}]}]}
        rows = cached_candidates(db, report)
        assert len(rows) == 1
        assert rows[0]['score'] == 20
        budget = Budget(db, '2026-12', 1)
        assert run_cached(db, rows, 'unused', 'model', budget, 1)[0]['status'] == 'budget_skipped'
        assert budget.reserved == 0
