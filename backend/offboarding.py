"""
Tenant Offboarding — Trial expiration, grace period emails, data purge, and export.

Nightly scheduled Lambda checks for expired trials, disables them, and purges
data after a 7-day grace period. Export endpoint lets users download their
scan results and audit logs before deletion.
"""
import json
import os
import time
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key, Attr
from common.billing_flag import billing_enabled
from common.utils import get_user_tenant
from common.encoders import decimal_default

dynamodb = boto3.resource('dynamodb')
ses = boto3.client('ses')
cognito = boto3.client('cognito-idp')

TENANTS_TABLE = os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev')
USERS_TABLE = os.environ.get('USERS_TABLE', 'fleetmarshal-users-dev')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
SCAN_TABLE = os.environ.get('SCAN_RESULTS_TABLE', 'fleetmarshal-scan-results-dev')
AUDIT_TABLE = os.environ.get('AUDIT_TRAIL_TABLE', 'fleetmarshal-audit-trail-dev')
SETTINGS_TABLE = os.environ.get('APPROVED_SETTINGS_TABLE', 'fleetmarshal-approved-settings-dev')
INVITATIONS_TABLE = os.environ.get('INVITATIONS_TABLE', 'fleetmarshal-invitations-dev')
SNAPSHOTS_TABLE = os.environ.get('SNAPSHOTS_TABLE', 'fleetmarshal-remediation-snapshots-dev')
INVENTORY_TABLE = os.environ.get('INVENTORY_TABLE', 'fleetmarshal-org-state-inventory-dev')

SENDER_EMAIL = os.environ.get('SENDER_EMAIL', 'noreply@example.com')
APP_URL = os.environ.get('APP_URL', 'https://example.com')
USER_POOL_ID = os.environ.get('USER_POOL_ID', '')
GRACE_PERIOD_DAYS = 7

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}


# ─── Nightly Scheduled Handler ───────────────────────────────────────────────

def check_trial_expirations(event, context):
    """
    Nightly cron handler. Two passes:
    1. Expire trials: free_trial tenants past trialEndsAt → set disabled + email
    2. Purge data: disabled tenants past grace period → delete all data + email

    Self-hosted installs set BILLING_ENABLED=false. Those tenants are not
    trials, so this job does not disable or purge them.
    """
    if not billing_enabled():
        print("[OFFBOARDING] Billing is off. Skipping trial expiration and purge.")
        return {
            'statusCode': 200,
            'body': json.dumps({
                'expired': 0,
                'purged': 0,
                'skipped': True,
                'reason': 'billing_disabled',
            })
        }

    now = int(time.time())
    tenants_table = dynamodb.Table(TENANTS_TABLE)

    resp = tenants_table.scan()
    tenants = resp.get('Items', [])

    expired_count = 0
    purged_count = 0

    for tenant in tenants:
        tenant_id = tenant['tenantId']
        tier = tenant.get('tier', '')

        # Pass 1: Expire active trials
        if tier == 'free_trial':
            trial_ends = int(tenant.get('trialEndsAt', 0))
            has_subscription = bool(tenant.get('stripeSubscriptionId'))

            if trial_ends and trial_ends < now and not has_subscription:
                print(f"[OFFBOARDING] Trial expired for tenant {tenant_id}")
                # Best-effort: restore remediations while assume-role still works
                try:
                    _restore_tenant_remediations(tenant_id, reason='trial_expired')
                except Exception as restore_err:
                    print(f"[OFFBOARDING] restore remediations failed for {tenant_id}: {restore_err}")
                tenants_table.update_item(
                    Key={'tenantId': tenant_id},
                    UpdateExpression='SET tier = :t, disabledAt = :d',
                    ExpressionAttributeValues={':t': 'disabled', ':d': now}
                )
                _send_trial_expired_email(tenant)
                expired_count += 1

        # Pass 2: Purge disabled tenants past grace period
        elif tier == 'disabled':
            disabled_at = int(tenant.get('disabledAt', 0))
            if disabled_at and (now - disabled_at) > (GRACE_PERIOD_DAYS * 86400):
                print(f"[OFFBOARDING] Purging data for tenant {tenant_id} (disabled {GRACE_PERIOD_DAYS}+ days)")
                admin_emails = _get_admin_emails(tenant_id)
                purge_tenant_data(tenant_id)
                _send_data_deleted_email(tenant, admin_emails)
                purged_count += 1

    print(f"[OFFBOARDING] Complete: {expired_count} expired, {purged_count} purged")
    return {
        'statusCode': 200,
        'body': json.dumps({
            'expired': expired_count,
            'purged': purged_count,
        })
    }


# ─── Data Purge ──────────────────────────────────────────────────────────────

def _restore_tenant_remediations(tenant_id, reason='trial_expired'):
    """Best-effort restore of applied remediations for every connection."""
    from inventory import restore_remediations_for_connection

    conn_table = dynamodb.Table(CONNECTIONS_TABLE)
    connections = conn_table.scan(
        FilterExpression=Attr('tenantId').eq(tenant_id)
    ).get('Items', [])

    results = []
    for conn in connections:
        if not conn.get('roleArn'):
            continue
        try:
            result = restore_remediations_for_connection(
                conn,
                user_email='system:trial_expiry',
                reason=reason,
            )
            results.append({'connectionId': conn['id'], **{
                k: result.get(k) for k in ('revertedCount', 'totalApplied', 'errors', 'message')
            }})
            print(
                f"[OFFBOARDING] restore {conn['id']}: "
                f"{result.get('revertedCount', 0)}/{result.get('totalApplied', 0)}"
            )
        except Exception as e:
            print(f"[OFFBOARDING] restore failed for {conn.get('id')}: {e}")
            results.append({'connectionId': conn.get('id'), 'error': str(e)})
    return results


def purge_tenant_data(tenant_id):
    """Delete ALL data for a tenant across every table + Cognito users."""
    print(f"[PURGE] Starting full purge for tenant {tenant_id}")

    # 1. Get connection IDs (needed to clean scan results + snapshots)
    conn_table = dynamodb.Table(CONNECTIONS_TABLE)
    conn_resp = conn_table.scan(
        FilterExpression=Attr('tenantId').eq(tenant_id)
    )
    connections = conn_resp.get('Items', [])
    connection_ids = [c['id'] for c in connections]

    # 2. Delete scan results for each connection
    scan_table = dynamodb.Table(SCAN_TABLE)
    for conn_id in connection_ids:
        _batch_delete_by_key(scan_table, 'connectionId', conn_id, sort_key='scanId')

    # 3. Delete remediation snapshots for each connection
    snap_table = dynamodb.Table(SNAPSHOTS_TABLE)
    for conn_id in connection_ids:
        _batch_delete_by_key(snap_table, 'connectionId', conn_id, sort_key='sk')

    # 3b. Delete original-state inventory for each connection
    try:
        inv_table = dynamodb.Table(INVENTORY_TABLE)
        for conn_id in connection_ids:
            _batch_delete_by_key(inv_table, 'connectionId', conn_id, sort_key='sk')
    except Exception as e:
        print(f"[PURGE] inventory cleanup non-fatal: {e}")

    # 4. Delete connections
    for conn in connections:
        conn_table.delete_item(Key={'id': conn['id']})

    # 5. Delete audit trail
    audit_table = dynamodb.Table(AUDIT_TABLE)
    _batch_delete_by_key(audit_table, 'tenantId', tenant_id, sort_key='timestamp')

    # 6. Delete invitations
    inv_table = dynamodb.Table(INVITATIONS_TABLE)
    inv_resp = inv_table.scan(FilterExpression=Attr('tenantId').eq(tenant_id))
    for inv in inv_resp.get('Items', []):
        inv_table.delete_item(Key={'token': inv['token']})

    # 7. Delete users + Cognito accounts
    users_table = dynamodb.Table(USERS_TABLE)
    user_resp = users_table.scan(FilterExpression=Attr('tenantId').eq(tenant_id))
    for user in user_resp.get('Items', []):
        email = user['email']
        users_table.delete_item(Key={'email': email})
        _delete_cognito_user(email)

    # 8. Delete tenant record (last)
    tenants_table = dynamodb.Table(TENANTS_TABLE)
    tenants_table.delete_item(Key={'tenantId': tenant_id})

    print(f"[PURGE] Complete for tenant {tenant_id}: "
          f"{len(connections)} connections, {len(user_resp.get('Items', []))} users deleted")


def _batch_delete_by_key(table, pk_name, pk_value, sort_key=None):
    """Query by partition key and batch-delete all matching items."""
    try:
        resp = table.query(KeyConditionExpression=Key(pk_name).eq(pk_value))
        items = resp.get('Items', [])
        with table.batch_writer() as batch:
            for item in items:
                key = {pk_name: item[pk_name]}
                if sort_key and sort_key in item:
                    key[sort_key] = item[sort_key]
                batch.delete_item(Key=key)
        print(f"[PURGE] Deleted {len(items)} items from {table.table_name}")
    except Exception as e:
        print(f"[PURGE] Error deleting from {table.table_name}: {e}")


def _delete_cognito_user(email):
    """Delete a user from the Cognito User Pool by email."""
    if not USER_POOL_ID:
        return
    try:
        resp = cognito.list_users(
            UserPoolId=USER_POOL_ID,
            Filter=f'email = "{email}"',
            Limit=1,
        )
        for user in resp.get('Users', []):
            cognito.admin_delete_user(
                UserPoolId=USER_POOL_ID,
                Username=user['Username'],
            )
            print(f"[PURGE] Deleted Cognito user {email}")
    except Exception as e:
        print(f"[PURGE] Warning: Could not delete Cognito user {email}: {e}")


# ─── Data Export ─────────────────────────────────────────────────────────────

def export_tenant_data(event, context):
    """
    GET /admin/export
    Returns JSON with the tenant's scan results and audit logs.
    Scoped to scan history + audit trail only (compliance evidence).
    """
    try:
        user = get_user_tenant(event)
        if user['role'] != 'Admin':
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Admin role required'})
            }

        tenant_id = user['tenantId']

        # Scan results (via connections)
        conn_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn_resp = conn_table.scan(FilterExpression=Attr('tenantId').eq(tenant_id))
        connections = conn_resp.get('Items', [])

        scan_table = dynamodb.Table(SCAN_TABLE)
        all_scans = []
        for conn in connections:
            resp = scan_table.query(
                KeyConditionExpression=Key('connectionId').eq(conn['id']),
                ScanIndexForward=False,
            )
            for scan in resp.get('Items', []):
                all_scans.append({
                    'connectionName': conn.get('name', conn['id']),
                    'scanId': scan.get('scanId'),
                    'timestamp': scan.get('timestamp'),
                    'score': scan.get('score'),
                    'scanDurationSeconds': scan.get('scanDurationSeconds'),
                    'details': scan.get('details', []),
                })

        # Audit logs
        audit_table = dynamodb.Table(AUDIT_TABLE)
        audit_resp = audit_table.query(
            KeyConditionExpression=Key('tenantId').eq(tenant_id),
            ScanIndexForward=False,
        )
        audit_logs = audit_resp.get('Items', [])

        export = {
            'exportedAt': datetime.now(timezone.utc).isoformat(),
            'tenantId': tenant_id,
            'scanResults': all_scans,
            'auditLogs': audit_logs,
        }

        return {
            'statusCode': 200,
            'headers': {
                **CORS_HEADERS,
                'Content-Type': 'application/json',
                'Content-Disposition': f'attachment; filename="fleetmarshal-export-{tenant_id}.json"',
            },
            'body': json.dumps(export, default=decimal_default)
        }

    except Exception as e:
        print(f"[EXPORT] Error: {e}")
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)})
        }


# ─── Email Helpers ───────────────────────────────────────────────────────────

def _get_admin_emails(tenant_id):
    """Get email addresses for all Admin users in a tenant."""
    users_table = dynamodb.Table(USERS_TABLE)
    resp = users_table.scan(
        FilterExpression=Attr('tenantId').eq(tenant_id) & Attr('role').eq('Admin')
    )
    return [u.get('email') for u in resp.get('Items', []) if u.get('email')]


def _send_email(to_emails, subject, body_html, body_text):
    """Send branded email to a list of recipients."""
    for email in to_emails:
        try:
            ses.send_email(
                Source=f"FleetMarshal <{SENDER_EMAIL}>",
                Destination={'ToAddresses': [email]},
                Message={
                    'Subject': {'Data': subject},
                    'Body': {
                        'Text': {'Data': body_text},
                        'Html': {'Data': body_html},
                    }
                }
            )
            print(f"[OFFBOARDING] Email sent to {email}: {subject}")
        except Exception as e:
            print(f"[OFFBOARDING] Failed to send email to {email}: {e}")


def _send_trial_expired_email(tenant):
    """Send trial expiration + grace period warning email."""
    tenant_id = tenant['tenantId']
    biz_name = tenant.get('businessName', 'your organization')
    admins = _get_admin_emails(tenant_id)
    if not admins:
        return

    subject = "⏳ Your FleetMarshal trial has expired"
    body_html = f"""
    <html>
    <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <div style="background: #fee2e2; border-left: 4px solid #ef4444; padding: 16px; margin-bottom: 16px;">
            <h2 style="color: #991b1b; margin: 0 0 8px 0;">Your Free Trial Has Expired</h2>
            <p style="color: #991b1b; margin: 0;">
                The free trial for <strong>{biz_name}</strong> has ended.
                Your account has been disabled.
            </p>
        </div>
        <p><strong>Your data will be deleted in {GRACE_PERIOD_DAYS} days.</strong></p>
        <p>Before deletion, you can:</p>
        <ul>
            <li><a href="{APP_URL}/admin">Export your scan results and audit logs</a></li>
            <li><a href="{APP_URL}/billing">Open billing</a> to restore full access</li>
        </ul>
        <p>
            <a href="{APP_URL}/billing"
               style="display: inline-block; background: #4f46e5; color: white; padding: 12px 24px;
                      text-decoration: none; border-radius: 6px; font-weight: 600;">
                Open billing
            </a>
        </p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 24px 0;"/>
        <p style="color: #999; font-size: 12px;">This is an automated notification from FleetMarshal.</p>
    </body>
    </html>
    """
    body_text = (
        f"Your FleetMarshal free trial for {biz_name} has expired. "
        f"Your data will be deleted in {GRACE_PERIOD_DAYS} days. "
        f"Export your data or open billing at {APP_URL}/billing"
    )
    _send_email(admins, subject, body_html, body_text)


def _send_data_deleted_email(tenant, admin_emails):
    """Send final notification that tenant data has been purged."""
    biz_name = tenant.get('businessName', 'your organization')
    if not admin_emails:
        return

    subject = "🗑️ Your FleetMarshal data has been deleted"
    body_html = f"""
    <html>
    <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <div style="background: #f3f4f6; border-left: 4px solid #6b7280; padding: 16px; margin-bottom: 16px;">
            <h2 style="color: #374151; margin: 0 0 8px 0;">Data Deletion Complete</h2>
            <p style="color: #374151; margin: 0;">
                All data for <strong>{biz_name}</strong> has been permanently deleted
                following the {GRACE_PERIOD_DAYS}-day grace period.
            </p>
        </div>
        <p>This includes all scan results, audit logs, connections, and user accounts.</p>
        <p>If you'd like to use FleetMarshal again in the future, you can
           <a href="{APP_URL}">sign up for a new account</a>.</p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 24px 0;"/>
        <p style="color: #999; font-size: 12px;">This is an automated notification from FleetMarshal.</p>
    </body>
    </html>
    """
    body_text = (
        f"All data for {biz_name} has been permanently deleted "
        f"following the {GRACE_PERIOD_DAYS}-day grace period. "
        f"Sign up again at {APP_URL} if you'd like to use FleetMarshal in the future."
    )
    _send_email(admin_emails, subject, body_html, body_text)
