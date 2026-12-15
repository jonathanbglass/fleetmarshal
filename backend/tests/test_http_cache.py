"""Tests for common.http_cache — ETag / 304 / read-through helpers."""
import json
import time
from moto import mock_aws

from tests.conftest import seed_connection
from common.http_cache import (
    asset_cache_fresh,
    cacheable_json,
    etag_for,
    etag_matches,
    invalidate_connection_read_cache,
    no_store_json,
    public_connection,
    request_header,
    write_asset_summary_cache,
)


def test_etag_is_stable_and_tenant_sensitive():
    a = etag_for({'tenantId': 't-1', 'n': 1})
    b = etag_for({'n': 1, 'tenantId': 't-1'})
    c = etag_for({'tenantId': 't-2', 'n': 1})
    assert a == b
    assert a != c
    assert a.startswith('"') and a.endswith('"')


def test_if_none_match_304_and_weak_prefix():
    body = {'tenantId': 't-1', 'ok': True}
    tag = etag_for(body)
    event = {'headers': {'If-None-Match': tag}}
    resp = cacheable_json(event, body)
    assert resp['statusCode'] == 304
    assert resp['body'] == ''
    assert resp['headers']['ETag'] == tag
    assert resp['headers']['Cache-Control'] == 'private, no-store'
    assert 'ETag' in resp['headers']['Access-Control-Expose-Headers']

    weak = {'headers': {'if-none-match': f'W/{tag}'}}
    assert cacheable_json(weak, body)['statusCode'] == 304

    miss = {'headers': {'If-None-Match': '"deadbeef"'}}
    hit = cacheable_json(miss, body)
    assert hit['statusCode'] == 200
    assert json.loads(hit['body']) == body


def test_etag_matches_comma_list_and_star():
    tag = etag_for({'a': 1})
    assert etag_matches({'headers': {'If-None-Match': f'"other", {tag}'}}, tag)
    assert etag_matches({'headers': {'If-None-Match': '*'}}, tag)
    assert not etag_matches({'headers': {}}, tag)


def test_request_header_case_and_multivalue():
    event = {
        'headers': {'if-none-match': '"abc"'},
        'multiValueHeaders': {'X-Foo': ['one', 'two']},
    }
    assert request_header(event, 'If-None-Match') == '"abc"'
    assert request_header(event, 'x-foo') == 'one'


def test_no_store_json_never_etags():
    resp = no_store_json({'status': 'running'})
    assert resp['statusCode'] == 200
    assert resp['headers']['Cache-Control'] == 'no-store'
    assert 'ETag' not in resp['headers']


def test_public_connection_strips_read_through_blobs():
    item = {
        'id': 'c1',
        'tenantId': 't-1',
        'name': 'Org',
        'cachedOrgTree': {'structure': []},
        'cachedOrgTreeAt': 1,
        'cachedAssetSummary': {'available': True},
        'cachedAssetSummaryAt': 2,
        'cachedAssetSummaryScan': '9',
        'complianceScore': 80,
    }
    out = public_connection(item)
    assert out['id'] == 'c1'
    assert out['complianceScore'] == 80
    assert 'cachedOrgTree' not in out
    assert 'cachedAssetSummary' not in out


def test_generation_etag_override_skips_body_hash():
    body = {'details': ['huge']}
    gen = etag_for({'connectionId': 'c1', 'lastScan': 42})
    event = {'headers': {'If-None-Match': gen}}
    resp = cacheable_json(event, body, etag=gen)
    assert resp['statusCode'] == 304


@mock_aws
def test_asset_summary_read_through_roundtrip(aws_mock):
    seed_connection(aws_mock, lastScan=100)
    payload = {'available': True, 'totalResources': 3, 'tenantId': 't-123'}
    write_asset_summary_cache(
        'conn-1', payload, 100, table_name='fleetmarshal-connections-test',
    )
    conn = aws_mock.Table('fleetmarshal-connections-test').get_item(
        Key={'id': 'conn-1'},
    )['Item']
    assert conn['cachedAssetSummary']['totalResources'] == 3
    assert asset_cache_fresh(conn, conn['cachedAssetSummary']) is True

    conn['lastScan'] = 200
    assert asset_cache_fresh(conn, conn['cachedAssetSummary']) is False

    invalidate_connection_read_cache('conn-1', table_name='fleetmarshal-connections-test')
    after = aws_mock.Table('fleetmarshal-connections-test').get_item(
        Key={'id': 'conn-1'},
    )['Item']
    assert 'cachedAssetSummary' not in after
    assert after.get('cachedOrgTree') is None or 'cachedOrgTree' not in after


def test_asset_cache_unavailable_uses_short_ttl():
    conn = {
        'lastScan': 1,
        'cachedAssetSummaryScan': '1',
        'cachedAssetSummaryAt': int(time.time()) - 20,
    }
    payload = {'available': False}
    assert asset_cache_fresh(conn, payload) is False
    conn['cachedAssetSummaryAt'] = int(time.time())
    assert asset_cache_fresh(conn, payload) is True
