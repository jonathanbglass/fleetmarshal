"""
Cost Tracker — Nightly Cost Explorer snapshot + Admin cost summary API.

Tracks FleetMarshal's AWS costs per service and provides unit economics
(cost per tenant, cost per account, margin) for internal analytics.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import boto3
from common.utils import get_user_tenant
from common.encoders import decimal_default

dynamodb = boto3.resource('dynamodb')
ce_client = boto3.client('ce')

COST_TABLE = os.environ.get('COST_SNAPSHOTS_TABLE', 'fleetmarshal-cost-snapshots-dev')
TENANTS_TABLE = os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
SCAN_TABLE = os.environ.get('SCAN_RESULTS_TABLE', 'fleetmarshal-scan-results-dev')
PLATFORM_ADMIN_EMAILS = [
    email.strip().lower()
    for email in os.environ.get('PLATFORM_ADMIN_EMAILS', '').split(',')
    if email.strip()
]

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}

# Services relevant to FleetMarshal costs
TRACKED_SERVICES = [
    'AWS Lambda',
    'Amazon DynamoDB',
    'Amazon API Gateway',
    'AWS Security Token Service',
    'Amazon Simple Email Service',
    'Amazon CloudWatch',
    'Amazon Cognito',
    'Amazon S3',
]


def handler(event, context):
    """
    Nightly scheduled handler — snapshot AWS costs from Cost Explorer.
    Runs at cron(0 7 * * ? *) = 2am EST.
    """
    print("[COST TRACKER] Starting nightly cost snapshot")

    today = datetime.now(timezone.utc).date()
    yesterday = today - timedelta(days=1)

    try:
        response = ce_client.get_cost_and_usage(
            TimePeriod={
                'Start': str(yesterday),
                'End': str(today),
            },
            Granularity='DAILY',
            Metrics=['UnblendedCost'],
            GroupBy=[
                {'Type': 'DIMENSION', 'Key': 'SERVICE'},
            ],
        )

        by_service = {}
        total_cost = 0.0

        for result in response.get('ResultsByTime', []):
            for group in result.get('Groups', []):
                service_name = group['Keys'][0]
                amount = float(group['Metrics']['UnblendedCost']['Amount'])
                if amount > 0.001:  # Ignore sub-penny costs
                    by_service[service_name] = round(amount, 4)
                    total_cost += amount

        total_cost = round(total_cost, 4)

        # Store snapshot
        cost_table = dynamodb.Table(COST_TABLE)
        cost_table.put_item(Item={
            'date': str(yesterday),
            'totalCost': Decimal(str(total_cost)),
            'byService': {k: Decimal(str(v)) for k, v in by_service.items()},
            'capturedAt': int(time.time()),
        })

        print(f"[COST TRACKER] Snapshot saved: {yesterday} = ${total_cost:.4f} across {len(by_service)} services")

        return {
            'statusCode': 200,
            'body': json.dumps({
                'date': str(yesterday),
                'totalCost': total_cost,
                'services': len(by_service),
            })
        }

    except Exception as e:
        print(f"[COST TRACKER] Error: {e}")
        return {
            'statusCode': 500,
            'body': json.dumps({'error': str(e)})
        }


def get_cost_summary(event, context):
    """
    GET /admin/costs
    Returns 30-day cost history, tenant metrics, and unit economics.
    Admin-only endpoint.
    """
    try:
        user = get_user_tenant(event)
        if user['email'].lower() not in PLATFORM_ADMIN_EMAILS:
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Platform admin access required'})
            }

        # 1. Cost data — last 30 days
        cost_table = dynamodb.Table(COST_TABLE)
        today = datetime.now(timezone.utc).date()
        start_date = today - timedelta(days=30)

        # Scan for last 30 days (small table, scan is fine)
        cost_resp = cost_table.scan()
        all_snapshots = cost_resp.get('Items', [])
        daily_costs = sorted(
            [s for s in all_snapshots if s.get('date', '') >= str(start_date)],
            key=lambda x: x['date']
        )

        monthly_total = sum(float(s.get('totalCost', 0)) for s in daily_costs)

        # Aggregate service totals
        service_totals = {}
        for s in daily_costs:
            for svc, cost in (s.get('byService') or {}).items():
                service_totals[svc] = service_totals.get(svc, 0) + float(cost)
        service_totals = {k: round(v, 2) for k, v in sorted(
            service_totals.items(), key=lambda x: -x[1]
        )}

        # 2. Tenant metrics
        tenants_table = dynamodb.Table(TENANTS_TABLE)
        tenants_resp = tenants_table.scan()
        tenants = tenants_resp.get('Items', [])
        total_tenants = len(tenants)
        pro_tenants = sum(1 for t in tenants if t.get('tier') == 'pro')
        trial_tenants = sum(1 for t in tenants if t.get('tier') == 'free_trial')

        # 3. Connection/account metrics
        connections_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn_resp = connections_table.scan()
        connections = conn_resp.get('Items', [])
        total_accounts = sum(int(c.get('totalAccounts', 0)) for c in connections)
        total_connections = len(connections)

        # Scan duration metrics (from connection records)
        durations = [
            float(c.get('lastScanDuration', 0))
            for c in connections if c.get('lastScanDuration')
        ]
        avg_scan_duration = round(sum(durations) / len(durations), 1) if durations else 0

        cost_per_account = round(monthly_total / total_accounts, 2) if total_accounts > 0 else 0

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'costs': {
                    'monthlyTotal': round(monthly_total, 2),
                    'dailyCosts': [
                        {'date': s['date'], 'total': float(s.get('totalCost', 0))}
                        for s in daily_costs
                    ],
                    'byService': service_totals,
                },
                'tenants': {
                    'total': total_tenants,
                    'pro': pro_tenants,
                    'trial': trial_tenants,
                },
                'usage': {
                    'totalConnections': total_connections,
                    'totalAccounts': total_accounts,
                    'avgScanDurationSeconds': avg_scan_duration,
                },
                'unitEconomics': {
                    'costPerAccount': cost_per_account,
                },
            }, default=decimal_default)
        }

    except Exception as e:
        print(f"[COST TRACKER] Error in get_cost_summary: {e}")
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)})
        }
