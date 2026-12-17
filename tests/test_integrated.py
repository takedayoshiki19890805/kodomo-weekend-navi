from src.integrated import page_text, source_for


def test_approval_is_exact():
    url = 'https://example.org/event.pdf'
    source = {'url': 'https://example.org/', 'approved': True, 'detail_pattern': '',
              'approved_urls': [url]}
    assert source_for(url, [source]) == source
    assert source_for(url + '?other=1', [source]) is None
    assert source_for(url, [{**source, 'approved': False}]) is None


def test_html_text():
    assert 'イベント' in page_text('<html><body>イベント</body></html>'.encode(), 'https://example.org/')
