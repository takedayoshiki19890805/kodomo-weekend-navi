"""Shared cache identity, preserving successful legacy cache entries."""
import hashlib

from src.efficiency import compact_text
from src.structure import VERSION


def fingerprint(body, model):
    return hashlib.sha256((model + '\n' + VERSION + '\n' + compact_text(body)).encode()).hexdigest()


def matches(db, url, body, model):
    previous = db.execute('SELECT digest FROM extracted WHERE url=?', (url,)).fetchone()
    return bool(previous and previous[0] == fingerprint(body, model))
