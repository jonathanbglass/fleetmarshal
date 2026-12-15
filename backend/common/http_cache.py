"""HTTP cache helpers for tenant-scoped GET responses.

Stable reads send ETag + Cache-Control: private, no-store and honor
If-None-Match with 304. The SPA (not the browser HTTP cache) owns
revalidation: a stored 304 with an empty body used to blank the
compliance table after a remount. Job polls, scan-status, and secrets
stay no-store without ETag. Keys always include tenant (and connection)
data in the hashed body or generation tuple so two tenants never share
an ETag.
"""
from __future__ import annotations

import hashlib
import json
import time

import boto3

from common.encoders import decimal_default
from common.logger import get_logger

log = get_logger(__name__)

CORS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}

CACHEABLE_CONTROL = 'private, no-store'
NO_STORE_CONTROL = 'no-store'

# Strip these from GET /connections so list payloads stay small and ETags
# do not thrash when the org-tree / asset read-through cache is rewritten.
CONNECTION_LIST_OMIT = frozenset({
    'cachedOrgTree',
    'cachedOrgTreeAt',
    'cachedAssetSummary',
    'cachedAssetSummaryAt',
    'cachedAssetSummaryScan',
})

ASSET_CACHE_TTL_SECONDS = 60
ASSET_UNAVAILABLE_TTL_SECONDS = 15


def _ddb():
    return boto3.resource('dynamodb')


def request_header(event, name):
    """Case-insensitive header lookup (API Gateway lowercases some names)."""
    target = (name or '').lower()
    headers = event.get('headers') or {}
    for key, value in headers.items():
        if key and key.lower() == target:
            return value
    multi = event.get('multiValueHeaders') or {}
    for key, value in multi.items():
        if key and key.lower() == target:
            if isinstance(value, (list, tuple)):
                return value[0] if value else None
            return value
    return None


def etag_for(value):
    raw = json.dumps(value, default=decimal_default, sort_keys=True, separators=(',', ':'))
    digest = hashlib.sha256(raw.encode('utf-8')).hexdigest()[:32]
    return f'"{digest}"'


def _normalize_etag_token(token):
    token = (token or '').strip()
    if token.startswith('W/'):
        token = token[2:].strip()
    return token


def etag_matches(event, etag):
    inm = request_header(event, 'If-None-Match')
    if not inm:
        return False
    if inm.strip() == '*':
        return True
    wanted = _normalize_etag_token(etag)
    for part in inm.split(','):
        if _normalize_etag_token(part) == wanted:
            return True
    return False


def cache_headers(cache_control, etag=None):
    headers = {
        **CORS,
        'Cache-Control': cache_control,
        'Access-Control-Expose-Headers': 'ETag, Cache-Control',
        'Vary': 'Authorization',
    }
    if etag:
        headers['ETag'] = etag
    return headers


def not_modified(etag):
    return {
        'statusCode': 304,
        'headers': cache_headers(CACHEABLE_CONTROL, etag),
        'body': '',
    }


def cacheable_json(event, body, etag=None):
    """200 JSON with ETag, or 304 when If-None-Match matches."""
    tag = etag or etag_for(body)
    if etag_matches(event, tag):
        return not_modified(tag)
    return {
        'statusCode': 200,
        'headers': cache_headers(CACHEABLE_CONTROL, tag),
        'body': json.dumps(body, default=decimal_default),
    }


def no_store_json(body, status=200):
    return {
        'statusCode': status,
        'headers': cache_headers(NO_STORE_CONTROL),
        'body': json.dumps(body, default=decimal_default),
    }


def public_connection(item):
    if not item:
        return item
    return {k: v for k, v in item.items() if k not in CONNECTION_LIST_OMIT}


def invalidate_connection_read_cache(connection_id, table_name=None):
    """Drop asset-summary read-through fields after scan/remediate/revert.

    Org tree is rebuilt by scan_worker (cachedOrgTree); do not REMOVE it here.
    """
    if not connection_id:
        return
    import os
    name = table_name or os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
    try:
        _ddb().Table(name).update_item(
            Key={'id': connection_id},
            UpdateExpression=(
                'REMOVE cachedAssetSummary, cachedAssetSummaryAt, cachedAssetSummaryScan'
            ),
        )
    except Exception as exc:
        log.info(
            'read-through cache invalidate skipped',
            connectionId=connection_id,
            error=str(exc),
        )


def maybe_invalidate_after_http(result, connection_id):
    code = (result or {}).get('statusCode')
    if code in (200, 201):
        invalidate_connection_read_cache(connection_id)


def asset_cache_fresh(conn, payload):
    """True if connection-scoped asset summary cache is still valid."""
    if not conn or not payload:
        return False
    cached_at = int(conn.get('cachedAssetSummaryAt') or 0)
    if cached_at <= 0:
        return False
    gen = str(conn.get('lastScan') or '')
    cached_gen = str(conn.get('cachedAssetSummaryScan') or '')
    if gen != cached_gen:
        return False
    ttl = ASSET_UNAVAILABLE_TTL_SECONDS if not payload.get('available') else ASSET_CACHE_TTL_SECONDS
    return (time.time() - cached_at) < ttl


def write_asset_summary_cache(connection_id, payload, last_scan, table_name=None):
    import os
    name = table_name or os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
    try:
        _ddb().Table(name).update_item(
            Key={'id': connection_id},
            UpdateExpression=(
                'SET cachedAssetSummary = :s, cachedAssetSummaryAt = :ts, '
                'cachedAssetSummaryScan = :g'
            ),
            ExpressionAttributeValues={
                ':s': json.loads(json.dumps(payload, default=decimal_default)),
                ':ts': int(time.time()),
                ':g': str(last_scan or ''),
            },
        )
    except Exception as exc:
        log.info(
            'asset summary cache write skipped',
            connectionId=connection_id,
            error=str(exc),
        )
