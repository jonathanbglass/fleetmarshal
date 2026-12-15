"""
Stripe Billing Handlers — Checkout, Portal, and Status endpoints.

All endpoints require Cognito authentication (except webhook, see billing_webhook.py).
Uses Stripe test mode keys for dev environment.
"""
import json
import os
import stripe
import boto3
from common.billing_flag import billing_disabled_response, billing_enabled
from common.utils import get_user_tenant

stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')

dynamodb = boto3.resource('dynamodb')
tenants_table = dynamodb.Table(os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev'))
connections_table = dynamodb.Table(os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev'))

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}

STRIPE_PRICE_ID = os.environ.get('STRIPE_PRICE_ID', '')
APP_URL = os.environ.get('APP_URL', 'https://example.com')


def create_checkout_session(event, context):
    """
    POST /billing/subscribe
    Creates a Stripe Checkout Session with a 30-day trial for the metered price.
    Returns the checkout URL for the frontend to redirect to.
    """
    if not billing_enabled():
        return billing_disabled_response(CORS_HEADERS)
    try:
        user = get_user_tenant(event)
        if user['role'] != 'Admin':
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Admin role required to manage billing'})
            }

        tenant_id = user['tenantId']

        # Check if tenant already has a Stripe customer
        tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
        tenant = tenant_resp.get('Item', {})
        stripe_customer_id = tenant.get('stripeCustomerId')

        # Create or retrieve Stripe customer
        if not stripe_customer_id:
            customer = stripe.Customer.create(
                email=user['email'],
                metadata={'tenantId': tenant_id}
            )
            stripe_customer_id = customer.id
            # Save customer ID to tenant
            tenants_table.update_item(
                Key={'tenantId': tenant_id},
                UpdateExpression='SET stripeCustomerId = :cid',
                ExpressionAttributeValues={':cid': stripe_customer_id}
            )

        # Create checkout session
        session = stripe.checkout.Session.create(
            customer=stripe_customer_id,
            payment_method_types=['card'],
            line_items=[{
                'price': STRIPE_PRICE_ID,
            }],
            mode='subscription',
            subscription_data={
                'trial_period_days': 30,
                'metadata': {'tenantId': tenant_id},
            },
            success_url=f'{APP_URL}/billing?session_id={{CHECKOUT_SESSION_ID}}&status=success',
            cancel_url=f'{APP_URL}/billing?status=cancelled',
            metadata={'tenantId': tenant_id},
        )

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'checkoutUrl': session.url,
                'sessionId': session.id,
            })
        }
    except Exception as e:
        print(f"[BILLING] Error creating checkout session: {e}")
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)})
        }


def create_portal_session(event, context):
    """
    POST /billing/portal
    Creates a Stripe Customer Portal session for managing subscription.
    Returns the portal URL.
    """
    if not billing_enabled():
        return billing_disabled_response(CORS_HEADERS)
    try:
        user = get_user_tenant(event)
        if user['role'] != 'Admin':
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Admin role required to manage billing'})
            }

        tenant_id = user['tenantId']
        tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
        tenant = tenant_resp.get('Item', {})
        stripe_customer_id = tenant.get('stripeCustomerId')

        if not stripe_customer_id:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'No billing account found. Please subscribe first.'})
            }

        session = stripe.billing_portal.Session.create(
            customer=stripe_customer_id,
            return_url=f'{APP_URL}/billing',
        )

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({'portalUrl': session.url})
        }
    except Exception as e:
        print(f"[BILLING] Error creating portal session: {e}")
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)})
        }


def get_billing_status(event, context):
    """
    GET /billing/status
    Returns billing status: tier, trial info, subscription status, account usage.
    """
    if not billing_enabled():
        return billing_disabled_response(CORS_HEADERS)
    try:
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
        tenant = tenant_resp.get('Item', {})

        # Count connected accounts
        conn_resp = connections_table.scan(
            FilterExpression='tenantId = :tid',
            ExpressionAttributeValues={':tid': tenant_id}
        )
        account_count = 0
        for conn in conn_resp.get('Items', []):
            account_count += int(conn.get('totalAccounts', 0) or conn.get('reachableAccounts', 0))

        # Calculate trial info
        import time
        trial_ends_at = tenant.get('trialEndsAt', 0)
        now = int(time.time())
        trial_days_remaining = max(0, (int(trial_ends_at) - now) // 86400) if trial_ends_at else 0
        trial_expired = now > int(trial_ends_at) if trial_ends_at else False

        tier = tenant.get('tier', 'free_trial')
        subscription_id = tenant.get('stripeSubscriptionId')
        subscription_status = None

        # Fetch live subscription status from Stripe if available
        if subscription_id:
            try:
                sub = stripe.Subscription.retrieve(subscription_id)
                subscription_status = sub.status  # active, trialing, past_due, canceled, etc.
            except Exception:
                subscription_status = 'unknown'

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'tier': tier,
                'trialEndsAt': int(trial_ends_at) if trial_ends_at else None,
                'trialDaysRemaining': trial_days_remaining,
                'trialExpired': trial_expired,
                'subscriptionStatus': subscription_status,
                'hasSubscription': bool(subscription_id),
                'accountCount': account_count,
            })
        }
    except Exception as e:
        print(f"[BILLING] Error getting billing status: {e}")
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)})
        }
