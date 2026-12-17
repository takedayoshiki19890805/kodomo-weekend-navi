from datetime import date

from src.budget import Budget
from src.navi import connect
from src.quality_v109 import clean_events, gap_query
from src.unified import run_cached


def test_booking_and_duplicate():
    e = {'title':'親子講座','city':'高槻市','start':'2026-12-17','end':'2026-12-17','booking_start':'2026-12-01','booking_end':'2026-12-01','booking_note':'令和8年12月1日（火曜日）午前0時から12月5日（土曜日）午後11時59分','venue':'図書館','source_url':'https://example.org/a'}
    result = clean_events([e, {**e,'venue':'市立図書館','source_url':'https://example.org/b'}])
    assert len(result) == 1
    assert result[0]['booking_end'] == '2026-12-05'
    assert len(result[0]['source_urls']) == 2
    assert clean_events([{**e,'reservation_type':'none'}])[0]['booking_end'] is None


def test_gap():
    seen = set()
    for _ in range(6):
        seen.add(gap_query(date(2026,12,17), [], seen))
    assert len(seen) == 6
    assert sum('予約受付開始' in q for q in seen) == 1


def test_split(tmp_path, monkeypatch):
    calls = []
    def fake(body, key, model):
        calls.append(body)
        if 'SOURCE 1' in body:
            raise ValueError('incomplete')
        return [], {'total_tokens': 1}
    monkeypatch.setattr('src.unified.extract_page', fake)
    with connect(tmp_path/'db') as db:
        rows = [{'url':f'https://example.org/{i}','body':'test','site':'a','score':1} for i in range(2)]
        out = run_cached(db, rows, 'key','model',Budget(db,'2026-12',100),3)
        assert len(calls) == 3
        assert all(x['status'] == 'extracted' for x in out)
