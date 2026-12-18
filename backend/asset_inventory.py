"""
Asset Inventory — Proxy to CloudAuditor Lambdas for resource discovery data.

Provides asset summary, type breakdown, and Excel report generation by
invoking CloudAuditor's existing query and report-generator Lambdas.
"""
import base64
import json
import os
import urllib.parse
import urllib.request
import boto3
from common.utils import get_user_tenant
from common.http_cache import (
    asset_cache_fresh,
    cacheable_json,
    write_asset_summary_cache,
)

lambda_client = boto3.client('lambda')

# CloudAuditor runs in a separate AWS account
CLOUDAUDITOR_ACCOUNT_ID = os.environ.get('CLOUDAUDITOR_ACCOUNT_ID', '000000000000')
QUERY_FUNCTION = f'arn:aws:lambda:us-east-1:{CLOUDAUDITOR_ACCOUNT_ID}:function:cloudauditor-query-dev'
REPORT_FUNCTION = f'arn:aws:lambda:us-east-1:{CLOUDAUDITOR_ACCOUNT_ID}:function:cloudauditor-report-generator-dev'


def _cors_response(status_code, body):
    return {
        'statusCode': status_code,
        'headers': {
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Credentials': True,
        },
        'body': json.dumps(body),
    }


def _invoke_cloudauditor(function_name, payload):
    """Invoke a CloudAuditor Lambda and return parsed response."""
    try:
        response = lambda_client.invoke(
            FunctionName=function_name,
            InvocationType='RequestResponse',
            Payload=json.dumps(payload),
        )
        raw_payload = response['Payload'].read().decode('utf-8')
        result = json.loads(raw_payload)

        # Handle Lambda-level errors
        if response.get('FunctionError'):
            print(f"CloudAuditor Lambda error: {result}")
            return None

        # CloudAuditor Lambdas return API Gateway-style responses:
        # {"statusCode": 200, "body": "{...JSON string...}"}
        # Unwrap the body if present
        if isinstance(result, dict) and 'body' in result and 'statusCode' in result:
            result = json.loads(result['body'])

        # Handle application-level errors
        if isinstance(result, dict) and not result.get('success', True):
            print(f"CloudAuditor returned error: {result}")
            return None

        return result
    except Exception as e:
        error_code = getattr(e, 'response', {}).get('Error', {}).get('Code', '')
        if error_code == 'ResourceNotFoundException':
            print(f"CloudAuditor function not found: {function_name}")
        else:
            print(f"Error invoking CloudAuditor: {e}")
        return None



def get_summary(event, context):
    """GET /assets/summary — Returns high-level asset counts."""
    try:
        user = get_user_tenant(event)
    except Exception:
        return _cors_response(401, {'error': 'Unauthorized'})

    params = event.get('queryStringParameters') or {}
    connection_id = params.get('connectionId')
    payload = {'report_type': 'summary'}
    conn = None
    if connection_id:
        conn, error = _get_connection(connection_id, user['tenantId'])
        if error:
            return _cors_response(400, {'error': error})
        cached = (conn or {}).get('cachedAssetSummary')
        if cached and asset_cache_fresh(conn, cached):
            return cacheable_json(event, cached)
        account_ids = _extract_account_ids((conn.get('cachedOrgTree') or {}).get('structure') or [])
        if account_ids:
            payload['account_ids'] = account_ids

    result = _invoke_cloudauditor(QUERY_FUNCTION, payload)

    if not result:
        summary = {
            'available': False,
            'totalResources': 0,
            'uniqueTypes': 0,
            'accountsWithResources': 0,
            'latestScan': None,
        }
    else:
        data = result.get('results', {})
        summary = {
            'available': True,
            'totalResources': data.get('total_resources', 0),
            'uniqueTypes': data.get('unique_resource_types', 0),
            'accountsWithResources': data.get('accounts_with_resources', 0),
            'monitoredAccounts': data.get('monitored_accounts', 0),
            'latestScan': data.get('latest_scan'),
        }

    if connection_id and conn is not None:
        write_asset_summary_cache(connection_id, summary, conn.get('lastScan'))

    return cacheable_json(event, summary)


def get_by_type(event, context):
    """GET /assets/by-type — Returns resource counts grouped by type."""
    try:
        user = get_user_tenant(event)
    except Exception:
        return _cors_response(401, {'error': 'Unauthorized'})

    # Scope to connection's accounts if connectionId provided
    params = event.get('queryStringParameters') or {}
    connection_id = params.get('connectionId')
    payload = {'report_type': 'by_type'}
    if connection_id:
        account_ids, error = _get_connection_account_ids(connection_id, user['tenantId'])
        if error:
            return _cors_response(400, {'error': error})
        if account_ids:
            payload['account_ids'] = account_ids

    result = _invoke_cloudauditor(QUERY_FUNCTION, payload)

    if not result:
        return _cors_response(200, {
            'available': False,
            'types': [],
        })

    # CloudAuditor returns {results: {resource_types: [{resource_type, count}, ...]}}
    raw_types = result.get('results', {}).get('resource_types', []) or result.get('results', {}).get('types', [])
    types = [
        {
            'type': t.get('resource_type', 'Unknown'),
            'count': t.get('count', 0),
        }
        for t in raw_types
    ]
    # Sort by count descending
    types.sort(key=lambda x: x['count'], reverse=True)

    return _cors_response(200, {
        'available': True,
        'types': types,
        'totalTypes': len(types),
    })


CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
DISCOVERY_FUNCTION = f'arn:aws:lambda:us-east-1:{CLOUDAUDITOR_ACCOUNT_ID}:function:cloudauditor-discovery-dev'

dynamodb = boto3.resource('dynamodb')


def _extract_account_ids(nodes):
    """Recursively extract account IDs from a cachedOrgTree structure."""
    account_ids = []
    if not nodes:
        return account_ids
    for node in nodes:
        if node.get('type') == 'ACCOUNT':
            account_ids.append(node['id'])
        if node.get('children'):
            account_ids.extend(_extract_account_ids(node['children']))
    return account_ids


def _get_connection(connection_id, tenant_id):
    """Look up a connection. Returns (item, error)."""
    conn_table = dynamodb.Table(CONNECTIONS_TABLE)
    conn = conn_table.get_item(Key={'id': connection_id}).get('Item')
    if not conn:
        return None, 'Connection not found'
    if conn.get('tenantId') != tenant_id:
        return None, 'Unauthorized'
    return conn, None


def _get_connection_account_ids(connection_id, tenant_id):
    """Look up a connection and extract its org account IDs."""
    conn, error = _get_connection(connection_id, tenant_id)
    if error:
        return None, error
    tree = conn.get('cachedOrgTree', {})
    structure = tree.get('structure', [])
    account_ids = _extract_account_ids(structure)
    return account_ids, None


def generate_report(event, context):
    """POST /assets/report — Generates Excel report and returns download URL."""
    try:
        user = get_user_tenant(event)
    except Exception:
        return _cors_response(401, {'error': 'Unauthorized'})

    # Only Admin and Viewer can generate reports
    if user.get('role') == 'ReadOnly':
        return _cors_response(403, {'error': 'Insufficient permissions'})

    # Extract connection context from request body
    body = json.loads(event.get('body', '{}') or '{}')
    connection_id = body.get('connectionId')

    # Build payload for CloudAuditor
    payload = {'latest_only': True}
    if connection_id:
        account_ids, error = _get_connection_account_ids(connection_id, user['tenantId'])
        if error:
            return _cors_response(400, {'error': error})
        if account_ids:
            payload['account_ids'] = account_ids
            print(f"Scoping report to {len(account_ids)} accounts: {account_ids}")

    from jobs import maybe_accept
    queued = maybe_accept(
        event,
        job_type='asset_report',
        function_name=os.environ.get('REPORT_WORKER_FUNCTION', 'fleetmarshal-dev-assetReportWorker'),
        payload={
            'connectionId': connection_id,
            'userEmail': user['email'],
        },
        tenant_id=user['tenantId'],
        connection_id=connection_id,
        message='Asset report generation started',
    )
    if queued:
        return queued

    result = _invoke_cloudauditor(REPORT_FUNCTION, payload)

    if not result:
        return _cors_response(503, {
            'error': 'Asset report generation unavailable. CloudAuditor may not be deployed.',
        })

    if not result.get('success'):
        return _cors_response(500, {
            'error': result.get('error', 'Report generation failed'),
        })

    # Download the file via presigned URL and return content inline.
    # This avoids cross-origin download issues in the browser.
    download_url = result.get('download_url')
    response_body = {
        'downloadUrl': download_url,
        'resourceCount': result.get('resource_count', 0),
        'expiresIn': result.get('expires_in_seconds', 900),
    }

    if download_url:
        parsed = urllib.parse.urlparse(download_url)
        if parsed.scheme != "https":
            print('[WARN] Refusing to proxy a non-https report URL')
        else:
            try:
                with urllib.request.urlopen(download_url) as resp:  # noqa: S310 - scheme checked above  # nosec B310
                    file_bytes = resp.read()
                response_body['fileContent'] = base64.b64encode(file_bytes).decode('ascii')
                response_body['fileName'] = result.get('file_name', 'FleetMarshal_Report.xlsx')
            except Exception as e:
                print(f'[WARN] Failed to proxy file content: {e}')
                # Frontend falls back to downloadUrl if fileContent missing

    return _cors_response(200, response_body)


def generate_report_worker(event, context):
    """Async worker invoked by generate_report(). Not attached to API Gateway."""
    from jobs import finish_from_http_result, fail_job

    job_id = event['jobId']
    body = {}
    if event.get('connectionId'):
        body['connectionId'] = event['connectionId']
    fake_event = {
        'body': json.dumps(body),
        'requestContext': {
            'authorizer': {'claims': {'email': event['userEmail']}}
        },
        '_sync': True,
    }
    try:
        result = generate_report(fake_event, context)
        finish_from_http_result(job_id, result)
        return result
    except Exception as e:
        print(f"generate_report_worker error: {e}")
        fail_job(job_id, str(e))
        raise


