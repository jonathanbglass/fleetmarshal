"""
Report Usage — Nightly scheduled Lambda that reports peak account counts to Stripe.

Scans all tenants with active Stripe subscriptions and reports the number of
connected AWS accounts as metered usage to Stripe Billing Meters.
"""
import json
import os
import time
import stripe
import boto3
from common.billing_flag import billing_enabled

stripe.api_key = os.environ.get('STRIPE_SECRET_KEY', '')

dynamodb = boto3.resource('dynamodb')
tenants_table = dynamodb.Table(os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev'))
connections_table = dynamodb.Table(os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev'))

STRIPE_METER_EVENT_NAME = os.environ.get('STRIPE_METER_EVENT_NAME', 'aws_accounts')


def _count_accounts_for_tenant(tenant_id):
    """Count total connected AWS accounts for a tenant."""
    resp = connections_table.scan(
        FilterExpression='tenantId = :tid',
        ExpressionAttributeValues={':tid': tenant_id}
    )
    total = 0
    for conn in resp.get('Items', []):
        # Use totalAccounts (discovered accounts) as the usage metric
        total += int(conn.get('totalAccounts', 0))
    return total


def handler(event, context):
    """
    Nightly scheduled handler — report metered usage to Stripe.
    """
    if not billing_enabled():
        print("[REPORT USAGE] Billing is turned off. Skipping.")
        return {"reported": 0, "billing": "disabled"}
    print("[REPORT USAGE] Starting nightly usage report")

    # Scan for all tenants with active Stripe subscriptions
    resp = tenants_table.scan()
    tenants = resp.get('Items', [])
    while 'LastEvaluatedKey' in resp:
        resp = tenants_table.scan(ExclusiveStartKey=resp['LastEvaluatedKey'])
        tenants.extend(resp.get('Items', []))

    reported = 0
    errors = 0

    for tenant in tenants:
        subscription_id = tenant.get('stripeSubscriptionId')
        customer_id = tenant.get('stripeCustomerId')
        tenant_id = tenant.get('tenantId')

        if not subscription_id or not customer_id:
            continue  # Skip tenants without active Stripe subscriptions

        # Count accounts
        account_count = _count_accounts_for_tenant(tenant_id)
        if account_count == 0:
            continue  # No usage to report

        try:
            # Report usage via Stripe Billing Meter Events
            stripe.billing.MeterEvent.create(
                event_name=STRIPE_METER_EVENT_NAME,
                payload={
                    'value': str(account_count),
                    'stripe_customer_id': customer_id,
                },
                timestamp=int(time.time()),
            )
            print(f"[REPORT USAGE] Tenant {tenant_id}: reported {account_count} accounts")
            reported += 1
        except Exception as e:
            print(f"[REPORT USAGE] Error reporting for tenant {tenant_id}: {e}")
            errors += 1

    print(f"[REPORT USAGE] Complete. Reported: {reported}, Errors: {errors}")
    return {
        'statusCode': 200,
        'body': json.dumps({
            'message': 'Usage reporting complete',
            'reported': reported,
            'errors': errors,
        })
    }
