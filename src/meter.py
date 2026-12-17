"""Pilot cost ledger. Historical reservations remain intact."""
import math


def estimate(usage, tools=0):
    i = usage['input_tokens']
    o = usage['output_tokens']
    c = usage.get('input_tokens_details', {}).get('cached_tokens', 0)
    if not 0 <= c <= i or min(i, o, tools) < 0:
        raise ValueError('Invalid usage')
    return 155 * ((i-c)*0.75/1e6 + c*0.075/1e6 + o*4.5/1e6 + tools*0.01)


class Meter:
    def __init__(self, db, month, limit, baseline=None):
        self.db, self.month, self.limit = db, month, limit
        self.ticket = None
        db.execute('CREATE TABLE IF NOT EXISTS meter_base(month TEXT PRIMARY KEY, yen REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS meter_calls(month TEXT, kind TEXT, yen REAL)')
        if baseline is not None:
            if not math.isfinite(baseline) or not 0 <= baseline <= limit:
                raise ValueError('Invalid baseline')
            db.execute('INSERT OR IGNORE INTO meter_base VALUES (?,?)', (month, baseline))
        # A new month with no historical reservations starts at zero.
        if baseline is None:
            historical = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='budget_reservations'").fetchone()
            if not historical or not db.execute('SELECT 1 FROM budget_reservations WHERE month=? LIMIT 1', (month,)).fetchone():
                db.execute('INSERT OR IGNORE INTO meter_base VALUES (?,0)', (month,))
        db.commit()

    @property
    def reserved(self):
        base = self.db.execute('SELECT yen FROM meter_base WHERE month=?', (self.month,)).fetchone()
        return round((base[0] if base else self.limit) + self.db.execute('SELECT COALESCE(SUM(yen),0) FROM meter_calls WHERE month=?', (self.month,)).fetchone()[0], 3)

    def reserve(self, kind, yen):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.reserved + yen > self.limit:
                return False
            self.ticket = self.db.execute('INSERT INTO meter_calls VALUES (?,?,?)', (self.month, kind, yen)).lastrowid
        return True

    def settle(self, usage, tools=0):
        if self.ticket is not None:
            with self.db:
                self.db.execute('UPDATE meter_calls SET yen=? WHERE rowid=?', (estimate(usage, tools), self.ticket))
            self.ticket = None
