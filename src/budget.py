"""Persistent conservative request allowances, not provider billing totals."""


class Budget:
    def __init__(self, db, month, limit=800):
        self.db, self.month, self.limit = db, month, limit
        db.execute('CREATE TABLE IF NOT EXISTS budget_reservations(month TEXT, kind TEXT, yen INTEGER)')
        db.commit()

    @property
    def reserved(self):
        return self.db.execute('SELECT COALESCE(SUM(yen),0) FROM budget_reservations WHERE month=?',
                               (self.month,)).fetchone()[0]

    def reserve(self, kind, yen):
        if yen <= 0:
            raise ValueError('Allowance must be positive')
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.reserved + yen > self.limit:
                return False
            self.db.execute('INSERT INTO budget_reservations VALUES (?,?,?)', (self.month, kind, yen))
        return True
