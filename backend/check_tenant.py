"""Check the most recent snapshot preState to understand what was captured."""
import boto3
import json
from decimal import Decimal

class DecEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)

ddb = boto3.resource('dynamodb', region_name='us-east-1')
table = ddb.Table('fleetmarshal-remediation-snapshots-dev')

resp = table.query(
    KeyConditionExpression='connectionId = :cid',
    ExpressionAttributeValues={':cid': '7532057d-c83d-4ffb-886d-2e58f1141189'},
    ScanIndexForward=False,
    Limit=15,
)

for snap in resp['Items']:
    sid = snap.get('settingId', '?')
    status = snap.get('status', '?')
    acct = snap.get('accountId', '?')
    pre = snap.get('preState', {})
    print(f"\n--- {sid} | {acct} | status={status} ---")
    print(f"  preState: {json.dumps(pre, cls=DecEncoder, indent=2)[:300]}")
