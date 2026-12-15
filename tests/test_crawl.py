from datetime import date

from src.crawl import body_text, booking_status, detail_url, discover


def test_discover():
    assert discover('<a href="/event/78102/">a</a><a href="/event/78102/">b</a>') == ['https://www.expo70-park.jp/event/78102/']


def test_external():
    assert not detail_url('https://example.com/event/78102/')


def test_body():
    assert body_text('<nav>menu</nav><main>event</main>') == 'event'


def test_ended():
    assert booking_status({'status': 'upcoming', 'booking_end': '2026-12-06'}, date(2026, 12, 16)) == 'ended'


def test_open():
    assert booking_status({'status': 'upcoming', 'booking_start': '2026-12-01', 'booking_end': '2026-12-20'}, date(2026, 12, 16)) == 'open'


def test_full():
    assert booking_status({'status': 'full'}, date(2026, 12, 16)) == 'full'
