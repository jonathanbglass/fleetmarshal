import boto3
import os
import json
from boto3.dynamodb.conditions import Key
from common.encoders import decimal_default
from common.http_cache import cacheable_json

dynamodb = boto3.resource('dynamodb')
TABLE_NAME = os.environ.get('APPROVED_SETTINGS_TABLE', 'fleetmarshal-approved-settings-dev')
IS_OFFLINE = os.environ.get('IS_OFFLINE')

# Mock data for local development if DB is not reachable
# Load mock data from local file for consistency
MOCK_DATA = []
try:
    with open(os.path.join(os.path.dirname(__file__), 'data', 'settings.json'), 'r') as f:
        MOCK_DATA = json.load(f)
except:
    MOCK_DATA = []


def get_all(event, context):
    try:
        if IS_OFFLINE:
            # In a real offline setup with dynamodb-local we would query it, 
            # but for simplicity in this environment we'll return mock data 
            # if we can't connect or just default to it.
            # Let's try to connect, if fail, return mock.
            try:
                table = dynamodb.Table(TABLE_NAME)
                response = table.scan()
                items = response.get('Items', [])
                if not items:
                    items = MOCK_DATA
            except Exception:
                 items = MOCK_DATA
        else:
            table = dynamodb.Table(TABLE_NAME)
            response = table.scan()
            items = response.get('Items', [])
        
        return cacheable_json(event, items)
    except Exception as e:
        print(f"Error: {str(e)}")
        return {
            "statusCode": 500,
            "headers": {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Credentials": True,
            },
            "body": json.dumps({"error": str(e)})
        }
def seed_settings(event, context):
    try:
        # Authorization: Only Admins can seed settings
        from common.utils import get_user_tenant
        user = get_user_tenant(event)
        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": {
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Credentials": True,
                },
                "body": json.dumps({"error": "Admin role required"})
            }

        # Load settings from JSON file
        with open(os.path.join(os.path.dirname(__file__), 'data', 'settings.json'), 'r') as f:
            settings_data = json.load(f)

        table = dynamodb.Table(TABLE_NAME)

        # Batch write to DynamoDB
        with table.batch_writer() as batch:
            for setting in settings_data:
                batch.put_item(Item=setting)

        return {
            "statusCode": 200,
            "headers": {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Credentials": True,
            },
            "body": json.dumps({"message": f"Successfully seeded {len(settings_data)} settings"})
        }
    except Exception as e:
        print(f"Error seeding settings: {str(e)}")
        return {
            "statusCode": 500,
            "headers": {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Credentials": True,
            },
            "body": json.dumps({"error": str(e)})
        }
