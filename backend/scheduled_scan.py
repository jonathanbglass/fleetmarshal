"""
Scheduled Scan Handler — Triggered by EventBridge every 24 hours.

Iterates all connections across all tenants and triggers a compliance scan
for each one. Uses the same scan_all_accounts() engine as manual scans
to ensure identical compliance results.
"""
import json
import os
import boto3
import uuid
import time
from common.aws_lib import assume_role, get_all_accounts
from common.scanners import scan_all_accounts
from common.audit import log_action
from notifications import check_and_notify

dynamodb = boto3.resource('dynamodb')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
SCAN_RESULTS_TABLE = os.environ.get('SCAN_RESULTS_TABLE', 'fleetmarshal-scan-results-dev')
APPROVED_SETTINGS_TABLE = os.environ.get('APPROVED_SETTINGS_TABLE', 'fleetmarshal-approved-settings-dev')


def _load_approved_settings():
    """Load all approved settings from DynamoDB."""
    table = dynamodb.Table(APPROVED_SETTINGS_TABLE)
    resp = table.scan()
    return resp.get('Items', [])


def _run_scan_for_connection(conn, approved_settings):
    """
    Run a compliance scan for a single connection.
    Uses scan_all_accounts() — the same engine as manual scans (scan.py).
    """
    connection_id = conn['id']
    role_arn = conn.get('roleArn')
    external_id = conn.get('externalId')

    # Assume management role
    mgmt_session = assume_role(role_arn, external_id)

    # Fetch all accounts (same as scan.py's eager fetch)
    cached_accounts = get_all_accounts(mgmt_session)
    found_total_accounts = len(cached_accounts)
    print(f"  Total Accounts in Org: {found_total_accounts}")

    # Backfill org ID if possible
    discovered_org_id = None
    try:
        org_resp = mgmt_session.client('organizations').describe_organization()
        discovered_org_id = org_resp['Organization']['Id']
    except Exception as e:
        print(f"  Could not fetch org ID: {e}")

    # Run all 16 security checks across all accounts (same as scan.py)
    member_role_template = "arn:aws:iam::{account_id}:role/FleetMarshal-SecurityRemediation"
    scan_findings, reachable_accounts = scan_all_accounts(
        mgmt_session, cached_accounts, member_role_template
    )
    print(f"  Reachable: {reachable_accounts}/{found_total_accounts}")

    # Build results from scan findings (same logic as scan.py lines 376-386)
    results = []
    for setting in approved_settings:
        sid = setting['id']
        finding = scan_findings.get(sid, {"compliant": False, "findings": ['Not checked']})
        results.append({
            "id": sid,
            "status": "Compliant" if finding["compliant"] else "Non-Compliant",
            "findings": finding.get("findings", []),
            "totalAccounts": found_total_accounts,
            "reachableAccounts": reachable_accounts
        })

    compliant_count = len([r for r in results if r['status'] == 'Compliant'])
    total_count = len(results)
    score = int((compliant_count / total_count) * 100) if total_count > 0 else 0

    scan_timestamp = int(time.time())
    scan_id = f"scan-{scan_timestamp}-{str(uuid.uuid4())}"

    scan_record = {
        "connectionId": connection_id,
        "scanId": scan_id,
        "scanType": "scheduled",
        "timestamp": scan_timestamp,
        "score": score,
        "details": results
    }

    # Save scan result
    results_table = dynamodb.Table(SCAN_RESULTS_TABLE)
    results_table.put_item(Item=scan_record)

    # Update connection metadata (matching scan.py's update fields)
    conn_table = dynamodb.Table(CONNECTIONS_TABLE)
    update_expr = "set lastScan = :t, complianceScore = :s, totalAccounts = :ta, reachableAccounts = :ra, scanStatus = :done"
    expr_values = {
        ':t': scan_timestamp,
        ':s': score,
        ':ta': found_total_accounts,
        ':ra': reachable_accounts,
        ':done': 'complete'
    }
    if discovered_org_id:
        update_expr += ", orgId = :oid"
        expr_values[':oid'] = discovered_org_id
    conn_table.update_item(
        Key={'id': connection_id},
        UpdateExpression=update_expr,
        ExpressionAttributeValues=expr_values
    )

    try:
        log_action(
            tenant_id=conn.get('tenantId'),
            connection_id=connection_id,
            action='scan_completed',
            details={
                'scanId': scan_id,
                'scanType': 'scheduled',
                'score': score,
                'totalAccounts': found_total_accounts,
                'reachableAccounts': reachable_accounts,
            },
            user_email='system',
            result='success',
            category='scan',
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log scheduled scan: {e}")

    return score


def handler(event, context):
    """
    EventBridge scheduled handler. Scans all connections.
    """
    print("[SCHEDULED SCAN] Starting scheduled scan run")

    table = dynamodb.Table(CONNECTIONS_TABLE)

    # Scan entire table (all tenants — system-level operation)
    connections = []
    response = table.scan()
    connections.extend(response.get('Items', []))
    while 'LastEvaluatedKey' in response:
        response = table.scan(ExclusiveStartKey=response['LastEvaluatedKey'])
        connections.extend(response.get('Items', []))

    print(f"[SCHEDULED SCAN] Found {len(connections)} connections")

    approved_settings = _load_approved_settings()
    scan_summary = []

    for conn in connections:
        conn_id = conn['id']
        conn_name = conn.get('name', conn_id)
        print(f"[SCHEDULED SCAN] Scanning: {conn_name} ({conn_id})")

        try:
            score = _run_scan_for_connection(conn, approved_settings)
            scan_summary.append({
                'connectionId': conn_id,
                'name': conn_name,
                'score': score,
                'status': 'success'
            })
            print(f"[SCHEDULED SCAN] {conn_name}: {score}% compliant")

            # Send notification if score is below threshold
            tenant_id = conn.get('tenantId')
            if tenant_id:
                try:
                    check_and_notify(tenant_id, conn_name, score)
                except Exception as ne:
                    print(f"[SCHEDULED SCAN] Notification failed for {conn_name}: {ne}")

        except Exception as e:
            print(f"[SCHEDULED SCAN] Failed for {conn_name}: {str(e)}")
            scan_summary.append({
                'connectionId': conn_id,
                'name': conn_name,
                'status': 'error',
                'error': str(e)
            })
            try:
                log_action(
                    tenant_id=conn.get('tenantId'),
                    connection_id=conn_id,
                    action='scan_failed',
                    details={'scanType': 'scheduled', 'error': str(e)},
                    user_email='system',
                    result='failure',
                    category='scan',
                )
            except Exception as ae:
                print(f"[AUDIT] Failed to log scheduled scan failure: {ae}")

    print(f"[SCHEDULED SCAN] Complete. {len(scan_summary)} connections processed.")
    return {
        "statusCode": 200,
        "body": json.dumps({"message": "Scheduled scan complete", "results": scan_summary})
    }
