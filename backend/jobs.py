"""
Async job store for HTTP launchers that would otherwise exceed API Gateway's 29s timeout.

HTTP handlers create a job, invoke a worker with InvocationType=Event, and return 202.
Clients poll GET /jobs/{jobId} until status is complete or error.

Same idea as scan.trigger_scan / scan.scan_worker.
"""
import json
import os
import time
import uuid
from decimal import Decimal

import boto3
from common.encoders import decimal_default
from common.http_cache import no_store_json
from common.utils import get_user_tenant

lambda_client = boto3.client('lambda')

JOBS_TABLE = os.environ.get('JOBS_TABLE', 'fleetmarshal-async-jobs-dev')
JOB_TTL_SECONDS = 7 * 24 * 3600
FILE_CONTENT_MAX = 300_000

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}


def _table():
    return boto3.resource('dynamodb').Table(os.environ.get('JOBS_TABLE', JOBS_TABLE))


def _to_ddb(obj):
    """JSON-roundtrip so floats become Decimals DynamoDB will accept."""
    return json.loads(json.dumps(obj, default=decimal_default), parse_float=Decimal)


def create_job(tenant_id, job_type, connection_id=None, extra=None):
    now = int(time.time())
    job = {
        'jobId': str(uuid.uuid4()),
        'tenantId': tenant_id,
        'type': job_type,
        'status': 'running',
        'createdAt': now,
        'updatedAt': now,
        'ttl': now + JOB_TTL_SECONDS,
    }
    if connection_id:
        job['connectionId'] = connection_id
    if extra:
        job.update(extra)
    _table().put_item(Item=job)
    return job


def launch_async(function_name, payload):
    lambda_client.invoke(
        FunctionName=function_name,
        InvocationType='Event',
        Payload=json.dumps(payload, default=str),
    )


def accepted_response(job, message):
    return {
        'statusCode': 202,
        'headers': CORS_HEADERS,
        'body': json.dumps({
            'jobId': job['jobId'],
            'status': 'running',
            'message': message,
        }),
    }


def _trim_result(result):
    """Drop oversized base64 payloads so the DynamoDB item stays under 400KB."""
    if not isinstance(result, dict):
        return result
    trimmed = dict(result)
    file_content = trimmed.get('fileContent')
    if isinstance(file_content, str) and len(file_content) > FILE_CONTENT_MAX:
        trimmed.pop('fileContent', None)
    return trimmed


def complete_job(job_id, result, execution_log=None):
    result = _trim_result(result)
    expr = 'SET #s = :s, updatedAt = :u, #r = :r'
    names = {'#s': 'status', '#r': 'result'}
    values = {
        ':s': 'complete',
        ':u': int(time.time()),
        ':r': _to_ddb(result),
    }
    log = execution_log
    if log is None and isinstance(result, dict):
        log = result.get('executionLog')
    if log is not None:
        expr += ', executionLog = :l'
        values[':l'] = _to_ddb(log)
    _table().update_item(
        Key={'jobId': job_id},
        UpdateExpression=expr,
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def fail_job(job_id, error, execution_log=None):
    expr = 'SET #s = :s, updatedAt = :u, #e = :e'
    names = {'#s': 'status', '#e': 'error'}
    values = {
        ':s': 'error',
        ':u': int(time.time()),
        ':e': str(error)[:1000],
    }
    if execution_log is not None:
        expr += ', executionLog = :l'
        values[':l'] = _to_ddb(execution_log)
    _table().update_item(
        Key={'jobId': job_id},
        UpdateExpression=expr,
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def finish_from_http_result(job_id, result):
    """Record a worker's HTTP-style {statusCode, body} dict onto the job."""
    try:
        body = json.loads(result.get('body') or '{}')
    except (TypeError, json.JSONDecodeError):
        body = {'error': 'Invalid worker response'}
    status = result.get('statusCode', 500)
    if status >= 400:
        fail_job(job_id, body.get('error', 'Job failed'), body.get('executionLog'))
    else:
        complete_job(job_id, body)


def should_run_inline(event):
    """True for the local API runner (IS_OFFLINE) and for worker re-entry (_sync)."""
    return bool(os.environ.get('IS_OFFLINE')) or bool(event.get('_sync'))


def maybe_accept(event, *, job_type, function_name, payload, tenant_id,
                 connection_id=None, extra=None, message='Started'):
    """If this is an HTTP request (not offline / not worker), enqueue and return 202.

    Returns None when the caller should run the work inline.
    """
    if should_run_inline(event):
        return None
    job = create_job(tenant_id, job_type, connection_id, extra)
    launch_async(function_name, {**payload, 'jobId': job['jobId']})
    return accepted_response(job, message)


def get_job_handler(event, context):
    """GET /jobs/{jobId} — poll status for the caller's tenant."""
    try:
        user = get_user_tenant(event)
        job_id = (event.get('pathParameters') or {}).get('jobId')
        if not job_id:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Missing jobId'}),
            }
        item = _table().get_item(Key={'jobId': job_id}).get('Item')
        if not item or item.get('tenantId') != user['tenantId']:
            return {
                'statusCode': 404,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Job not found'}),
            }
        item.pop('ttl', None)
        return no_store_json(item)
    except Exception as e:
        print(f'[JOBS] get_job_handler error: {e}')
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }
