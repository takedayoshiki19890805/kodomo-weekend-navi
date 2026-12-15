"""Synthetic events for device testing, never real listings."""
from datetime import timedelta


def demo_events(today):
    monday = today - timedelta(days=today.weekday())
    saturday = monday + timedelta(days=5)
    next_monday = monday + timedelta(days=7)
    events = []
    for i, title in enumerate(('親子工作', '鉄道模型体験', '科学あそび', '自然観察')):
        events.append({'title': '【架空】' + title, 'start': max(today, saturday).isoformat(), 'city': '吹田市', 'venue': 'テスト会場', 'age': '3歳〜小学生', 'price': '無料' if i % 2 == 0 else '500円', 'status': 'not_required', 'source_url': 'https://example.com/'})
    for i, title in enumerate(('科学教室', 'パン作り', '陶芸体験')):
        events.append({'title': '【架空】' + title, 'start': (next_monday + timedelta(days=14)).isoformat(), 'booking_start': (next_monday + timedelta(days=i)).isoformat(), 'city': '茨木市', 'age': '5歳以上', 'price': '500円', 'status': 'upcoming', 'source_url': 'https://example.com/'})
    for i, title in enumerate(('自然教室', '親子音楽会', 'プログラミング')):
        events.append({'title': '【架空】' + title, 'start': (next_monday + timedelta(days=14)).isoformat(), 'booking_end': (next_monday + timedelta(days=i)).isoformat(), 'city': '豊中市', 'age': '小学生', 'price': '無料', 'status': 'open', 'source_url': 'https://example.com/'})
    events.append({'title': '【架空】締切間近の工作', 'start': (next_monday + timedelta(days=14)).isoformat(), 'booking_end': today.isoformat(), 'status': 'open', 'source_url': 'https://example.com/'})
    return events
