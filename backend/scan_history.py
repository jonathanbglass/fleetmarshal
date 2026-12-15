"""
Scan History Handler — Returns the last N scans for a connection.
Used for historical trend display in the frontend.
"""
import json
import os
import boto3
from boto3.dynamodb.conditions import Key
from common.utils import get_user_tenant
from common.encoders import decimal_default

dynamodb = boto3.resource('dynamodb')
SCAN_TABLE = os.environ.get('SCAN_RESULTS_TABLE', 'fleetmarshal-scan-results-dev')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


def handler(event, context):
    """
    GET /scan-history/{connectionId}?limit=20
    Returns historical scan results (score + timestamp) for trend charts.
    """
    try:
        connection_id = event['pathParameters']['connectionId']
        limit = int(event.get('queryStringParameters', {}).get('limit', '20') or '20')
        limit = min(limit, 50)  # Cap at 50

        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        # Verify connection ownership
        conn_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn = conn_table.get_item(Key={'id': connection_id}).get('Item')
        if not conn or conn.get('tenantId') != tenant_id:
            return {
                "statusCode": 404,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Connection not found"})
            }

        # Query scan history
        scan_table = dynamodb.Table(SCAN_TABLE)
        response = scan_table.query(
            KeyConditionExpression=Key('connectionId').eq(connection_id),
            ScanIndexForward=False,  # Newest first
            Limit=limit
        )

        items = response.get('Items', [])

        # Return lightweight summary (score + timestamp only, no full details)
        history = [{
            'scanId': item.get('scanId'),
            'score': item.get('score'),
            'timestamp': item.get('timestamp'),
            'scanType': item.get('scanType', 'manual'),
        } for item in items]

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "connectionId": connection_id,
                "history": history,
                "count": len(history)
            }, default=decimal_default)
        }

    except Exception as e:
        print(f"Error: {e}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }
