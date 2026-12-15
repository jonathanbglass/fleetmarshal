"""
Scheduled Revert Handler — Triggered by EventBridge nightly.

Reverts all demo connections to their pre-remediation state so the demo
environment is always ready to showcase the full remediate → verify → revert cycle.
"""
import json
import os
import boto3
import time
import traceback
from common.aws_lib import assume_role, get_all_accounts
from common.scanners import scan_all_accounts
import snapshot as snapshot_module
from revert import _revert_setting

dynamodb = boto3.resource('dynamodb')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
SCAN_RESULTS_TABLE = os.environ.get('SCAN_RESULTS_TABLE', 'fleetmarshal-scan-results-dev')
APPROVED_SETTINGS_TABLE = os.environ.get('APPROVED_SETTINGS_TABLE', 'fleetmarshal-approved-settings-dev')


def _load_demo_connections():
    """Load all connections where isDemo == true."""
    table = dynamodb.Table(CONNECTIONS_TABLE)
    connections = []
    response = table.scan()
    connections.extend(response.get('Items', []))
    while 'LastEvaluatedKey' in response:
        response = table.scan(ExclusiveStartKey=response['LastEvaluatedKey'])
        connections.extend(response.get('Items', []))

    return [c for c in connections if c.get('isDemo') is True]


def _revert_connection(conn):
    """Revert all applied snapshots for a single demo connection."""
    connection_id = conn['id']
    conn_name = conn.get('name', connection_id)

    all_snapshots = snapshot_module.list_snapshots(connection_id)
    applied = [s for s in all_snapshots if s.get('status') == 'applied']

    if not applied:
        print(f"  [{conn_name}] No applied snapshots. Already clean.")
        return 0

    print(f"  [{conn_name}] Found {len(applied)} applied snapshot(s) to revert.")
    reverted = 0

    for snap in applied:
        setting_id = snap.get('sk', '').split('#')[0] if '#' in snap.get('sk', '') else 'unknown'
        pre_state = snap.get('preState', {})
        account_id = snap.get('accountId', 'unknown')

        def log(message, status="INFO"):
            print(f"  [{conn_name}/{account_id}] [{status}] {message}")

        try:
            _revert_setting(conn, setting_id, pre_state, account_id, log)
            snapshot_module.mark_snapshot_reverted(connection_id, snap['sk'])
            reverted += 1
        except Exception as e:
            print(f"  [{conn_name}/{account_id}] Revert failed for {setting_id}: {e}")
            traceback.print_exc()

    return reverted


def _rescan_connection(conn):
    """Trigger a re-scan after revert so the dashboard shows fresh non-compliant state."""
    import uuid
    from common.scanners import scan_all_accounts

    connection_id = conn['id']
    role_arn = conn.get('roleArn')
    external_id = conn.get('externalId')
    conn_name = conn.get('name', connection_id)

    try:
        mgmt_session = assume_role(role_arn, external_id)
        cached_accounts = get_all_accounts(mgmt_session)

        member_role_template = "arn:aws:iam::{account_id}:role/FleetMarshal-SecurityRemediation"
        scan_findings, reachable_accounts = scan_all_accounts(
            mgmt_session, cached_accounts, member_role_template
        )

        # Load approved settings to build results
        settings_table = dynamodb.Table(APPROVED_SETTINGS_TABLE)
        approved_settings = settings_table.scan().get('Items', [])

        results = []
        for setting in approved_settings:
            sid = setting['id']
            finding = scan_findings.get(sid, {"compliant": False, "findings": ['Not checked']})
            results.append({
                "id": sid,
                "status": "Compliant" if finding["compliant"] else "Non-Compliant",
                "findings": finding.get("findings", []),
                "totalAccounts": len(cached_accounts),
                "reachableAccounts": reachable_accounts
            })

        compliant_count = len([r for r in results if r['status'] == 'Compliant'])
        total_count = len(results)
        score = int((compliant_count / total_count) * 100) if total_count > 0 else 0

        scan_timestamp = int(time.time())
        scan_id = f"scan-{scan_timestamp}-{str(uuid.uuid4())}"

        # Save scan result
        results_table = dynamodb.Table(SCAN_RESULTS_TABLE)
        results_table.put_item(Item={
            "connectionId": connection_id,
            "scanId": scan_id,
            "scanType": "scheduled-revert",
            "timestamp": scan_timestamp,
            "score": score,
            "details": results
        })

        # Update connection metadata
        conn_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn_table.update_item(
            Key={'id': connection_id},
            UpdateExpression="set lastScan = :t, complianceScore = :s, scanStatus = :done",
            ExpressionAttributeValues={
                ':t': scan_timestamp,
                ':s': score,
                ':done': 'complete'
            }
        )

        print(f"  [{conn_name}] Re-scan complete: {score}% compliant")
        return score
    except Exception as e:
        print(f"  [{conn_name}] Re-scan failed: {e}")
        return None


def handler(event, context):
    """
    Nightly reset: revert all demo orgs to pristinely-bad state,
    then re-scan so the dashboard shows fresh non-compliant results.
    """
    print("[SCHEDULED REVERT] Starting nightly demo revert")

    demo_connections = _load_demo_connections()
    print(f"[SCHEDULED REVERT] Found {len(demo_connections)} demo connection(s)")

    if not demo_connections:
        print("[SCHEDULED REVERT] No demo connections found. Exiting.")
        return {
            "statusCode": 200,
            "body": json.dumps({"message": "No demo connections to revert"})
        }

    summary = []
    for conn in demo_connections:
        conn_name = conn.get('name', conn['id'])
        print(f"[SCHEDULED REVERT] Processing: {conn_name}")

        # Step 1: Revert all applied snapshots
        reverted = _revert_connection(conn)

        # Step 2: Re-scan so dashboard shows non-compliant
        score = _rescan_connection(conn) if reverted > 0 else None

        summary.append({
            'connectionId': conn['id'],
            'name': conn_name,
            'reverted': reverted,
            'postRevertScore': score
        })

        print(f"[SCHEDULED REVERT] {conn_name}: {reverted} reverted, score={score}")

    print(f"[SCHEDULED REVERT] Complete. {len(summary)} connection(s) processed.")
    return {
        "statusCode": 200,
        "body": json.dumps({"message": "Nightly revert complete", "results": summary})
    }
