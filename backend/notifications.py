"""
Notification Handler — Sends email alerts when compliance scores drop below threshold.
Triggered by scheduled scans or can be called after manual scans.
"""
import json
import os
import boto3

ses = boto3.client('ses')
dynamodb = boto3.resource('dynamodb')

NOTIFICATION_THRESHOLD = int(os.environ.get('NOTIFICATION_THRESHOLD', '80'))
USERS_TABLE = os.environ.get('USERS_TABLE', 'fleetmarshal-users-dev')
TENANTS_TABLE = os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev')
SENDER_EMAIL = os.environ.get('SENDER_EMAIL', 'noreply@example.com')
tenants_table = dynamodb.Table(TENANTS_TABLE)


def _get_admin_emails(tenant_id):
    """Get email addresses for all Admin users in a tenant."""
    table = dynamodb.Table(USERS_TABLE)
    response = table.scan(
        FilterExpression='tenantId = :t AND #r = :role',
        ExpressionAttributeNames={'#r': 'role'},
        ExpressionAttributeValues={':t': tenant_id, ':role': 'Admin'}
    )
    return [u.get('email') for u in response.get('Items', []) if u.get('email')]


def _send_alert_email(to_emails, connection_name, score, threshold):
    """Send a compliance alert email via SES."""
    subject = f"⚠️ FleetMarshal Alert: {connection_name} compliance dropped to {score}%"
    body_html = f"""
    <html>
    <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <div style="background: #f8d7da; border-left: 4px solid #dc3545; padding: 16px; margin-bottom: 16px;">
            <h2 style="color: #721c24; margin: 0 0 8px 0;">Compliance Score Alert</h2>
            <p style="color: #721c24; margin: 0;">
                <strong>{connection_name}</strong> has a compliance score of <strong>{score}%</strong>,
                which is below the threshold of {threshold}%.
            </p>
        </div>
        <p>Please review the compliance details in the <a href="https://example.com">FleetMarshal Dashboard</a>.</p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 24px 0;"/>
        <p style="color: #999; font-size: 12px;">This is an automated alert from FleetMarshal.</p>
    </body>
    </html>
    """
    body_text = (
        f"Compliance Alert: {connection_name} scored {score}% "
        f"(threshold: {threshold}%). Please review in the FleetMarshal Dashboard."
    )

    for email in to_emails:
        try:
            ses.send_email(
                Source=SENDER_EMAIL,
                Destination={'ToAddresses': [email]},
                Message={
                    'Subject': {'Data': subject},
                    'Body': {
                        'Text': {'Data': body_text},
                        'Html': {'Data': body_html}
                    }
                }
            )
            print(f"Alert sent to {email}")
        except Exception as e:
            print(f"Failed to send email to {email}: {e}")


def check_and_notify(tenant_id, connection_name, score):
    """
    Check if score is below threshold and send notifications if so.
    Called from scheduled_scan.py and optionally from scan.py after manual scans.
    Respects the tenant's notificationsEnabled preference (default: off).
    """
    # Check tenant notification preference (opt-in)
    try:
        tenant = tenants_table.get_item(Key={'tenantId': tenant_id}).get('Item', {})
    except Exception as e:
        print(f"Error fetching tenant {tenant_id} for notification check: {e}")
        tenant = {}
    if not tenant.get('notificationsEnabled', False):
        print(f"Notifications disabled for tenant {tenant_id} — skipping alert")
        return False

    if score >= NOTIFICATION_THRESHOLD:
        return False  # No alert needed

    admin_emails = _get_admin_emails(tenant_id)
    if not admin_emails:
        print(f"No admin emails found for tenant {tenant_id}")
        return False

    _send_alert_email(admin_emails, connection_name, score, NOTIFICATION_THRESHOLD)
    print(f"Alert sent for {connection_name} (score: {score}%, threshold: {NOTIFICATION_THRESHOLD}%)")
    return True
