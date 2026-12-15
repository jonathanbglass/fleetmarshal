import boto3
import os
import uuid

dynamodb = boto3.resource('dynamodb')
# In offline mode, env vars might be tricky, default to dev table name
TABLE_NAME = os.environ.get('APPROVED_SETTINGS_TABLE', 'fleetmarshal-approved-settings-dev')
table = dynamodb.Table(TABLE_NAME)

APPROVED_SETTINGS = [
    {
        "category": "Multi-Account",
        "name": "Centralized Log Archive",
        "description": "Ensure a dedicated Log Archive account exists in the Security OU.",
        "severity": "High",
        "reference": "AWS Well-Architected Security Pillar"
    },
    {
        "category": "SCP",
        "name": "Deny Access Outside Approved Regions",
        "description": "SCP to deny operations outside of approved regions (e.g., us-east-1).",
        "severity": "High",
        "reference": "AWS Prescriptive Guidance"
    },
    {
        "category": "SCP",
        "name": "Prevent Root User Actions",
        "description": "SCP to deny root user usage in member accounts.",
        "severity": "Critical",
        "reference": "AWS Control Tower Guardrail"
    },
    {
        "category": "IAM",
        "name": "MFA for Sensitive Roles",
        "description": "Ensure MFA is enabled for all roles with administrative privileges.",
        "severity": "High",
        "reference": "AWS CIS Benchmark"
    },
     {
        "category": "Control Tower",
        "name": "Disallow Changes to Roles in Log Archive",
        "description": "Mandatory control to protect log integrity.",
        "severity": "Critical",
        "reference": "AWS Control Tower"
    }
]

def seed(event, context):
    print(f"Seeding data to {TABLE_NAME}...")
    with table.batch_writer() as batch:
        for setting in APPROVED_SETTINGS:
            item = {
                'id': str(uuid.uuid4()),
                'category': setting['category'],
                'name': setting['name'],
                'description': setting['description'],
                'severity': setting['severity'],
                'reference': setting['reference']
            }
            batch.put_item(Item=item)
            print(f"Added: {setting['name']}")
    
    return {
        "statusCode": 200,
        "body": "Seeding complete"
    }

if __name__ == "__main__":
    seed(None, None)
