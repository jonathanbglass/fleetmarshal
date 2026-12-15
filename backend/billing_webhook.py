"""
Stripe Webhook Handler — Processes subscription lifecycle events.

This endpoint is UNAUTHENTICATED (no Cognito). Security is provided by
Stripe signature verification using the webhook signing secret.
"""
import json
import os
import stripe
import boto3
from common.billing_flag import billing_disabled_response, billing_enabled
from common.logger import get_logger

log = get_logger(__name__)

stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')
WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')

dynamodb = boto3.resource('dynamodb')
tenants_table = dynamodb.Table(os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev'))

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}


def _find_tenant_by_customer_id(customer_id):
    """Find tenant by stripeCustomerId."""
    resp = tenants_table.scan(
        FilterExpression='stripeCustomerId = :cid',
        ExpressionAttributeValues={':cid': customer_id}
    )
    items = resp.get('Items', [])
    return items[0] if items else None


def handler(event, context):
    """
    POST /billing/webhook
    Stripe webhook handler — unauthenticated, verified by signature.
    """
    if not billing_enabled():
        return billing_disabled_response(CORS_HEADERS)
    body = event.get('body', '')
    sig_header = event.get('headers', {}).get('Stripe-Signature') or \
                 event.get('headers', {}).get('stripe-signature', '')

    # Verify webhook signature
    try:
        stripe_event = stripe.Webhook.construct_event(
            body, sig_header, WEBHOOK_SECRET
        )
    except ValueError:
        log.warning("billing webhook invalid payload")
        return {'statusCode': 400, 'headers': CORS_HEADERS, 'body': json.dumps({'error': 'Invalid payload'})}
    except stripe.error.SignatureVerificationError:
        log.warning("billing webhook invalid signature")
        return {'statusCode': 400, 'headers': CORS_HEADERS, 'body': json.dumps({'error': 'Invalid signature'})}

    event_type = stripe_event['type']
    data = stripe_event['data']['object']
    log.info("billing webhook received", eventType=event_type)

    try:
        if event_type == 'checkout.session.completed':
            _handle_checkout_completed(data)

        elif event_type == 'invoice.paid':
            _handle_invoice_paid(data)

        elif event_type == 'customer.subscription.deleted':
            _handle_subscription_deleted(data)

        elif event_type == 'customer.subscription.updated':
            _handle_subscription_updated(data)

        elif event_type == 'customer.subscription.trial_will_end':
            _handle_trial_ending(data)

        else:
            log.info("billing webhook unhandled event", eventType=event_type)

    except Exception as e:
        log.exception("billing webhook processing failed", eventType=event_type, error=str(e))
        # Return 200 anyway to prevent Stripe from retrying indefinitely
        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({'received': True, 'error': str(e)})
        }

    return {
        'statusCode': 200,
        'headers': CORS_HEADERS,
        'body': json.dumps({'received': True})
    }


def _handle_checkout_completed(session):
    """Checkout completed — link subscription to tenant, upgrade tier to pro."""
    customer_id = session.get('customer')
    subscription_id = session.get('subscription')
    tenant_id = session.get('metadata', {}).get('tenantId')

    if not tenant_id:
        # Try to find tenant by customer ID
        tenant = _find_tenant_by_customer_id(customer_id)
        if tenant:
            tenant_id = tenant['tenantId']

    if not tenant_id:
        print(f"[WEBHOOK] checkout.session.completed: Could not find tenant for customer {customer_id}")
        return

    print(f"[WEBHOOK] Upgrading tenant {tenant_id} to pro (subscription: {subscription_id})")
    tenants_table.update_item(
        Key={'tenantId': tenant_id},
        UpdateExpression='SET tier = :t, stripeSubscriptionId = :sid, stripeCustomerId = :cid',
        ExpressionAttributeValues={
            ':t': 'pro',
            ':sid': subscription_id,
            ':cid': customer_id,
        }
    )


def _handle_invoice_paid(invoice):
    """Invoice paid — ensure tenant stays on pro tier."""
    customer_id = invoice.get('customer')
    tenant = _find_tenant_by_customer_id(customer_id)
    if tenant and tenant.get('tier') != 'pro':
        print(f"[WEBHOOK] Re-activating tenant {tenant['tenantId']} to pro after invoice paid")
        tenants_table.update_item(
            Key={'tenantId': tenant['tenantId']},
            UpdateExpression='SET tier = :t',
            ExpressionAttributeValues={':t': 'pro'}
        )


def _handle_subscription_deleted(subscription):
    """Subscription canceled or expired — revert to free_trial."""
    customer_id = subscription.get('customer')
    tenant = _find_tenant_by_customer_id(customer_id)
    if tenant:
        print(f"[WEBHOOK] Downgrading tenant {tenant['tenantId']} to free_trial (subscription deleted)")
        tenants_table.update_item(
            Key={'tenantId': tenant['tenantId']},
            UpdateExpression='SET tier = :t REMOVE stripeSubscriptionId',
            ExpressionAttributeValues={':t': 'free_trial'}
        )


def _handle_subscription_updated(subscription):
    """Subscription updated — sync status."""
    status = subscription.get('status')
    customer_id = subscription.get('customer')
    tenant = _find_tenant_by_customer_id(customer_id)
    if tenant:
        new_tier = 'pro' if status in ('active', 'trialing') else 'free_trial'
        print(f"[WEBHOOK] Subscription updated for {tenant['tenantId']}: status={status}, tier={new_tier}")
        tenants_table.update_item(
            Key={'tenantId': tenant['tenantId']},
            UpdateExpression='SET tier = :t',
            ExpressionAttributeValues={':t': new_tier}
        )


def _handle_trial_ending(subscription):
    """Trial ending soon (3 days) — send email notification via SES."""
    customer_id = subscription.get('customer')
    tenant = _find_tenant_by_customer_id(customer_id)
    if not tenant:
        print(f"[WEBHOOK] trial_will_end: Could not find tenant for customer {customer_id}")
        return

    tenant_id = tenant['tenantId']
    business_name = tenant.get('businessName', 'your organization')
    print(f"[WEBHOOK] Trial ending soon for tenant {tenant_id}")

    # Find admin emails for this tenant
    users_table = dynamodb.Table(os.environ.get('USERS_TABLE', 'fleetmarshal-users-dev'))
    resp = users_table.scan(
        FilterExpression='tenantId = :t AND #r = :role',
        ExpressionAttributeNames={'#r': 'role'},
        ExpressionAttributeValues={':t': tenant_id, ':role': 'Admin'}
    )
    admin_emails = [u.get('email') for u in resp.get('Items', []) if u.get('email')]

    if not admin_emails:
        print(f"[WEBHOOK] No admin emails found for tenant {tenant_id}")
        return

    sender = os.environ.get('SENDER_EMAIL', 'noreply@example.com')
    app_url = os.environ.get('APP_URL', 'https://example.com')

    subject = f"⏰ Your FleetMarshal trial ends in 3 days"
    body_html = f"""
    <html>
    <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
        <div style="background: #fef3cd; border-left: 4px solid #f59e0b; padding: 16px; margin-bottom: 16px;">
            <h2 style="color: #92400e; margin: 0 0 8px 0;">Your Free Trial Is Ending Soon</h2>
            <p style="color: #92400e; margin: 0;">
                The free trial for <strong>{business_name}</strong> will expire in <strong>3 days</strong>.
            </p>
        </div>
        <p>After your trial ends, you'll lose access to:</p>
        <ul>
            <li>Auto-remediation across all accounts</li>
            <li>Revert capabilities</li>
            <li>Security baseline deployment</li>
        </ul>
        <p>
            <a href="{app_url}/billing"
               style="display: inline-block; background: #4f46e5; color: white; padding: 12px 24px;
                      text-decoration: none; border-radius: 6px; font-weight: 600;">
                Open billing
            </a>
        </p>
        <p style="color: #666; font-size: 14px; margin-top: 16px;">
            Monitoring and compliance scanning will continue on the free tier.
        </p>
        <hr style="border: none; border-top: 1px solid #eee; margin: 24px 0;"/>
        <p style="color: #999; font-size: 12px;">This is an automated notification from FleetMarshal.</p>
    </body>
    </html>
    """
    body_text = (
        f"Your FleetMarshal free trial for {business_name} ends in 3 days. "
        f"Open billing at {app_url}/billing to keep auto-remediation and revert capabilities."
    )

    ses = boto3.client('ses')
    for email in admin_emails:
        try:
            ses.send_email(
                Source=f"FleetMarshal <{sender}>",
                Destination={'ToAddresses': [email]},
                Message={
                    'Subject': {'Data': subject},
                    'Body': {
                        'Text': {'Data': body_text},
                        'Html': {'Data': body_html}
                    }
                }
            )
            print(f"[WEBHOOK] Trial ending email sent to {email}")
        except Exception as e:
            print(f"[WEBHOOK] Failed to send trial ending email to {email}: {e}")

