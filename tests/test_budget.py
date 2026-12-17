import sqlite3

from src.budget import Budget


def test_persistent_allowance():
    db = sqlite3.connect(':memory:')
    budget = Budget(db, '2026-12', 40)
    assert budget.reserve('search', 30)
    assert budget.reserve('extract', 10)
    assert not Budget(db, '2026-12', 40).reserve('extract', 10)
    assert Budget(db, '2027-01', 40).reserved == 0
