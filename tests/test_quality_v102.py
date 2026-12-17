from datetime import date

from src.live import verified_events
from src.quality import correct, relevant
from src.schedule import actual_dates


def test_closure():
    e = correct({'title':'上映', 'start':'2026-08-29','end':'2027-02-28','schedule_type':'weekly','weekdays':[5,6], 'field_evidence':{'status':'11月16日（月）〜2027年1月8日（金）の期間は、超時空シアターを休演いたします。'}})
    assert not actual_dates(e,date(2026,12,19),date(2026,12,20))
    assert actual_dates(e,date(2027,1,9),date(2027,1,10))


def test_partial():
    errors=[]
    assert len(verified_events([{'title':'工作','evidence':'工作'}, {'title':'bad','evidence':'missing'}], '工作', 'https://example.com', partial=True, errors=errors)) == 1
    assert errors


def test_title_and_coupon():
    assert correct({'title':'こけ玉','parent_title':'工作','display_title':'工作'})['display_title']=='こけ玉'
    assert not relevant({'title':'PayPayポイント最大5%クーポン'})
