"""
Original-state inventory for connected AWS Organizations.

Captures org topology + policy inventory (and optional control observations)
so FleetMarshal can later restore or show what changed. Distinct from:
- approved settings (desired posture)
- scan finding strings (lossy compliance verdicts)
- remediation snapshots (sparse, TTL'd pre-fix only)
- cachedOrgTree (UX cache, overwritten)
"""
import json
import os
import time
from decimal import Decimal

import boto3
from botocore.exceptions import ClientError

from common.encoders import decimal_default
from common.utils import get_user_tenant

dynamodb = boto3.resource('dynamodb')

CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
INVENTORY_TABLE = os.environ.get(
    'INVENTORY_TABLE',
    'fleetmarshal-org-state-inventory-dev',
)
IS_OFFLINE = os.environ.get('IS_OFFLINE', '').lower() in ('1', 'true', 'yes')

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}


def _inventory_table():
    return dynamodb.Table(INVENTORY_TABLE)


def _connections_table():
    return dynamodb.Table(CONNECTIONS_TABLE)


def _to_ddb(obj):
    return json.loads(json.dumps(obj, default=decimal_default), parse_float=Decimal)


def _count_accounts(structure):
    n = 0
    for node in structure or []:
        ntype = node.get('type')
        if ntype == 'ACCOUNT':
            n += 1
        children = node.get('children') or []
        if children:
            n += _count_accounts(children)
    return n


def _offline_snapshot(conn, captured_at):
    return {
        'organizationId': conn.get('orgId') or 'o-offline',
        'awsOrgId': conn.get('orgId') or 'o-offline',
        'managementAccountId': '000000000000',
        'structure': [
            {
                'id': 'r-offline',
                'name': 'Root',
                'type': 'ROOT',
                'children': [
                    {
                        'id': '111111111111',
                        'name': conn.get('name') or 'Offline Account',
                        'email': 'offline@example.com',
                        'status': 'ACTIVE',
                        'type': 'ACCOUNT',
                    }
                ],
            }
        ],
        'policies': [],
        'attachments': [],
        'capturedAt': captured_at,
        'connectionId': conn.get('id'),
        'adoptionIamEnabled': False,
    }


def _discover_snapshot(conn):
    """Live org tree + policy inventory. Reuses adoption discover helpers."""
    if IS_OFFLINE:
        return _offline_snapshot(conn, int(time.time()))
    from adoption import _discover_connection
    snap = _discover_connection(conn)
    if not snap:
        raise ValueError('Failed to discover organization state')
    return snap


def control_states_from_scan_results(results):
    """Map scan detail rows into structured inventory control observations."""
    states = []
    for r in results or []:
        if not isinstance(r, dict):
            continue
        sid = r.get('id')
        if not sid:
            continue
        status = r.get('status') or 'Unknown'
        states.append({
            'settingId': sid,
            'status': status,
            'compliant': status == 'Compliant',
            'findings': r.get('findings') or [],
            'totalAccounts': r.get('totalAccounts'),
            'reachableAccounts': r.get('reachableAccounts'),
        })
    return states


def get_original_inventory(connection_id):
    """Return the active ORIGINAL inventory item, or None."""
    conn = _connections_table().get_item(Key={'id': connection_id}).get('Item') or {}
    sk = conn.get('originalStateSk')
    if sk:
        item = _inventory_table().get_item(
            Key={'connectionId': connection_id, 'sk': sk}
        ).get('Item')
        if item:
            return item

    # Fallback: latest ORIGINAL#* for this connection
    resp = _inventory_table().query(
        KeyConditionExpression='connectionId = :c AND begins_with(sk, :p)',
        ExpressionAttributeValues={':c': connection_id, ':p': 'ORIGINAL#'},
        ScanIndexForward=False,
        Limit=1,
    )
    items = resp.get('Items') or []
    return items[0] if items else None


def capture_original_state(
    conn,
    *,
    source='manual',
    control_states=None,
    force_rebaseline=False,
    user_email='',
):
    """
    Capture ORIGINAL inventory for a connection.

    If an ORIGINAL already exists and force_rebaseline is False, returns the
    existing item with alreadyCaptured=True (no new write).
    """
    connection_id = conn.get('id')
    if not connection_id:
        raise ValueError('Connection missing id')

    existing = get_original_inventory(connection_id)
    if existing and not force_rebaseline:
        return {
            'alreadyCaptured': True,
            'connectionId': connection_id,
            'sk': existing.get('sk'),
            'capturedAt': existing.get('capturedAt'),
            'source': existing.get('source'),
            'summary': existing.get('summary') or {},
            'message': 'Original state inventory already exists for this connection.',
        }

    captured_at = int(time.time())
    snapshot = _discover_snapshot(conn)
    structure = snapshot.get('structure') or []
    policies = snapshot.get('policies') or []
    attachments = snapshot.get('attachments') or []
    states = control_states if control_states is not None else []

    sk = f'ORIGINAL#{captured_at}'
    item = {
        'connectionId': connection_id,
        'sk': sk,
        'itemType': 'ORIGINAL',
        'capturedAt': captured_at,
        'source': source,
        'organizationId': snapshot.get('organizationId'),
        'awsOrgId': snapshot.get('awsOrgId'),
        'managementAccountId': snapshot.get('managementAccountId'),
        'structure': structure,
        'policies': policies,
        'attachments': attachments,
        'controlStates': states,
        'summary': {
            'accountCount': _count_accounts(structure),
            'policyCount': len(policies),
            'attachmentCount': len(attachments),
            'controlCount': len(states),
        },
        'capturedBy': user_email or None,
        'supersedesSk': existing.get('sk') if existing else None,
    }

    _inventory_table().put_item(Item=_to_ddb(item))

    _connections_table().update_item(
        Key={'id': connection_id},
        UpdateExpression=(
            'SET originalStateSk = :sk, originalStateCapturedAt = :ts, '
            'originalStateSource = :src'
        ),
        ExpressionAttributeValues={
            ':sk': sk,
            ':ts': captured_at,
            ':src': source,
        },
    )

    # Keep org-structure cache warm (tree only — same as adoption._cache_tree)
    try:
        from adoption import _cache_tree
        _cache_tree(connection_id, snapshot)
    except Exception as e:
        print(f'[INVENTORY] cache tree non-fatal: {e}')

    return {
        'alreadyCaptured': False,
        'connectionId': connection_id,
        'sk': sk,
        'capturedAt': captured_at,
        'source': source,
        'summary': item['summary'],
        'message': (
            'Original state inventory captured.'
            if not existing
            else 'Original state inventory re-baselined.'
        ),
    }


def capture_if_missing(conn, *, control_states=None, source='first_scan'):
    """
    Non-fatal helper for the scan worker: capture ORIGINAL once.
    Returns result dict or None on soft skip / error (errors are logged).
    """
    if not conn or not conn.get('id'):
        return None
    if conn.get('originalStateCapturedAt') or conn.get('originalStateSk'):
        return None
    try:
        # Re-read in case another worker just wrote it
        fresh = _connections_table().get_item(Key={'id': conn['id']}).get('Item') or conn
        if fresh.get('originalStateCapturedAt') or fresh.get('originalStateSk'):
            return None
        return capture_original_state(
            fresh,
            source=source,
            control_states=control_states,
            force_rebaseline=False,
        )
    except Exception as e:
        print(f'[INVENTORY] capture_if_missing failed (non-fatal): {e}')
        return None


def _load_authorized_connection(event, connection_id):
    user = get_user_tenant(event)
    item = _connections_table().get_item(Key={'id': connection_id}).get('Item')
    if not item:
        return user, None, {
            'statusCode': 404,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': 'Connection not found'}),
        }
    if item.get('tenantId') != user['tenantId']:
        return user, None, {
            'statusCode': 403,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': 'Unauthorized access to this resource'}),
        }
    return user, item, None


def get_inventory(event, context):
    """GET /inventory/{connectionId}?type=ORIGINAL (default)."""
    try:
        connection_id = (event.get('pathParameters') or {}).get('connectionId')
        if not connection_id:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Missing connectionId'}),
            }
        user, _conn, err = _load_authorized_connection(event, connection_id)
        if err:
            return err

        q = event.get('queryStringParameters') or {}
        inv_type = (q.get('type') or 'ORIGINAL').upper()
        if inv_type != 'ORIGINAL':
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Only type=ORIGINAL is supported in v1'}),
            }

        item = get_original_inventory(connection_id)
        if not item:
            return {
                'statusCode': 404,
                'headers': CORS_HEADERS,
                'body': json.dumps({
                    'error': 'No original state inventory for this connection',
                    'code': 'OriginalStateNotFound',
                }),
            }

        # Summary response by default; ?full=true includes tree/policies
        full = str(q.get('full') or '').lower() in ('1', 'true', 'yes')
        body = {
            'connectionId': connection_id,
            'sk': item.get('sk'),
            'itemType': item.get('itemType'),
            'capturedAt': item.get('capturedAt'),
            'source': item.get('source'),
            'summary': item.get('summary') or {},
            'organizationId': item.get('organizationId'),
            'awsOrgId': item.get('awsOrgId'),
            'managementAccountId': item.get('managementAccountId'),
        }
        if full:
            body['structure'] = item.get('structure')
            body['policies'] = item.get('policies')
            body['attachments'] = item.get('attachments')
            body['controlStates'] = item.get('controlStates')

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps(body, default=decimal_default),
        }
    except Exception as e:
        print(f'[INVENTORY] get_inventory error: {e}')
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }


def _run_capture(connection_id, *, force_rebaseline, source, user_email, control_states=None):
    conn = _connections_table().get_item(Key={'id': connection_id}).get('Item')
    if not conn:
        raise ValueError('Connection not found')
    return capture_original_state(
        conn,
        source=source,
        control_states=control_states,
        force_rebaseline=force_rebaseline,
        user_email=user_email,
    )


def capture_inventory(event, context):
    """
    POST /inventory/{connectionId}/capture
    Body: { "rebaseline": false }
    """
    try:
        connection_id = (event.get('pathParameters') or {}).get('connectionId')
        if not connection_id:
            # Worker payload shape
            connection_id = event.get('connectionId')
        if not connection_id:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Missing connectionId'}),
            }

        raw = event.get('body') or '{}'
        if isinstance(raw, dict):
            body = raw
        else:
            try:
                body = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                body = {}

        force = bool(body.get('rebaseline') or event.get('rebaseline'))
        source = body.get('source') or event.get('source') or (
            'rebaseline' if force else 'manual'
        )

        # Async worker path (Event invoke from maybe_accept)
        if event.get('jobId') and not event.get('httpMethod'):
            from jobs import finish_from_http_result
            try:
                user_email = event.get('userEmail') or ''
                result = _run_capture(
                    connection_id,
                    force_rebaseline=force,
                    source=source,
                    user_email=user_email,
                )
                http_result = {
                    'statusCode': 200,
                    'headers': CORS_HEADERS,
                    'body': json.dumps(result, default=decimal_default),
                }
            except Exception as e:
                http_result = {
                    'statusCode': 500,
                    'headers': CORS_HEADERS,
                    'body': json.dumps({'error': str(e)}),
                }
            finish_from_http_result(event['jobId'], http_result)
            return http_result

        user, conn, err = _load_authorized_connection(event, connection_id)
        if err:
            return err
        if user.get('role') != 'Admin':
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Admin role required'}),
            }

        from jobs import maybe_accept
        function_name = os.environ.get(
            'INVENTORY_FUNCTION',
            os.environ.get('AWS_LAMBDA_FUNCTION_NAME', 'fleetmarshal-dev-inventoryApi'),
        )
        queued = maybe_accept(
            event,
            job_type='inventory_capture',
            function_name=function_name,
            payload={
                'connectionId': connection_id,
                'rebaseline': force,
                'source': source,
                'userEmail': user.get('email', ''),
            },
            tenant_id=user['tenantId'],
            connection_id=connection_id,
            message='Original state inventory capture started',
        )
        if queued:
            return queued

        result = capture_original_state(
            conn,
            source=source,
            force_rebaseline=force,
            user_email=user.get('email', ''),
        )
        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps(result, default=decimal_default),
        }
    except PermissionError as e:
        return {
            'statusCode': 403,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }
    except ValueError as e:
        return {
            'statusCode': 400,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }
    except ClientError as e:
        err = e.response.get('Error') or {}
        return {
            'statusCode': 502,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'error': err.get('Message', str(e)),
                'code': err.get('Code', 'ClientError'),
            }),
        }
    except Exception as e:
        print(f'[INVENTORY] capture_inventory error: {e}')
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }


def restore_remediations_for_connection(conn, *, user_email='', reason='manual'):
    """
    Undo FleetMarshal remediations using applied snapshot preState.

    v1 does NOT rewrite org policies/OU structure from ORIGINAL inventory —
    only settings FleetMarshal remediatingly changed.
    """
    from revert import revert_all_applied

    original = None
    try:
        original = get_original_inventory(conn['id'])
    except Exception as e:
        print(f'[INVENTORY] lookup ORIGINAL for restore info: {e}')

    result = revert_all_applied(
        conn,
        user_email=user_email,
        reason=reason,
    )
    result['scope'] = 'remediations'
    result['originalStateCapturedAt'] = (
        (original or {}).get('capturedAt')
        or conn.get('originalStateCapturedAt')
    )
    result['originalStateSk'] = (
        (original or {}).get('sk')
        or conn.get('originalStateSk')
    )
    if not result.get('totalApplied'):
        result['note'] = (
            'No applied remediation snapshots found. '
            'Org policies/OU topology from ORIGINAL inventory are not auto-restored in v1. '
            'Snapshots expire after ~30 days.'
        )
    return result


def restore_original(event, context):
    """
    POST /inventory/{connectionId}/restore
    Body: { "scope": "remediations" }  # only remediations supported in v1
    """
    try:
        connection_id = (event.get('pathParameters') or {}).get('connectionId')
        if not connection_id:
            connection_id = event.get('connectionId')
        if not connection_id:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Missing connectionId'}),
            }

        raw = event.get('body') or '{}'
        if isinstance(raw, dict):
            body = raw
        else:
            try:
                body = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                body = {}

        scope = (body.get('scope') or event.get('scope') or 'remediations').lower()
        reason = body.get('reason') or event.get('reason') or 'manual_restore'
        if scope != 'remediations':
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({
                    'error': (
                        'Only scope=remediations is supported in v1. '
                        'Org policy/OU restore from ORIGINAL inventory is not automated yet.'
                    ),
                    'code': 'UnsupportedRestoreScope',
                }),
            }

        # Async worker path
        if event.get('jobId') and not event.get('httpMethod'):
            from jobs import finish_from_http_result
            try:
                conn = _connections_table().get_item(Key={'id': connection_id}).get('Item')
                if not conn:
                    raise ValueError('Connection not found')
                result = restore_remediations_for_connection(
                    conn,
                    user_email=event.get('userEmail') or '',
                    reason=reason,
                )
                status = 200 if not result.get('errors') else 207
                http_result = {
                    'statusCode': status,
                    'headers': CORS_HEADERS,
                    'body': json.dumps(result, default=decimal_default),
                }
            except Exception as e:
                http_result = {
                    'statusCode': 500,
                    'headers': CORS_HEADERS,
                    'body': json.dumps({'error': str(e)}),
                }
            finish_from_http_result(event['jobId'], http_result)
            return http_result

        user, conn, err = _load_authorized_connection(event, connection_id)
        if err:
            return err
        if user.get('role') != 'Admin':
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Admin role required'}),
            }

        from jobs import maybe_accept
        function_name = os.environ.get(
            'INVENTORY_FUNCTION',
            os.environ.get('AWS_LAMBDA_FUNCTION_NAME', 'fleetmarshal-dev-inventoryApi'),
        )
        queued = maybe_accept(
            event,
            job_type='inventory_restore',
            function_name=function_name,
            payload={
                'connectionId': connection_id,
                'scope': 'remediations',
                'reason': reason,
                'userEmail': user.get('email', ''),
                'restore': True,
            },
            tenant_id=user['tenantId'],
            connection_id=connection_id,
            message='Restore remediations started',
        )
        if queued:
            return queued

        result = restore_remediations_for_connection(
            conn,
            user_email=user.get('email', ''),
            reason=reason,
        )
        status = 200 if not result.get('errors') else 207
        return {
            'statusCode': status,
            'headers': CORS_HEADERS,
            'body': json.dumps(result, default=decimal_default),
        }
    except Exception as e:
        print(f'[INVENTORY] restore_original error: {e}')
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }


def handler(event, context):
    """
    Shared HTTP entry for inventory routes (and async worker payloads).
    One Lambda keeps us under the CFN 500-resource pressure.
    """
    if event.get('jobId') and not event.get('httpMethod'):
        if event.get('restore') or event.get('scope') == 'remediations':
            return restore_original(event, context)
        return capture_inventory(event, context)

    method = (event.get('httpMethod') or '').upper()
    path = event.get('path') or ''
    resource = event.get('resource') or ''

    if method == 'POST' and (
        path.rstrip('/').endswith('/restore')
        or resource.rstrip('/').endswith('/restore')
    ):
        return restore_original(event, context)
    if method == 'POST' and (
        path.rstrip('/').endswith('/capture')
        or resource.rstrip('/').endswith('/capture')
    ):
        return capture_inventory(event, context)
    if method == 'GET':
        return get_inventory(event, context)

    return {
        'statusCode': 405,
        'headers': CORS_HEADERS,
        'body': json.dumps({'error': 'Method not allowed'}),
    }
