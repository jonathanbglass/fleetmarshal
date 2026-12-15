"""
platform_admin.py — Platform-level admin endpoints.

GET /platform/customers
    Returns all FleetMarshal customer organizations with metadata.
    Restricted to PLATFORM_ADMIN_EMAILS only.
"""
import json
import os

import boto3
from common.utils import get_user_tenant
from common.encoders import decimal_default

dynamodb = boto3.resource('dynamodb')

TENANTS_TABLE = os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev')
USERS_TABLE = os.environ.get('USERS_TABLE', 'fleetmarshal-users-dev')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
PLATFORM_ADMIN_EMAILS = [
    email.strip().lower()
    for email in os.environ.get('PLATFORM_ADMIN_EMAILS', '').split(',')
    if email.strip()
]

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}


def _require_platform_admin(event):
    """Extract caller email and enforce platform admin allowlist.
    Returns email on success, raises Exception on failure."""
    user = get_user_tenant(event)
    if user['email'].lower() not in PLATFORM_ADMIN_EMAILS:
        raise PermissionError('Platform admin access required')
    return user['email']


def get_customers(event, context):
    """
    GET /platform/customers

    Returns all tenants with their admin users, connection counts,
    account counts, tier, and signup date. Platform admins only.
    """
    try:
        _require_platform_admin(event)
    except PermissionError as e:
        return {
            'statusCode': 403,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }
    except Exception as e:
        return {
            'statusCode': 401,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }

    try:
        tenants_table = dynamodb.Table(TENANTS_TABLE)
        users_table = dynamodb.Table(USERS_TABLE)
        connections_table = dynamodb.Table(CONNECTIONS_TABLE)

        # 1. Scan all tenants
        tenants_resp = tenants_table.scan()
        tenants = {t['tenantId']: t for t in tenants_resp.get('Items', [])}

        # 2. Scan all users — group by tenantId
        users_resp = users_table.scan()
        users_by_tenant: dict[str, list] = {}
        for u in users_resp.get('Items', []):
            tid = u.get('tenantId')
            if tid:
                users_by_tenant.setdefault(tid, []).append(u)

        # 3. Scan all connections — group by tenantId
        conn_resp = connections_table.scan()
        conns_by_tenant: dict[str, list] = {}
        for c in conn_resp.get('Items', []):
            tid = c.get('tenantId')
            if tid:
                conns_by_tenant.setdefault(tid, []).append(c)

        # 4. Assemble customer records
        customers = []
        for tenant_id, tenant in tenants.items():
            members = users_by_tenant.get(tenant_id, [])
            connections = conns_by_tenant.get(tenant_id, [])

            # Admin emails for this org
            admin_emails = sorted(
                u['email'] for u in members if u.get('role') == 'Admin'
            )

            total_accounts = sum(
                int(c.get('totalAccounts', 0)) for c in connections
            )

            # Most recent scan timestamp across all connections
            last_scans = [
                c.get('lastScannedAt') or c.get('updatedAt', 0)
                for c in connections if c.get('lastScannedAt') or c.get('updatedAt')
            ]
            last_scan_at = max(last_scans) if last_scans else None

            customers.append({
                'tenantId': tenant_id,
                'businessName': tenant.get('businessName', 'Unnamed Organization'),
                'tier': tenant.get('tier', 'free_trial'),
                'createdAt': tenant.get('createdAt'),
                'memberCount': len(members),
                'adminEmails': admin_emails,
                'connectionCount': len(connections),
                'totalAccounts': total_accounts,
                'lastScanAt': last_scan_at,
            })

        # Sort: Pro first, then by signup date descending
        tier_order = {'pro': 0, 'free_trial': 1, 'disabled': 2}
        customers.sort(key=lambda c: (
            tier_order.get(c['tier'], 9),
            -(c.get('createdAt') or 0),
        ))

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'customers': customers,
                'total': len(customers),
                'pro': sum(1 for c in customers if c['tier'] == 'pro'),
                'trial': sum(1 for c in customers if c['tier'] == 'free_trial'),
                'disabled': sum(1 for c in customers if c['tier'] == 'disabled'),
            }, default=decimal_default),
        }

    except Exception as e:
        print(f'[PLATFORM ADMIN] get_customers error: {e}')
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }
