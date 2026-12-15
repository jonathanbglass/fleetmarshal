import boto3
from botocore.exceptions import ClientError
import os
import json
import uuid
import time
import threading
from boto3.dynamodb.conditions import Key
from common.utils import get_user_tenant
from common.encoders import decimal_default
from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, check_s3_public_access
from common.scanners import scan_all_accounts
from common.audit import log_action
from common.logger import get_logger
from organization import build_and_cache_org_tree
from common.http_cache import (
    cacheable_json,
    etag_for,
    etag_matches,
    invalidate_connection_read_cache,
    no_store_json,
    not_modified,
)

log = get_logger(__name__)

dynamodb = boto3.resource('dynamodb')
lambda_client = boto3.client('lambda')
SCAN_TABLE = os.environ.get('SCAN_RESULTS_TABLE', 'fleetmarshal-scan-results-dev')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
SCAN_FUNCTION_NAME = os.environ.get('SCAN_WORKER_FUNCTION', 'fleetmarshal-dev-scanWorker')
IS_OFFLINE = os.environ.get('IS_OFFLINE')
MOCK_FILE_CONNECTIONS = 'connections.json'
MOCK_FILE_SCANS = 'scans.json'
MOCK_FILE_STATE = 'mock_state.json'

# Leave a few seconds to persist scanStatus=error before Lambda is killed.
SCAN_TIMEOUT_WATCHDOG_BUFFER_SECONDS = 10


def _watchdog_delay_seconds(remaining_ms, buffer_seconds=SCAN_TIMEOUT_WATCHDOG_BUFFER_SECONDS):
    """Seconds until we should mark the scan failed, or None if no watchdog."""
    if remaining_ms is None or remaining_ms <= 0:
        return None
    return max(1.0, (remaining_ms / 1000.0) - buffer_seconds)


def _mark_scan_timed_out(connection_id):
    """Persist scanStatus=error so the UI does not spin after a Lambda timeout."""
    if IS_OFFLINE or not connection_id:
        return
    try:
        dynamodb.Table(CONNECTIONS_TABLE).update_item(
            Key={'id': connection_id},
            UpdateExpression="set scanStatus = :s",
            ExpressionAttributeValues={':s': 'error'},
        )
        print(f"Scan watchdog: marked {connection_id} scanStatus=error before Lambda timeout")
    except Exception as e:
        print(f"Scan watchdog failed: {e}")

# --- Helpers for Offline Mode ---
def load_json(filename):
    if not os.path.exists(filename): return []
    try:
        with open(filename, 'r') as f: return json.load(f)
    except: return []

def save_json(filename, data):
    with open(filename, 'w') as f: json.dump(data, f, indent=2)

def update_connection_mock(connection_id, last_scan, score):
    data = load_json(MOCK_FILE_CONNECTIONS)
    for item in data:
        if item['id'] == connection_id:
            item['lastScan'] = last_scan
            item['complianceScore'] = score
            item['totalAccounts'] = 4 # Mock default
            item['reachableAccounts'] = 3 # Mock default
            break
    save_json(MOCK_FILE_CONNECTIONS, data)

# --- MOCK DATA FOR SCANS ---
def get_mock_state(connection_id, is_control_tower):
    # Load existing state
    if not os.path.exists(MOCK_FILE_STATE):
        state = {}
    else:
        try:
            with open(MOCK_FILE_STATE, 'r') as f: state = json.load(f)
        except: state = {}
    
    # If state exists for this connection, return it
    if connection_id in state:
        return state[connection_id]
    
    # Otherwise, generate default state
    # Defaults: Log Archive (logging-1), Regions (iam-2 partial?) are present.
    # Root User (iam-1) is MISSING (unless simulated otherwise, but let's make it missing for demo)
    
    # Let's say we found:
    # iam-2 (MFA on Root), logging-1 (CloudTrail), storage-2 (Encrypted S3)
    found_settings = ["iam-2", "logging-1", "storage-2", "network-2"]
    
    # For Control Tower, maybe we say the Guardrail (iam-3) is missing initially too
    # So we can "Fix" it.
    
    # Save default state
    state[connection_id] = found_settings
    with open(MOCK_FILE_STATE, 'w') as f: json.dump(state, f, indent=2)
    
    return found_settings

def mock_fetch_settings(connection_id, is_control_tower):
    # Retrieve active settings from state file
    return get_mock_state(connection_id, is_control_tower)

def check_control_tower_status(is_offline, connection_info=None):
    if is_offline:
        # Simulate that connection 'conn-1' is Control Tower enabled for demo
        conn_id = connection_info.get('id', '')
        return True if 'conn-1' in conn_id else False
    
    if not connection_info:
        return False

    try:
        # 1. Assume Role in Target Account
        # connection_info comes from trigger_scan and contains roleArn/externalId
        session = assume_role(connection_info['roleArn'], connection_info.get('externalId'))
        
        # 2. Check for AWSControlTowerExecution role
        iam = session.client('iam')
        try:
             iam.get_role(RoleName='AWSControlTowerExecution')
             return True
        except ClientError as e:
             if e.response['Error']['Code'] == 'NoSuchEntity':
                 return False
             raise e
             
    except Exception as e:
        print(f"Control Tower Detection Failed: {e}")
        return False


def check_impact(setting_id, is_offline, connection_info=None):
    impact = {
        "impactedResources": [],
        "genericImpact": "Enforcing this setting may disrupt existing workloads.",
        "totalAccounts": 0,
        "reachableAccounts": 0
    }
    
    if setting_id == "storage-1": # S3 Block Public Access
        impact["genericImpact"] = "Blocking public access will immediately make these buckets inaccessible to the public internet."
        
        if is_offline or not connection_info:
             # Simulate finding specific public buckets
             if is_offline:
                impact["impactedResources"] = [
                    "arn:aws:s3:::example-public-assets",
                    "arn:aws:s3:::legacy-data-share"
                ]
        else:
            try:
                # 3. Iterate and Scan S3 in each
                target_accounts = connection_info.get('cached_accounts', [])
                if not target_accounts:
                    # Fallback if not cached
                    mgmt_session = assume_role(connection_info['roleArn'], connection_info.get('externalId'))
                    target_accounts = get_all_accounts(mgmt_session)

                # Resolve management account ID for session reuse
                mgmt_session_for_chain = assume_role(connection_info['roleArn'], connection_info.get('externalId'))
                mgmt_account_id = mgmt_session_for_chain.client('sts').get_caller_identity()['Account']

                for acc in target_accounts:
                    acc_id = acc['Id']
                    print(f"Scanning Account: {acc_id}")
                    try:
                        if acc_id == mgmt_account_id:
                            member_session = mgmt_session_for_chain
                        else:
                            # Assume 'FleetMarshal-SecurityRemediation' in member account
                            # Chain through mgmt session since member roles trust mgmt account
                            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                            member_session = chained_assume_role(mgmt_session_for_chain, member_role_arn, session_name="FleetMarshalMemberScan")
                        
                        impact["reachableAccounts"] += 1

                        buckets = check_s3_public_access(member_session)
                        if buckets:
                            impact["impactedResources"].extend([f"[{acc_id}] {b}" for b in buckets])
                            
                    except Exception as e:
                        print(f"Failed to scan account {acc_id}: {e}")
                        # Optionally add a note that we couldn't scan this account
            except Exception as e:
                print(f"Impact Assessment Failed: {e}")
                impact["genericImpact"] += f" (Assessment Failed: {str(e)})"

    elif setting_id == "iam-1": # Root User Usage
        impact["genericImpact"] = "Processes relying on root credentials will fail."
        
    return impact


def _log_scan_audit(tenant_id, connection_id, action, details, user_email, result='success'):
    """Write a scan event to the audit trail. Never raises."""
    if not tenant_id:
        print(f"[AUDIT] Skipping {action}: missing tenant_id")
        return
    try:
        log_action(
            tenant_id=tenant_id,
            connection_id=connection_id,
            action=action,
            details=details,
            user_email=user_email or 'system',
            result=result,
            category='scan',
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log {action}: {e}")


def trigger_scan(event, context):
    """Lightweight launcher: validates auth, marks connection as scanning,
    then asynchronously invokes scan_worker. Returns 202 immediately."""
    try:
        connection_id = event['pathParameters']['connectionId']

        # Security Check
        user = get_user_tenant(event)
        tenant_id = user['tenantId']
        user_email = user.get('email', '')

        if user['role'] != 'Admin':
             return {
                "statusCode": 403,
                "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
                "body": json.dumps({"error": "Admin role required to trigger scans"})
            }

        # Verify Connection Ownership
        if IS_OFFLINE:
            connections = load_json(MOCK_FILE_CONNECTIONS)
            connection = next((c for c in connections if c['id'] == connection_id), None)
            if not connection:
                return {
                    "statusCode": 404,
                    "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
                    "body": json.dumps({"error": "Connection not found"})
                }
            _log_scan_audit(tenant_id, connection_id, 'scan_started',
                            {'scanType': 'manual'}, user_email)
            # In offline mode, run the scan synchronously (no Lambda invoke)
            return _run_scan(connection_id, event, tenant_id=tenant_id,
                             user_email=user_email, scan_type='manual')
        else:
            conn_table = dynamodb.Table(CONNECTIONS_TABLE)
            conn = conn_table.get_item(Key={'id': connection_id}).get('Item')
            if not conn or conn.get('tenantId') != tenant_id:
                return {
                    "statusCode": 404,
                    "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
                    "body": json.dumps({"error": "Connection not found"})
                }

            # Mark connection as scanning
            conn_table.update_item(
                Key={'id': connection_id},
                UpdateExpression="set scanStatus = :s",
                ExpressionAttributeValues={':s': 'scanning'}
            )

            # Async invoke the worker Lambda
            lambda_client.invoke(
                FunctionName=SCAN_FUNCTION_NAME,
                InvocationType='Event',  # Async — returns immediately
                Payload=json.dumps({
                    'connectionId': connection_id,
                    'tenantId': tenant_id,
                    'userEmail': user_email,
                    'scanType': 'manual',
                })
            )

            _log_scan_audit(tenant_id, connection_id, 'scan_started',
                            {'scanType': 'manual'}, user_email)

            return {
                "statusCode": 202,
                "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
                "body": json.dumps({"message": "Scan started", "scanStatus": "scanning"})
            }

    except Exception as e:
        print(f"Error in trigger_scan: {e}")
        return {
            "statusCode": 500,
            "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
            "body": json.dumps({"error": str(e)})
        }


def scan_worker(event, context):
    """Async worker invoked by trigger_scan. Runs the full scan and writes results."""
    connection_id = event['connectionId']
    tenant_id = event.get('tenantId')
    user_email = event.get('userEmail', 'system')
    scan_type = event.get('scanType', 'manual')
    log.info(
        "scan_worker started",
        connectionId=connection_id,
        tenantId=tenant_id,
        scanType=scan_type,
    )
    timer = None
    remaining_ms = None
    if context is not None and not IS_OFFLINE:
        getter = getattr(context, 'get_remaining_time_in_millis', None)
        if callable(getter):
            remaining_ms = getter()
        delay = _watchdog_delay_seconds(remaining_ms)
        if delay is not None:
            timer = threading.Timer(delay, _mark_scan_timed_out, args=(connection_id,))
            timer.daemon = True
            timer.start()
    try:
        return _run_scan(
            connection_id,
            tenant_id=tenant_id,
            user_email=user_email,
            scan_type=scan_type,
        )
    except Exception as e:
        log.exception(
            "scan_worker failed",
            connectionId=connection_id,
            tenantId=tenant_id,
            scanType=scan_type,
            error=str(e),
        )
        # Mark scan as failed so frontend stops polling
        try:
            conn_table = dynamodb.Table(CONNECTIONS_TABLE)
            conn_table.update_item(
                Key={'id': connection_id},
                UpdateExpression="set scanStatus = :s",
                ExpressionAttributeValues={':s': 'error'}
            )
        except Exception:
            pass
        _log_scan_audit(
            tenant_id, connection_id, 'scan_failed',
            {'scanType': scan_type, 'error': str(e)},
            user_email, result='failure',
        )
        raise
    finally:
        if timer is not None:
            timer.cancel()


def _run_scan(connection_id, api_event=None, tenant_id=None, user_email=None, scan_type='manual'):
    """Core scan logic, used by both offline trigger_scan and async scan_worker."""
    scan_start = time.time()
    if api_event and not tenant_id:
        try:
            user = get_user_tenant(api_event)
            tenant_id = user.get('tenantId')
            user_email = user_email or user.get('email')
        except Exception:
            pass
    try:
        is_control_tower = False
        connection_name = "Unknown"
        external_id = None

        if IS_OFFLINE:
            connections = load_json(MOCK_FILE_CONNECTIONS)
            connection = next((c for c in connections if c['id'] == connection_id), None)
            if not connection:
                return {"statusCode": 404, "body": json.dumps({"error": "Connection not found"})}
            is_control_tower = connection.get('isControlTower', False)
            external_id = connection.get('externalId')
            connection_name = connection.get('name')
        else:
            conn_table = dynamodb.Table(CONNECTIONS_TABLE)
            resp = conn_table.get_item(Key={'id': connection_id})
            if 'Item' not in resp:
                return {"statusCode": 404, "body": json.dumps({"error": "Connection not found"})}
            conn = resp['Item']
            is_control_tower = conn.get('isControlTower', False)
            external_id = conn.get('externalId')
            connection_name = conn.get('name')
            if not tenant_id:
                tenant_id = conn.get('tenantId')

        if IS_OFFLINE and not tenant_id:
            tenant_id = connection.get('tenantId')

        print(f"Scanning {connection_name} (CT: {is_control_tower})...")

        # --- Control Tower Detection ---
        conn_info_for_check = {
            'id': connection_id,
            'roleArn': connection.get('roleArn') if IS_OFFLINE else conn.get('roleArn'),
            'externalId': connection.get('externalId') if IS_OFFLINE else conn.get('externalId')
        }

        detected_ct = check_control_tower_status(IS_OFFLINE, conn_info_for_check)
        if detected_ct and not is_control_tower:
            print("Detected Control Tower environment. Updating connection...")
            is_control_tower = True
            if not IS_OFFLINE:
                conn_table = dynamodb.Table(CONNECTIONS_TABLE)
                conn_table.update_item(
                    Key={'id': connection_id},
                    UpdateExpression="set isControlTower = :c",
                    ExpressionAttributeValues={':c': True}
                )

        # 2. Fetch Approved Settings
        all_approved_settings = []
        APPROVED_SETTINGS_TABLE_NAME = os.environ.get('APPROVED_SETTINGS_TABLE', 'fleetmarshal-approved-settings-dev')

        try:
            if IS_OFFLINE:
                settings_path = os.path.join(os.path.dirname(__file__), 'data', 'settings.json')
                if os.path.exists(settings_path):
                    with open(settings_path, 'r') as f:
                        all_approved_settings = json.load(f)
            else:
                settings_table = dynamodb.Table(APPROVED_SETTINGS_TABLE_NAME)
                resp = settings_table.scan()
                all_approved_settings = resp.get('Items', [])
        except Exception as e:
            print(f"Error fetching approved settings: {e}")

        # 3. Run security scans (mock or real)
        found_total_accounts = 0
        reachable_accounts = 0
        discovered_org_id = None
        scan_findings = {}  # {setting_id: {"compliant": bool, "findings": [...]}}

        if IS_OFFLINE:
            time.sleep(2)  # Simulate API latency
            active_settings = mock_fetch_settings(connection_id, is_control_tower)
            # Convert mock active_settings list to findings format
            for setting in all_approved_settings:
                sid = setting['id']
                scan_findings[sid] = {
                    "compliant": sid in active_settings,
                    "findings": [] if sid in active_settings else [f'{setting.get("name", sid)} is not configured']
                }
        else:
            # Real scan: assume mgmt role, fetch accounts, scan in parallel
            try:
                print("Pre-fetching Organization Accounts...")
                mgmt_role_arn = conn.get('roleArn')
                mgmt_ext_id = conn.get('externalId')
                mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)

                # Backfill org ID if stored as placeholder
                try:
                    org_resp = mgmt_session.client('organizations').describe_organization()
                    discovered_org_id = org_resp['Organization']['Id']
                except Exception as e:
                    print(f"Could not fetch org ID: {e}")

                cached_accounts = get_all_accounts(mgmt_session)
                found_total_accounts = len(cached_accounts)
                print(f"Total Accounts in Org: {found_total_accounts}")

                # Parallel scan all accounts (10 threads by default)
                member_role_template = "arn:aws:iam::{account_id}:role/FleetMarshal-SecurityRemediation"
                scan_findings, reachable_accounts = scan_all_accounts(
                    mgmt_session, cached_accounts, member_role_template
                )
                print(f"Reachable: {reachable_accounts}/{found_total_accounts}")
            except Exception as e:
                print(f"Scan failed: {e}")
                # Fallback: mark everything as non-compliant with error
                for setting in all_approved_settings:
                    scan_findings[setting['id']] = {
                        "compliant": False,
                        "findings": [f'Scan error: {e}']
                    }

        # 4. Build results list from scan findings
        results = []
        for setting in all_approved_settings:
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
        if total_count > 0:
            score = int((compliant_count / total_count) * 100)
        else:
            score = 0
            print("Warning: No settings found to check. Score set to 0.")

        scan_timestamp = int(time.time())
        scan_duration = round(time.time() - scan_start, 2)
        scan_id = f"scan-{scan_timestamp}-{str(uuid.uuid4())}"

        scan_record = {
            "connectionId": connection_id,
            "scanId": scan_id,
            "timestamp": scan_timestamp,
            "score": score,
            "scanDurationSeconds": str(scan_duration),
            "details": results
        }

        # DynamoDB doesn't support Python float — convert any remaining floats
        scan_record = json.loads(json.dumps(scan_record, default=str))

        # 5. Save Results
        if IS_OFFLINE:
            scans = load_json(MOCK_FILE_SCANS)
            scans.append(scan_record)
            save_json(MOCK_FILE_SCANS, scans)
            update_connection_mock(connection_id, scan_timestamp, score)
        else:
            scan_table = dynamodb.Table(SCAN_TABLE)
            scan_table.put_item(Item=scan_record)

            conn_table = dynamodb.Table(CONNECTIONS_TABLE)
            # Write results AND clear scanStatus in a single update
            update_expr = "set lastScan = :t, complianceScore = :s, totalAccounts = :ta, reachableAccounts = :ra, scanStatus = :done, lastScanDuration = :dur"
            expr_values = {
                ':t': scan_timestamp,
                ':s': score,
                ':ta': found_total_accounts,
                ':ra': reachable_accounts,
                ':done': 'complete',
                ':dur': str(scan_duration)
            }
            if discovered_org_id:
                update_expr += ", orgId = :oid"
                expr_values[':oid'] = discovered_org_id
            conn_table.update_item(
                Key={'id': connection_id},
                UpdateExpression=update_expr,
                ExpressionAttributeValues=expr_values
            )
            invalidate_connection_read_cache(connection_id)

            # Cache org tree for instant Organization Structure tab loads
            try:
                build_and_cache_org_tree(connection_id, mgmt_session)
            except Exception as cache_err:
                print(f"Org tree caching failed (non-fatal): {cache_err}")

            # Capture ORIGINAL org-state inventory once (tree + policies + control observations)
            try:
                from inventory import capture_if_missing, control_states_from_scan_results
                capture_if_missing(
                    conn,
                    control_states=control_states_from_scan_results(results),
                    source='first_scan',
                )
            except Exception as inv_err:
                print(f"Original state inventory capture failed (non-fatal): {inv_err}")

        _log_scan_audit(
            tenant_id, connection_id, 'scan_completed',
            {
                'scanId': scan_id,
                'scanType': scan_type,
                'score': score,
                'totalAccounts': found_total_accounts,
                'reachableAccounts': reachable_accounts,
                'scanDurationSeconds': scan_duration,
            },
            user_email,
        )

        return {
            "statusCode": 200,
            "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
            "body": json.dumps({
                "message": "Scan complete",
                "score": score,
                "timestamp": scan_timestamp,
                "totalAccounts": found_total_accounts,
                "reachableAccounts": reachable_accounts,
                "scanDurationSeconds": scan_duration
            })
        }

    except Exception as e:
        print(f"Error in _run_scan: {e}")
        # Mark scan as failed
        if not IS_OFFLINE:
            try:
                conn_table = dynamodb.Table(CONNECTIONS_TABLE)
                conn_table.update_item(
                    Key={'id': connection_id},
                    UpdateExpression="set scanStatus = :s",
                    ExpressionAttributeValues={':s': 'error'}
                )
            except Exception:
                pass
        _log_scan_audit(
            tenant_id, connection_id, 'scan_failed',
            {'scanType': scan_type, 'error': str(e)},
            user_email, result='failure',
        )
        return {
            "statusCode": 500,
            "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
            "body": json.dumps({"error": str(e)})
        }


def get_scan_status(event, context):
    """Returns the scan status of a connection (used by frontend polling)."""
    try:
        connection_id = event['pathParameters']['connectionId']
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        conn_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn = conn_table.get_item(Key={'id': connection_id}).get('Item')

        if not conn or conn.get('tenantId') != tenant_id:
            return {
                "statusCode": 404,
                "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
                "body": json.dumps({"error": "Connection not found"})
            }

        return no_store_json({
                "scanStatus": conn.get('scanStatus', 'idle'),
                "complianceScore": conn.get('complianceScore'),
                "lastScan": conn.get('lastScan'),
                "totalAccounts": conn.get('totalAccounts'),
                "reachableAccounts": conn.get('reachableAccounts'),
            })
    except Exception as e:
        return {
            "statusCode": 500,
            "headers": {"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Credentials": True},
            "body": json.dumps({"error": str(e)})
        }

def get_results(event, context):
    try:
        connection_id = event['pathParameters']['connectionId']
        
        if IS_OFFLINE:
            scans = load_json(MOCK_FILE_SCANS)
            # Get the latest scan for this connection
            # Filter
            my_scans = [s for s in scans if s['connectionId'] == connection_id]
            # Sort by timestamp desc
            my_scans.sort(key=lambda x: x['timestamp'], reverse=True)
            
            latest = my_scans[0] if my_scans else {}
            
            # Fetch connection name for offline mode
            connections = load_json(MOCK_FILE_CONNECTIONS)
            connection = next((c for c in connections if c['id'] == connection_id), None)
            organization_name = connection.get('name') if connection else "Unknown Org"
            
            if latest:
                latest['organizationName'] = organization_name

            return cacheable_json(event, latest)
        else:
            # Verify Connection Ownership first to stop leaking result data
            conn_table = dynamodb.Table(CONNECTIONS_TABLE)
            conn = conn_table.get_item(Key={'id': connection_id}).get('Item')
            
            # Check tenant isolation
            user = get_user_tenant(event)
            if not conn or conn.get('tenantId') != user['tenantId']:
                 # Return empty or 404 to avoid leaking existence
                 return cacheable_json(event, {})

            gen = etag_for({
                'tenantId': user['tenantId'],
                'connectionId': connection_id,
                'lastScan': conn.get('lastScan') or 0,
                'name': conn.get('name') or '',
            })
            if etag_matches(event, gen):
                return not_modified(gen)

            table = dynamodb.Table(SCAN_TABLE)
            response = table.query(
                KeyConditionExpression=Key('connectionId').eq(connection_id),
                ScanIndexForward=False, # Newest first (relies on sort key)
                Limit=5 # Fetch a few just in case of weird sort artifacts
            )
            items = response.get('Items', [])
            # Double check sort by timestamp to be absolutely sure
            items.sort(key=lambda x: int(x.get('timestamp', 0)), reverse=True)
            
            latest = items[0] if items else {}
            
            return cacheable_json(
                event,
                {**latest, "organizationName": conn.get('name')},
                etag=gen,
            )
            
    except Exception as e:
        return {
            "statusCode": 500,
            "headers": {
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Allow-Credentials": True,
            },
            "body": json.dumps({"error": str(e)})
        }
