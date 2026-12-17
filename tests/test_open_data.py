import pytest

from src.open_data import inspect_csv, resources


def test_csv_inspection():
    result = inspect_csv('名称,開催日\n工作,2026-12-19\n'.encode('utf-8-sig'))
    assert result['row_count'] == 1
    assert result['sample'][0]['名称'] == '工作'


def test_resource_license():
    payload = {'success': True, 'result': {'name': '270008_event', 'license_id': 'cc-by-40-intl', 'resources': [{'format': 'CSV', 'url': 'https://data.bodik.jp/example.csv'}]}}
    assert len(resources(payload)) == 1
    payload['result']['license_id'] = 'unknown'
    with pytest.raises(ValueError):
        resources(payload)
