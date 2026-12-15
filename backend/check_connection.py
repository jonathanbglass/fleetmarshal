import boto3
import os
import json

dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
users_table = dynamodb.Table('fleetmarshal-users-dev')
connections_table = dynamodb.Table('fleetmarshal-connections-dev')

def check_data():
    email = "testuser4@example.com"
    # 1. Get User
    resp = users_table.get_item(Key={'email': email})
    user = resp.get('Item')
    if not user:
        print("User not found in DynamoDB")
        return

    print(f"User Found: {user}")
    tenant_id = user.get('tenantId')
    
    if not tenant_id:
        print("No Tenant ID found for user.")
        return

    # 2. Query Connections via TenantIndex
    try:
        resp = connections_table.query(
            IndexName='TenantIndex',
            KeyConditionExpression=boto3.dynamodb.conditions.Key('tenantId').eq(tenant_id)
        )
        items = resp.get('Items', [])
        print(f"Connections Found ({len(items)}):")
        for item in items:
            print(json.dumps(item, default=str, indent=2))
            
    except Exception as e:
        print(f"Query failed: {e}")

if __name__ == "__main__":
    check_data()
