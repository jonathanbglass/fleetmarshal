import boto3
import os
import json
import uuid
from datetime import datetime, timezone

dynamodb = boto3.resource('dynamodb')
AUDIT_TABLE = os.environ.get('AUDIT_TRAIL_TABLE', 'fleetmarshal-audit-trail-dev')


def log_action(tenant_id, connection_id, action, details, user_email, result,
               category=None):
    """
    Logs a user or system action to the AuditTrailTable.

    Args:
        tenant_id: The tenant performing the action
        connection_id: The AWS connection involved (can be None for non-connection actions)
        action: Action type (e.g., 'remediate_s3_bpa', 'invite_created', 'role_changed')
        details: Dict or string with action-specific details
        user_email: Email of the user who triggered the action
        result: 'success', 'failure', or 'dry_run'
        category: Optional grouping (invitation, tenant, member, connection,
                  scan, remediation, adoption, saml, auth)
    """
    table = dynamodb.Table(AUDIT_TABLE)

    timestamp = datetime.now(timezone.utc).isoformat()
    action_id = str(uuid.uuid4())

    item = {
        'tenantId': tenant_id,
        'timestamp': f"{timestamp}#{action_id}",
        'action': action,
        'details': details if isinstance(details, str) else json.dumps(details),
        'userEmail': user_email,
        'result': result,
        'createdAt': timestamp,
    }

    if connection_id:
        item['connectionId'] = connection_id

    if category:
        item['category'] = category

    table.put_item(Item=item)
    print(f"[AUDIT] {action} by {user_email}: {result}")
    return item
