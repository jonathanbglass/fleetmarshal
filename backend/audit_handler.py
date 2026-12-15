import json
import os
import boto3
from boto3.dynamodb.conditions import Key
from common.utils import get_user_tenant
from common.encoders import decimal_default

dynamodb = boto3.resource('dynamodb')
AUDIT_TABLE = os.environ.get('AUDIT_TRAIL_TABLE', 'fleetmarshal-audit-trail-dev')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


def get_audit_trail(event, context):
    """
    GET /audit?connectionId=xxx (optional filter)
    Returns audit trail entries for the authenticated user's tenant.
    """
    try:
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        params = event.get('queryStringParameters') or {}
        connection_id = params.get('connectionId')

        table = dynamodb.Table(AUDIT_TABLE)

        if connection_id:
            # Validate that this connection belongs to the user's tenant
            conn_table = dynamodb.Table(os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev'))
            conn = conn_table.get_item(Key={'id': connection_id}).get('Item')
            if not conn or conn.get('tenantId') != tenant_id:
                return {
                    "statusCode": 200,
                    "headers": CORS_HEADERS,
                    "body": json.dumps([])
                }

            # Query by connectionId using GSI
            response = table.query(
                IndexName='ConnectionIndex',
                KeyConditionExpression=Key('connectionId').eq(connection_id),
                ScanIndexForward=False  # newest first
            )
        else:
            # Query by tenantId (default)
            response = table.query(
                KeyConditionExpression=Key('tenantId').eq(tenant_id),
                ScanIndexForward=False  # newest first
            )

        items = response.get('Items', [])

        # Filter by tenant ownership when using ConnectionIndex (defense-in-depth)
        if connection_id:
            items = [i for i in items if i.get('tenantId') == tenant_id]

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps(items, default=decimal_default)
        }

    except Exception as e:
        print(f"Error fetching audit trail: {str(e)}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }
