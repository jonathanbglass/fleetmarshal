import boto3
import os
import json
import time
from common.access_mode import read_only_http_response
from common.billing_flag import billing_enabled
from common.utils import get_user_tenant
from common.encoders import decimal_default
from common.audit import log_action
from common.logger import get_logger
from common.http_cache import maybe_invalidate_after_http
import snapshot as snapshot_module

_worker_log = get_logger(__name__)

dynamodb = boto3.resource('dynamodb')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')

MOCK_FILE_STATE = 'mock_state.json'
IS_OFFLINE = os.environ.get('IS_OFFLINE')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}

def remediate(event, context):
    execution_log = []
    def log(message, status="INFO"):
        print(f"[{status}] {message}")
        execution_log.append({
            "message": message,
            "status": status,
            "timestamp": time.time()
        })

    try:
        body = json.loads(event.get('body', '{}'))
        connection_id = body.get('connectionId')
        setting_id = body.get('settingId')
        dry_run = body.get('dryRun', False)

        if not connection_id or not setting_id:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Missing connectionId or settingId"})
            }

        # RBAC & Isolation
        user = get_user_tenant(event)
        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Admin role required to remediate"})
            }

        # Tier gate — free trial users cannot remediate when billing is on.
        if billing_enabled() and user.get('tier', 'free_trial') == 'free_trial':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({
                    "error": "Upgrade required",
                    "upgradeRequired": True,
                    "message": "Remediation requires a Pro subscription. Contact us to upgrade."
                })
            }

        if not IS_OFFLINE:
            conn_table = dynamodb.Table(CONNECTIONS_TABLE)
            conn = conn_table.get_item(Key={'id': connection_id}).get('Item')
            if not conn or conn.get('tenantId') != user['tenantId']:
                return {
                    "statusCode": 404,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": "Connection not found"})
                }
            denied = read_only_http_response(conn, CORS_HEADERS)
            if denied:
                return denied
        else:
            conn = None
            try:
                from connections import load_mock_data
                conn = next((item for item in load_mock_data() if item.get('id') == connection_id), None)
            except Exception:
                conn = None
            denied = read_only_http_response(conn, CORS_HEADERS)
            if denied:
                return denied

        from jobs import maybe_accept
        queued = maybe_accept(
            event,
            job_type='remediate',
            function_name=os.environ.get('REMEDIATE_WORKER_FUNCTION', 'fleetmarshal-dev-remediateWorker'),
            payload={
                'connectionId': connection_id,
                'settingId': setting_id,
                'dryRun': dry_run,
                'userEmail': user['email'],
            },
            tenant_id=user['tenantId'],
            connection_id=connection_id,
            extra={'settingId': setting_id, 'dryRun': dry_run},
            message='Remediation started',
        )
        if queued:
            return queued

        if dry_run:
            log(f"Starting DRY-RUN preview for {setting_id}...", "INFO")
        else:
            log(f"Starting remediation for {setting_id}...", "INFO")

        # --- Dry-Run Preview Mode ---
        if dry_run and not IS_OFFLINE:
            preview = _dry_run_preview(conn, setting_id, log)
            return {
                "statusCode": 200,
                "headers": CORS_HEADERS,
                "body": json.dumps({
                    "dryRun": True,
                    "settingId": setting_id,
                    "preview": preview,
                    "executionLog": execution_log
                }, default=decimal_default)
            }

        if IS_OFFLINE:
            # Update Mock State
            time.sleep(1)
            log("Offline mode: simulating steps...", "INFO")
            if not os.path.exists(MOCK_FILE_STATE):
                state = {}
            else:
                try:
                    with open(MOCK_FILE_STATE, 'r') as f: state = json.load(f)
                except: state = {}

            if connection_id not in state:
                state[connection_id] = []

            if setting_id not in state[connection_id]:
                state[connection_id].append(setting_id)
                with open(MOCK_FILE_STATE, 'w') as f: json.dump(state, f, indent=2)

            log("Mock remediation applied successfully.", "SUCCESS")

        else:
            from common.policy_automation import scan_only_reason
            reason = scan_only_reason(setting_id)
            if reason:
                log(reason, "WARNING")

            # Real logic:
            elif setting_id == "storage-1":
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, block_s3_public_access, block_account_public_access, ensure_scp_exists, attach_scp_to_root
                 
                 log("Initializing S3 Remediation...", "INFO")
                 
                 # 1. Assume Role in Management Account
                 mgmt_role_arn = conn.get('roleArn') 
                 mgmt_ext_id = conn.get('externalId')
                 
                 if not mgmt_role_arn:
                      raise Exception("Management Account Role ARN not found.")
                      
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 log(f"Authenticated with Management Account ({mgmt_account_id}).", "SUCCESS")

                 # --- Snapshot: capture pre-state ---
                 snapshot_keys = []
                 try:
                     pre = snapshot_module.capture_pre_state(mgmt_session, setting_id, mgmt_account_id, mgmt_session)
                     sk = snapshot_module.save_snapshot(connection_id, setting_id, mgmt_account_id, pre)
                     snapshot_keys.append(sk)
                     log("Pre-state snapshot captured.", "INFO")
                 except Exception as snap_err:
                     log(f"Snapshot capture failed (non-blocking): {snap_err}", "WARNING")
                 
                 # 1b. Organization Level - SCP
                 try:
                     log("Checking Organization SCPs...", "INFO")
                     scp_content = {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Sid": "DenyModifyingS3BPA",
                                "Effect": "Deny",
                                "Action": [
                                    "s3:PutAccountPublicAccessBlock",
                                    "s3:PutBucketPublicAccessBlock"
                                ],
                                "Resource": "*",
                                "Condition": {
                                    "ArnNotLike": {
                                        "aws:PrincipalArn": [
                                            "arn:aws:iam::*:role/FleetMarshal-SecurityRemediation",
                                            "arn:aws:sts::*:assumed-role/FleetMarshal-SecurityRemediation/*",
                                            "arn:aws:iam::*:role/OrganizationAccountAccessRole",
                                            "arn:aws:iam::*:root" 
                                        ]
                                    }
                                }
                            }
                        ]
                     }
                     
                     # Note: We append a random-ish suffix or version to ensure update if content changed? 
                     # For now, ensure_scp_exists checks matching name. 
                     # To force update, we might need to handle policy updates or user deletes the old one.
                     # We'll rely on the user manually deleting the old bad policy if ensure_scp_exists doesn't update (it doesn't).
                     # Wait, ensure_scp_exists in aws_lib.py RETURNS EXISTING ID without updating content.
                     # I MUST update ensure_scp_exists to update content, OR tell user to delete the policy.
                     # Better: Update ensure_scp_exists to update the policy content.
                     
                     policy_id = ensure_scp_exists(mgmt_session, "FleetMarshal-Enforce-S3-BPA", scp_content, "Enforces S3 Block Public Access")
                     log(f"Ensured SCP exists: {policy_id}", "INFO")
                     
                     if attach_scp_to_root(mgmt_session, policy_id):
                         log("Organization-level SCP enforcement attached/verified.", "SUCCESS")
                 except Exception as e:
                     log(f"Failed to apply Organization SCP: {e}", "WARNING")
                 
                 # 2. List Member Accounts
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} member accounts to remediate.", "INFO")
                 
                 # 3. Iterate and Remediate S3 in each
                 total_fixed_buckets = 0
                 total_fixed_accounts = 0
                 
                 for acc in accounts:
                    acc_id = acc['Id']
                    acc_name = acc['Name']
                    log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                    
                    try:
                        # Determine session: Management vs Member
                        if acc_id == mgmt_account_id:
                            # Use existing mgmt session
                            target_session = mgmt_session
                            log(f"  [{acc_id}] Using Management Session.", "INFO")
                        else:
                            # Assume into Member via chained assumption through mgmt session
                            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                            target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                        
                        # A. Account Level
                        try:
                            block_account_public_access(target_session, acc_id)
                            total_fixed_accounts += 1
                            log(f"  [{acc_id}] Account-Level Block applied.", "SUCCESS")
                        except Exception as e:
                             log(f"  [{acc_id}] Account-Level Block failed: {str(e)}", "ERROR")

                        # B. Bucket Level
                        try:
                            count = block_s3_public_access(target_session)
                            total_fixed_buckets += count
                            log(f"  [{acc_id}] Fixed {count} buckets.", "SUCCESS")
                        except Exception as e:
                             log(f"  [{acc_id}] Bucket-Level Block failed: {str(e)}", "ERROR")

                            
                    except Exception as e:
                        log(f"Failed to access account {acc_id}: {str(e)}", "ERROR")
                        
                 log(f"Remediation complete. Fixed Accounts: {total_fixed_accounts}/{len(accounts)}. Buckets: {total_fixed_buckets}.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Fixed {total_fixed_accounts} accounts, {total_fixed_buckets} buckets")

                 # --- Snapshot: mark applied ---
                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'fixedAccounts': total_fixed_accounts, 'fixedBuckets': total_fixed_buckets})
                     except Exception:
                         pass
            
            elif setting_id == "storage-3": # EBS Encryption
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, get_all_regions, enable_ebs_encryption_in_region
                 from concurrent.futures import ThreadPoolExecutor
                 
                 log("Initializing EBS Encryption Remediation...", "INFO")
                 
                 # 1. Assume Role in Management Account
                 mgmt_role_arn = conn.get('roleArn') 
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']

                 # --- Snapshot: capture pre-state per account ---
                 snapshot_keys = []
                 
                 # 2. Get Accounts
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 total_enabled = 0
                 
                 for acc in accounts:
                    acc_id = acc['Id']
                    acc_name = acc['Name']
                    log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                    
                    try:
                        # Authenticate
                        if acc_id == mgmt_account_id:
                            target_session = mgmt_session
                        else:
                            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                            target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                        
                        # Get Regions
                        regions = get_all_regions(target_session)
                        log(f"  [{acc_id}] Found {len(regions)} active regions.", "INFO")

                        # Snapshot per account
                        try:
                            pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                            sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                            snapshot_keys.append(sk)
                        except Exception:
                            pass
                        
                        def _enable_region(region):
                            try:
                                status = enable_ebs_encryption_in_region(target_session, region)
                                return (region, status, None)
                            except Exception as e:
                                return (region, None, str(e))

                        with ThreadPoolExecutor(max_workers=8) as pool:
                            for region, status, error in pool.map(_enable_region, regions):
                                if error:
                                    log(f"    [{region}] Failed: {error}", "ERROR")
                                elif status == "Enabled":
                                    log(f"    [{region}] Encryption Enabled.", "SUCCESS")
                                    total_enabled += 1
                                
                    except Exception as e:
                         log(f"Failed to access account {acc_id}: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Enabled in {total_enabled} new region/account combinations.", "SUCCESS")
                 log("PRO TIP: To ensure this persists for future accounts, deploy the FleetMarshal-SecurityBaseline StackSet.", "WARNING")
                 _log_audit(user, connection_id, setting_id, f"Enabled EBS encryption in {total_enabled} region/account combinations")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'enabledRegions': total_enabled})
                     except Exception:
                         pass

            elif setting_id == "iam-1": # Avoid Root User Usage (Disable via SCP + Warn about Creds)
                 from common.aws_lib import assume_role, ensure_scp_exists, attach_scp_to_root
                 
                 log("Initializing Root User Remediation...", "INFO")
                 
                 # 1. Management Session
                 mgmt_role_arn = conn.get('roleArn') 
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 
                 # --- Snapshot: capture SCPs before remediation ---
                 snapshot_keys = []
                 try:
                     pre = snapshot_module.capture_pre_state(mgmt_session, setting_id, 'org-root', mgmt_session)
                     sk = snapshot_module.save_snapshot(connection_id, setting_id, 'org-root', pre)
                     snapshot_keys.append(sk)
                 except Exception:
                     pass
                 
                 # 2. Deploy SCP to Deny Root Usage
                 # Note: This is a powerful policy. It prevents the ROOT user from doing almost anything in MEMBER accounts.
                 # It does NOT affect the management account root user usually, or works differently.
                 # We attach to Root to apply to all accounts.
                 
                 log("Defining SCP: FleetMarshal-Root-Lockdown...", "INFO")
                 scp_content = {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Sid": "DenyRootUserActions",
                            "Effect": "Deny",
                            "Action": "*",
                            "Resource": "*",
                            "Condition": {
                                "StringLike": {
                                    "aws:PrincipalType": "Root"
                                }
                            }
                        }
                    ]
                 }
                 
                 # Create/Update Policy
                 try:
                     policy_id = ensure_scp_exists(mgmt_session, "FleetMarshal-Root-Lockdown", scp_content, "Prevents Root user from taking any actions.")
                     log(f"SCP Created/Verified: {policy_id}", "INFO")
                     
                     # Attach to Organization Root
                     if attach_scp_to_root(mgmt_session, policy_id):
                         log("SCP 'FleetMarshal-Root-Lockdown' attached to Organization Root.", "SUCCESS")
                         log("Root user sign-in is now effectively disabled for all member accounts (actions are denied).", "SUCCESS")
                     else:
                        log("Failed to attach SCP to Root.", "ERROR")
                 except Exception as e:
                     log(f"Failed to deploy Root Lockdown SCP: {e}", "ERROR")

                 # 3. Handle 'Delete Credentials' Request
                 log("--- Credential Cleanup ---", "INFO")
                 log("NOTE: Programmatic deletion of Member Account Root credentials (password/MFA) is not supported by AWS APIs for security reasons.", "WARNING")
                 log("However, the applied SCP prevents these credentials from being used for any action, rendering them inert.", "SUCCESS")
                 log("To fully delete access keys, you must log in as Root manually. But with the SCP active, you can rest assured they are blocked.", "INFO")
                 _log_audit(user, connection_id, setting_id, "Root Lockdown SCP applied")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'scpApplied': 'FleetMarshal-Root-Lockdown'})
                     except Exception:
                         pass


            elif setting_id == "iam-5":  # Password Policy Uppercase
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_password_policy
                 
                 log("Initializing Password Policy Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_fixed = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         # Snapshot per account
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         count = enforce_password_policy(target_session)
                         if count:
                             total_fixed += 1
                             log(f"  [{acc_id}] Password policy updated.", "SUCCESS")
                         else:
                             log(f"  [{acc_id}] Already compliant.", "INFO")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Updated {total_fixed}/{len(accounts)} accounts.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Password policy updated in {total_fixed} accounts")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'updatedAccounts': total_fixed})
                     except Exception:
                         pass


            elif setting_id == "iam-6":  # STS global endpoint token v2
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_sts_token_v2
                 
                 log("Initializing STS Token v2 Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_fixed = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         count = enforce_sts_token_v2(target_session)
                         if count:
                             total_fixed += 1
                             log(f"  [{acc_id}] STS token version set to v2.", "SUCCESS")
                         else:
                             log(f"  [{acc_id}] Already compliant.", "INFO")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Updated {total_fixed}/{len(accounts)} accounts.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"STS token v2 set in {total_fixed} accounts")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'updatedAccounts': total_fixed})
                     except Exception:
                         pass

            elif setting_id == "compute-1":  # Require IMDSv2
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_imdsv2
                 
                 log("Initializing IMDSv2 Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_regions = 0
                 total_instances = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         result = enforce_imdsv2(target_session)
                         total_regions += result.get('regionsUpdated', 0)
                         total_instances += result.get('instancesUpdated', 0)
                         log(
                             f"  [{acc_id}] IMDS defaults updated in {result.get('regionsUpdated', 0)} regions; "
                             f"{result.get('instancesUpdated', 0)} instances upgraded.",
                             "SUCCESS",
                         )
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(
                     f"Remediation complete. Regions={total_regions}, Instances={total_instances}.",
                     "SUCCESS",
                 )
                 _log_audit(
                     user,
                     connection_id,
                     setting_id,
                     f"IMDSv2 enforced ({total_regions} regions, {total_instances} instances)",
                 )

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(
                             connection_id,
                             sk,
                             {'regionsUpdated': total_regions, 'instancesUpdated': total_instances},
                         )
                     except Exception:
                         pass


            elif setting_id == "monitor-2":  # GuardDuty Enabled
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_guardduty
                 
                 log("Initializing GuardDuty Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 accounts = get_all_accounts(mgmt_session)
                 snapshot_keys = []
                 total_regions = 0
                 total_created = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     log(f"Processing Account: {acc.get('Name', acc_id)} ({acc_id})", "INFO")
                     try:
                         target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                             mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                             session_name="FleetMarshalRemediation")
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass
                         result = enforce_guardduty(target_session)
                         total_regions += result.get('regionsEnabled', 0)
                         total_created += result.get('detectorsCreated', 0)
                         log(f"  [{acc_id}] GuardDuty regionsEnabled={result.get('regionsEnabled', 0)} created={result.get('detectorsCreated', 0)}", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {e}", "ERROR")
                 log(f"GuardDuty remediation complete. regions={total_regions} created={total_created}", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"GuardDuty enabled ({total_regions} regions, {total_created} created)")
                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'regionsEnabled': total_regions, 'detectorsCreated': total_created})
                     except Exception:
                         pass

            elif setting_id == "monitor-3":  # Security Hub + CIS
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_security_hub
                 
                 log("Initializing Security Hub Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 accounts = get_all_accounts(mgmt_session)
                 snapshot_keys = []
                 total_regions = 0
                 total_cis = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     log(f"Processing Account: {acc.get('Name', acc_id)} ({acc_id})", "INFO")
                     try:
                         target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                             mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                             session_name="FleetMarshalRemediation")
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass
                         result = enforce_security_hub(target_session)
                         total_regions += result.get('regionsEnabled', 0)
                         total_cis += result.get('cisEnabled', 0)
                         log(f"  [{acc_id}] SecurityHub regions={result.get('regionsEnabled', 0)} cis={result.get('cisEnabled', 0)}", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {e}", "ERROR")
                 log(f"Security Hub remediation complete. regions={total_regions} cis={total_cis}", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Security Hub/CIS enabled ({total_regions} regions, {total_cis} CIS)")
                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'regionsEnabled': total_regions, 'cisEnabled': total_cis})
                     except Exception:
                         pass

            elif setting_id == "logging-4":  # Config recorder
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_config_recorder
                 
                 log("Initializing AWS Config Recorder Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 accounts = get_all_accounts(mgmt_session)
                 snapshot_keys = []
                 total_recording = 0
                 total_started = 0
                 total_created = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     log(f"Processing Account: {acc.get('Name', acc_id)} ({acc_id})", "INFO")
                     try:
                         target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                             mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                             session_name="FleetMarshalRemediation")
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass
                         result = enforce_config_recorder(target_session)
                         total_recording += result.get('regionsRecording', 0)
                         total_started += result.get('recordersStarted', 0)
                         total_created += result.get('recordersCreated', 0)
                         log(f"  [{acc_id}] Config recording={result.get('regionsRecording', 0)} started={result.get('recordersStarted', 0)} created={result.get('recordersCreated', 0)}", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {e}", "ERROR")
                 log(f"Config remediation complete. recording={total_recording} started={total_started} created={total_created}", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Config recorder enabled (recording={total_recording}, started={total_started}, created={total_created})")
                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {
                             'regionsRecording': total_recording,
                             'recordersStarted': total_started,
                             'recordersCreated': total_created,
                         })
                     except Exception:
                         pass

            elif setting_id == "org-1":  # Region restriction SCP
                 from common.aws_lib import assume_role, enforce_region_restriction_scp
                 
                 log("Initializing Region Restriction SCP Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 snapshot_keys = []
                 try:
                     pre = snapshot_module.capture_pre_state(mgmt_session, setting_id, 'org-root', mgmt_session)
                     sk = snapshot_module.save_snapshot(connection_id, setting_id, 'org-root', pre)
                     snapshot_keys.append(sk)
                 except Exception:
                     pass
                 try:
                     policy_id = enforce_region_restriction_scp(mgmt_session)
                     log(f"SCP FleetMarshal-Restrict-Regions applied ({policy_id}).", "SUCCESS")
                     _log_audit(user, connection_id, setting_id, f"Region restriction SCP applied ({policy_id})")
                     for sk in snapshot_keys:
                         try:
                             snapshot_module.mark_snapshot_applied(connection_id, sk, {'scpApplied': 'FleetMarshal-Restrict-Regions', 'policyId': policy_id})
                         except Exception:
                             pass
                 except Exception as e:
                     log(f"Failed to apply region restriction SCP: {e}", "ERROR")

            elif setting_id == "org-2":  # Protect org / security services SCP
                 from common.aws_lib import assume_role, enforce_security_services_scp
                 
                 log("Initializing Protect Security Services SCP Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 snapshot_keys = []
                 try:
                     pre = snapshot_module.capture_pre_state(mgmt_session, setting_id, 'org-root', mgmt_session)
                     sk = snapshot_module.save_snapshot(connection_id, setting_id, 'org-root', pre)
                     snapshot_keys.append(sk)
                 except Exception:
                     pass
                 try:
                     policy_id = enforce_security_services_scp(mgmt_session)
                     log(f"SCP FleetMarshal-Protect-Security-Services applied ({policy_id}).", "SUCCESS")
                     _log_audit(user, connection_id, setting_id, f"Protect security services SCP applied ({policy_id})")
                     for sk in snapshot_keys:
                         try:
                             snapshot_module.mark_snapshot_applied(connection_id, sk, {'scpApplied': 'FleetMarshal-Protect-Security-Services', 'policyId': policy_id})
                         except Exception:
                             pass
                 except Exception as e:
                     log(f"Failed to apply protect-security-services SCP: {e}", "ERROR")

            elif setting_id == "monitor-4":  # Access Analyzer
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_access_analyzer

                 log("Initializing Access Analyzer Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 accounts = get_all_accounts(mgmt_session)
                 snapshot_keys = []
                 total_created = 0
                 total_active = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     try:
                         target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                             mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                             session_name="FleetMarshalRemediation")
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass
                         result = enforce_access_analyzer(target_session)
                         total_created += result.get('analyzersCreated', 0)
                         total_active += result.get('regionsActive', 0)
                         log(f"  [{acc_id}] Access Analyzer active={result.get('regionsActive', 0)} created={result.get('analyzersCreated', 0)}", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {e}", "ERROR")
                 log(f"Access Analyzer remediation complete. active={total_active} created={total_created}", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Access Analyzer enabled (active={total_active}, created={total_created})")
                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'regionsActive': total_active, 'analyzersCreated': total_created})
                     except Exception:
                         pass

            elif setting_id == "storage-4":  # AMI / snapshot public block
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_ami_snapshot_public_block

                 log("Initializing AMI/Snapshot Public Block Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 accounts = get_all_accounts(mgmt_session)
                 snapshot_keys = []
                 total_images = 0
                 total_snaps = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     try:
                         target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                             mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                             session_name="FleetMarshalRemediation")
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass
                         result = enforce_ami_snapshot_public_block(target_session)
                         total_images += result.get('imagesBlocked', 0)
                         total_snaps += result.get('snapshotsBlocked', 0)
                         log(f"  [{acc_id}] imagesBlocked={result.get('imagesBlocked', 0)} snapshotsBlocked={result.get('snapshotsBlocked', 0)}", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {e}", "ERROR")
                 log(f"AMI/snapshot public block complete. images={total_images} snapshots={total_snaps}", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"AMI/snapshot public block (images={total_images}, snapshots={total_snaps})")
                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'imagesBlocked': total_images, 'snapshotsBlocked': total_snaps})
                     except Exception:
                         pass

            elif setting_id == "compute-2":  # IMDS hop limit
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_imds_hop_limit

                 log("Initializing IMDS Hop Limit Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 accounts = get_all_accounts(mgmt_session)
                 snapshot_keys = []
                 total_regions = 0
                 total_instances = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     try:
                         target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                             mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                             session_name="FleetMarshalRemediation")
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass
                         result = enforce_imds_hop_limit(target_session)
                         total_regions += result.get('regionsUpdated', 0)
                         total_instances += result.get('instancesUpdated', 0)
                         log(f"  [{acc_id}] regionsUpdated={result.get('regionsUpdated', 0)} instancesUpdated={result.get('instancesUpdated', 0)}", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {e}", "ERROR")
                 log(f"IMDS hop limit remediation complete. regions={total_regions} instances={total_instances}", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"IMDS hop limit set (regions={total_regions}, instances={total_instances})")
                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'regionsUpdated': total_regions, 'instancesUpdated': total_instances})
                     except Exception:
                         pass

            elif setting_id == "account-1":  # Security alternate contact
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enforce_security_contact

                 log("Initializing Security Contact Remediation...", "INFO")
                 if not os.environ.get('FLEETMARSHAL_SECURITY_CONTACT_EMAIL'):
                     log("FLEETMARSHAL_SECURITY_CONTACT_EMAIL is not set; cannot remediate account-1.", "ERROR")
                 else:
                     mgmt_role_arn = conn.get('roleArn')
                     mgmt_ext_id = conn.get('externalId')
                     mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                     mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                     accounts = get_all_accounts(mgmt_session)
                     snapshot_keys = []
                     total_fixed = 0
                     for acc in accounts:
                         acc_id = acc['Id']
                         try:
                             target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                                 mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                                 session_name="FleetMarshalRemediation")
                             try:
                                 pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                                 sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                                 snapshot_keys.append(sk)
                             except Exception:
                                 pass
                             enforce_security_contact(target_session)
                             total_fixed += 1
                             log(f"  [{acc_id}] SECURITY alternate contact set.", "SUCCESS")
                         except Exception as e:
                             log(f"  [{acc_id}] Failed: {e}", "ERROR")
                     log(f"Security contact remediation complete. accounts={total_fixed}", "SUCCESS")
                     _log_audit(user, connection_id, setting_id, f"SECURITY contact set on {total_fixed} accounts")
                     for sk in snapshot_keys:
                         try:
                             snapshot_module.mark_snapshot_applied(connection_id, sk, {'accountsUpdated': total_fixed})
                         except Exception:
                             pass

            elif setting_id == "org-3":  # Mandatory tag policy
                 from common.aws_lib import assume_role, enforce_mandatory_tag_policy

                 log("Initializing Mandatory Tag Policy Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 snapshot_keys = []
                 try:
                     pre = snapshot_module.capture_pre_state(mgmt_session, setting_id, 'org-root', mgmt_session)
                     sk = snapshot_module.save_snapshot(connection_id, setting_id, 'org-root', pre)
                     snapshot_keys.append(sk)
                 except Exception:
                     pass
                 try:
                     policy_id = enforce_mandatory_tag_policy(mgmt_session)
                     log(f"Tag policy FleetMarshal-Mandatory-Cost-Tags applied ({policy_id}).", "SUCCESS")
                     _log_audit(user, connection_id, setting_id, f"Mandatory tag policy applied ({policy_id})")
                     for sk in snapshot_keys:
                         try:
                             snapshot_module.mark_snapshot_applied(connection_id, sk, {'tagPolicyApplied': 'FleetMarshal-Mandatory-Cost-Tags', 'policyId': policy_id})
                         except Exception:
                             pass
                 except Exception as e:
                     log(f"Failed to apply mandatory tag policy: {e}", "ERROR")

            elif setting_id == "org-4":  # Deny IAM user credentials SCP
                 from common.aws_lib import assume_role, enforce_deny_iam_user_scp

                 log("Initializing Deny IAM User Credentials SCP Remediation...", "INFO")
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 snapshot_keys = []
                 try:
                     pre = snapshot_module.capture_pre_state(mgmt_session, setting_id, 'org-root', mgmt_session)
                     sk = snapshot_module.save_snapshot(connection_id, setting_id, 'org-root', pre)
                     snapshot_keys.append(sk)
                 except Exception:
                     pass
                 try:
                     policy_id = enforce_deny_iam_user_scp(mgmt_session)
                     log(f"SCP FleetMarshal-Deny-IAM-User-Credentials applied ({policy_id}).", "SUCCESS")
                     _log_audit(user, connection_id, setting_id, f"Deny IAM user credentials SCP applied ({policy_id})")
                     for sk in snapshot_keys:
                         try:
                             snapshot_module.mark_snapshot_applied(connection_id, sk, {'scpApplied': 'FleetMarshal-Deny-IAM-User-Credentials', 'policyId': policy_id})
                         except Exception:
                             pass
                 except Exception as e:
                     log(f"Failed to apply deny IAM user SCP: {e}", "ERROR")

            elif setting_id == "storage-2":  # S3 Bucket Encryption
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, encrypt_s3_buckets
                 
                 log("Initializing S3 Encryption Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_buckets = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         count = encrypt_s3_buckets(target_session)
                         total_buckets += count
                         log(f"  [{acc_id}] Encrypted {count} buckets.", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Encrypted {total_buckets} buckets across {len(accounts)} accounts.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Encrypted {total_buckets} S3 buckets")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'encryptedBuckets': total_buckets})
                     except Exception:
                         pass

            elif setting_id == "db-1":  # DynamoDB PITR
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enable_dynamodb_pitr
                 
                 log("Initializing DynamoDB PITR Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_tables = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         count = enable_dynamodb_pitr(target_session)
                         total_tables += count
                         log(f"  [{acc_id}] Enabled PITR on {count} tables.", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Enabled PITR on {total_tables} tables across {len(accounts)} accounts.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Enabled PITR on {total_tables} DynamoDB tables")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'pitrTables': total_tables})
                     except Exception:
                         pass

            elif setting_id == "logging-1":  # CloudTrail Multi-Region
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, ensure_cloudtrail_multiregion
                 
                 log("Initializing CloudTrail Multi-Region Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_fixed = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         result = ensure_cloudtrail_multiregion(target_session, acc_id)
                         if result == 'already_compliant':
                             log(f"  [{acc_id}] Already has multi-region trail.", "INFO")
                         else:
                             total_fixed += 1
                             log(f"  [{acc_id}] CloudTrail {result}.", "SUCCESS")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Fixed {total_fixed}/{len(accounts)} accounts.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"CloudTrail multi-region enabled in {total_fixed} accounts")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'fixedAccounts': total_fixed})
                     except Exception:
                         pass

            elif setting_id == "logging-2":  # CloudTrail Log Validation
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enable_cloudtrail_validation
                 
                 log("Initializing CloudTrail Log Validation Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_trails = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         count = enable_cloudtrail_validation(target_session)
                         total_trails += count
                         if count:
                             log(f"  [{acc_id}] Enabled validation on {count} trails.", "SUCCESS")
                         else:
                             log(f"  [{acc_id}] All trails already have validation.", "INFO")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Enabled validation on {total_trails} trails across {len(accounts)} accounts.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Enabled log validation on {total_trails} CloudTrail trails")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'validatedTrails': total_trails})
                     except Exception:
                         pass

            elif setting_id == "logging-3":  # S3 Access Logging for CloudTrail
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, enable_cloudtrail_bucket_logging
                 
                 log("Initializing CloudTrail Bucket Logging Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_buckets = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         count = enable_cloudtrail_bucket_logging(target_session, acc_id)
                         total_buckets += count
                         if count:
                             log(f"  [{acc_id}] Enabled logging on {count} buckets.", "SUCCESS")
                         else:
                             log(f"  [{acc_id}] All CloudTrail buckets already have logging.", "INFO")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Enabled S3 access logging on {total_buckets} buckets.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Enabled S3 access logging on {total_buckets} CloudTrail buckets")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'loggedBuckets': total_buckets})
                     except Exception:
                         pass

            elif setting_id == "monitor-1":  # Unauthorized API Alarm
                 from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, create_unauthorized_api_alarm
                 
                 log("Initializing Unauthorized API Alarm Remediation...", "INFO")
                 
                 mgmt_role_arn = conn.get('roleArn')
                 mgmt_ext_id = conn.get('externalId')
                 mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                 mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
                 
                 accounts = get_all_accounts(mgmt_session)
                 log(f"Found {len(accounts)} accounts to remediate.", "INFO")
                 
                 snapshot_keys = []
                 total_created = 0
                 for acc in accounts:
                     acc_id = acc['Id']
                     acc_name = acc['Name']
                     log(f"Processing Account: {acc_name} ({acc_id})", "INFO")
                     try:
                         if acc_id == mgmt_account_id:
                             target_session = mgmt_session
                         else:
                             member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                             target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="FleetMarshalRemediation")
                         
                         try:
                             pre = snapshot_module.capture_pre_state(target_session, setting_id, acc_id)
                             sk = snapshot_module.save_snapshot(connection_id, setting_id, acc_id, pre)
                             snapshot_keys.append(sk)
                         except Exception:
                             pass

                         result = create_unauthorized_api_alarm(target_session)
                         if result == 'created':
                             total_created += 1
                             log(f"  [{acc_id}] Metric filter and alarm created.", "SUCCESS")
                         else:
                             log(f"  [{acc_id}] Alarm already exists.", "INFO")
                     except Exception as e:
                         log(f"  [{acc_id}] Failed: {str(e)}", "ERROR")
                 
                 log(f"Remediation complete. Created alarms in {total_created}/{len(accounts)} accounts.", "SUCCESS")
                 _log_audit(user, connection_id, setting_id, f"Created unauthorized API alarm in {total_created} accounts")

                 for sk in snapshot_keys:
                     try:
                         snapshot_module.mark_snapshot_applied(connection_id, sk, {'createdAlarms': total_created})
                     except Exception:
                         pass

            elif setting_id == "bedrock-4":
                  from common.aws_lib import assume_role
                  
                  log("Initializing AI Services Opt-out Policy Remediation...", "INFO")
                  
                  # 1. Management Session
                  mgmt_role_arn = conn.get('roleArn') 
                  mgmt_ext_id = conn.get('externalId')
                  mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
                  org = mgmt_session.client('organizations')
                  
                  # --- Snapshot: capture state before remediation ---
                  snapshot_keys = []
                  try:
                      pre = snapshot_module.capture_pre_state(mgmt_session, setting_id, 'org-root', mgmt_session)
                      sk = snapshot_module.save_snapshot(connection_id, setting_id, 'org-root', pre)
                      snapshot_keys.append(sk)
                  except Exception as se:
                      log(f"Warning: Failed to capture snapshot: {se}", "WARNING")
                  
                  # 2. Enable policy type if disabled
                  roots = org.list_roots().get('Roots', [])
                  if not roots:
                      raise ValueError("No organization root found")
                  root_id = roots[0]['Id']
                  
                  type_enabled = False
                  for p_type in roots[0].get('PolicyTypes', []):
                      if p_type.get('Type') == 'AISERVICES_OPT_OUT_POLICY' and p_type.get('Status') == 'ENABLED':
                          type_enabled = True
                          break
                  
                  if not type_enabled:
                      log("Enabling AISERVICES_OPT_OUT_POLICY type...", "INFO")
                      org.enable_policy_type(RootId=root_id, PolicyType='AISERVICES_OPT_OUT_POLICY')
                      # enable_policy_type is asynchronous — create_policy fails
                      # with PolicyTypeNotEnabled until Status is ENABLED.
                      deadline = time.time() + 30
                      while time.time() < deadline:
                          roots = org.list_roots().get('Roots', [])
                          enabled_now = any(
                              p.get('Type') == 'AISERVICES_OPT_OUT_POLICY' and p.get('Status') == 'ENABLED'
                              for r in roots for p in r.get('PolicyTypes', [])
                          )
                          if enabled_now:
                              break
                          time.sleep(2)
                      else:
                          log("AISERVICES_OPT_OUT_POLICY type is still enabling; proceeding", "WARNING")
                  
                  # 3. Create or update the AI Services Opt-out Policy
                  policy_name = "FleetMarshal-AI-Opt-Out"
                  policy_content = {
                      "services": {
                          "default": {
                              "opt_out_policy": {
                                  "@@assign": "optOut"
                              }
                          }
                      }
                  }
                  
                  # Check if policy already exists
                  policies = org.list_policies(Filter='AISERVICES_OPT_OUT_POLICY').get('Policies', [])
                  existing_policy = next((p for p in policies if p['Name'] == policy_name), None)
                  
                  if existing_policy:
                      log(f"Policy {policy_name} already exists. Updating...", "INFO")
                      org.update_policy(
                          PolicyId=existing_policy['Id'],
                          Content=json.dumps(policy_content),
                          Description='Opt out of all AI services data training organization-wide'
                      )
                      policy_id = existing_policy['Id']
                  else:
                      log(f"Creating Policy {policy_name}...", "INFO")
                      create_resp = org.create_policy(
                          Name=policy_name,
                          Description='Opt out of all AI services data training organization-wide',
                          Content=json.dumps(policy_content),
                          Type='AISERVICES_OPT_OUT_POLICY'
                      )
                      policy_id = create_resp['Policy']['PolicySummary']['Id']
                  
                  # 4. Attach policy to Root if not already attached
                  attached = org.list_policies_for_target(TargetId=root_id, Filter='AISERVICES_OPT_OUT_POLICY').get('Policies', [])
                  is_attached = any(p['Id'] == policy_id for p in attached)
                  if not is_attached:
                      log(f"Attaching policy {policy_name} ({policy_id}) to Root {root_id}...", "INFO")
                      org.attach_policy(PolicyId=policy_id, TargetId=root_id)
                  
                  log("AI Services Opt-out policy successfully created and attached.", "SUCCESS")
                  _log_audit(user, connection_id, setting_id, "Enforced AI services opt-out policy organization-wide")
                  
                  for sk in snapshot_keys:
                      try:
                          snapshot_module.mark_snapshot_applied(connection_id, sk, {'typeEnabled': True, 'policyId': policy_id})
                      except Exception:
                          pass

            else:
                 log(f"No auto-remediation implemented for {setting_id} yet.", "WARNING")
            
        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "message": "Remediation finished.",
                "settingId": setting_id,
                "executionLog": execution_log
            }, default=decimal_default)
        }

    except Exception as e:
        print(f"Error: {e}")
        # Log failure to audit trail
        try:
            if 'user' in locals() and 'connection_id' in locals():
                _log_audit(user, connection_id, setting_id, f"FAILED: {str(e)}", result='failure')
        except Exception:
            pass
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "error": str(e),
                "executionLog": execution_log if 'execution_log' in locals() else []
            })
        }


def _log_audit(user, connection_id, setting_id, details_msg, result='success'):
    """Helper to write an audit log entry after remediation."""
    try:
        log_action(
            tenant_id=user['tenantId'],
            connection_id=connection_id,
            action=f"remediate_{setting_id}",
            details={"settingId": setting_id, "summary": details_msg},
            user_email=user['email'],
            result=result,
            category='remediation',
        )
    except Exception as e:
        print(f"[AUDIT] Failed to log audit entry: {e}")


def _dry_run_preview(conn, setting_id, log):
    """
    Performs read-only checks and returns a preview of what remediation would do.
    """
    from common.aws_lib import assume_role, chained_assume_role, get_all_accounts, check_s3_public_access, get_all_regions

    preview = []
    mgmt_role_arn = conn.get('roleArn')
    mgmt_ext_id = conn.get('externalId')
    mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
    mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
    accounts = get_all_accounts(mgmt_session)
    log(f"Preview: Found {len(accounts)} accounts.", "INFO")

    if setting_id == 'storage-1':
        for acc in accounts:
            acc_id = acc['Id']
            try:
                if acc_id == mgmt_account_id:
                    target_session = mgmt_session
                else:
                    member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                    target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="DryRunPreview")

                public_buckets = check_s3_public_access(target_session)
                if public_buckets:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "Block Public Access will be enabled",
                        "affected": public_buckets
                    })
                    log(f"  [{acc_id}] {len(public_buckets)} bucket(s) would be fixed.", "INFO")
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'storage-3':
        from concurrent.futures import ThreadPoolExecutor, as_completed

        EBS_DOC_URL = "https://docs.aws.amazon.com/ebs/latest/userguide/ebs-encryption.html"

        def _count_volumes(ec2_client):
            """Count total and unencrypted EBS volumes in a region."""
            total = 0
            unencrypted = 0
            try:
                paginator = ec2_client.get_paginator('describe_volumes')
                for page in paginator.paginate():
                    for vol in page.get('Volumes', []):
                        total += 1
                        if not vol.get('Encrypted', False):
                            unencrypted += 1
            except Exception:
                pass
            return total, unencrypted

        def _check_ebs_account(acc):
            acc_id = acc['Id']
            try:
                if acc_id == mgmt_account_id:
                    target_session = mgmt_session
                else:
                    member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                    target_session = chained_assume_role(mgmt_session, member_role_arn, session_name="DryRunPreview")

                regions = get_all_regions(target_session)

                def _check_region(region):
                    try:
                        ec2 = target_session.client('ec2', region_name=region)
                        resp = ec2.get_ebs_encryption_by_default()
                        if not resp.get('EbsEncryptionByDefault', False):
                            total, unencrypted = _count_volumes(ec2)
                            return {
                                "region": region,
                                "totalVolumes": total,
                                "unencryptedVolumes": unencrypted,
                            }
                    except Exception:
                        pass
                    return None

                region_details = []
                with ThreadPoolExecutor(max_workers=8) as region_pool:
                    for result in region_pool.map(_check_region, regions):
                        if result:
                            region_details.append(result)

                if region_details:
                    total_volumes = sum(r["totalVolumes"] for r in region_details)
                    total_unencrypted = sum(r["unencryptedVolumes"] for r in region_details)
                    return {
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "EBS Encryption will be enabled",
                        "affectedRegions": [r["region"] for r in region_details],
                        "volumeDetails": region_details,
                        "totalVolumes": total_volumes,
                        "unencryptedVolumes": total_unencrypted,
                        "awsDocUrl": EBS_DOC_URL,
                        "awsDocLabel": "EBS Encryption",
                        "guidance": (
                            "Enabling EBS encryption by default only affects NEW volumes. "
                            f"{total_unencrypted} existing unencrypted volume(s) across "
                            f"{len(region_details)} region(s) will need manual encryption."
                        ),
                    }
            except Exception as e:
                return {"accountId": acc_id, "error": str(e)}
            return None

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(_check_ebs_account, acc) for acc in accounts]
            for future in as_completed(futures):
                result = future.result()
                if result:
                    preview.append(result)

    elif setting_id == 'iam-1':
        preview.append({
            "action": "SCP 'FleetMarshal-Root-Lockdown' will be created/updated and attached to Organization Root",
            "impact": "Root user sign-in will be effectively disabled for all member accounts"
        })
        log("Preview: Root Lockdown SCP would be applied.", "INFO")

    elif setting_id == 'iam-5':
        from common.scanners import check_password_policy
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_password_policy(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "Password policy will be updated to require uppercase characters",
                        "findings": result['findings']
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'iam-3':
        from common.scanners import check_iam_user_mfa
        IAM_MFA_DOC = "https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable.html"
        preview.append({
            "action": "FleetMarshal cannot enroll MFA devices for IAM users.",
            "impact": "Each console user must add a virtual or hardware MFA device themselves. Fix Issue will not change this control.",
            "guidance": "Review the users below, then have each person sign in and enable MFA in the IAM console.",
            "awsDocUrl": IAM_MFA_DOC,
            "awsDocLabel": "Enable MFA for IAM users",
        })
        log("Preview: IAM user MFA is scan-only (cannot be auto-remediated).", "INFO")
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(
                    mgmt_session,
                    f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation",
                    session_name="DryRunPreview",
                )
                result = check_iam_user_mfa(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "Console IAM users missing MFA",
                        "findings": result['findings'][:50],
                        "affected": result['findings'][:50],
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'monitor-2':
        from common.scanners import check_guardduty
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_guardduty(target_session)
                if not result['compliant']:
                    preview.append({"accountId": acc_id, "accountName": acc.get('Name', acc_id), "action": "GuardDuty will be enabled in all regions", "findings": result['findings'][:20]})
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'monitor-3':
        from common.scanners import check_security_hub
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_security_hub(target_session)
                if not result['compliant']:
                    preview.append({"accountId": acc_id, "accountName": acc.get('Name', acc_id), "action": "Security Hub and CIS Foundations standard will be enabled", "findings": result['findings'][:20]})
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'logging-4':
        from common.scanners import check_config_recorder
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_config_recorder(target_session)
                if not result['compliant']:
                    preview.append({"accountId": acc_id, "accountName": acc.get('Name', acc_id), "action": "AWS Config recorder will be created/started", "findings": result['findings'][:20]})
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'org-1':
        from common.scanners import check_region_restriction_scp
        result = check_region_restriction_scp(mgmt_session)
        if not result['compliant']:
            preview.append({"action": "SCP 'FleetMarshal-Restrict-Regions' will be created/updated and attached to Organization Root", "findings": result['findings']})

    elif setting_id == 'org-2':
        from common.scanners import check_security_services_scp
        result = check_security_services_scp(mgmt_session)
        if not result['compliant']:
            preview.append({"action": "SCP 'FleetMarshal-Protect-Security-Services' will be created/updated and attached to Organization Root", "findings": result['findings']})

    elif setting_id == 'monitor-4':
        from common.scanners import check_access_analyzer
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_access_analyzer(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "IAM Access Analyzer (ACCOUNT) will be created in us-east-1",
                        "findings": result['findings'][:20],
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'storage-4':
        from common.scanners import check_ami_snapshot_public_block
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_ami_snapshot_public_block(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "AMI and EBS snapshot block-public-access will be enabled in all regions",
                        "findings": result['findings'][:20],
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'compute-2':
        from common.scanners import check_imds_hop_limit
        from common.aws_lib import get_all_regions
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                regions = get_all_regions(target_session)
                result = check_imds_hop_limit(target_session, regions)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "IMDS hop limit will be set to 1 for non-container hosts",
                        "findings": result['findings'][:20],
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'account-1':
        from common.scanners import check_security_contact
        if not os.environ.get('FLEETMARSHAL_SECURITY_CONTACT_EMAIL'):
            preview.append({
                "action": "SECURITY alternate contact remediation requires FLEETMARSHAL_SECURITY_CONTACT_EMAIL",
                "findings": ['Environment variable FLEETMARSHAL_SECURITY_CONTACT_EMAIL is not set'],
            })
        else:
            for acc in accounts:
                acc_id = acc['Id']
                try:
                    target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                    result = check_security_contact(target_session)
                    if not result['compliant']:
                        preview.append({
                            "accountId": acc_id,
                            "accountName": acc.get('Name', acc_id),
                            "action": "SECURITY alternate contact will be set",
                            "findings": result['findings'],
                        })
                except Exception as e:
                    preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'org-3':
        from common.scanners import check_mandatory_tag_policy
        result = check_mandatory_tag_policy(mgmt_session)
        if not result['compliant']:
            preview.append({
                "action": "TAG_POLICY 'FleetMarshal-Mandatory-Cost-Tags' will be created/updated and attached to Organization Root",
                "findings": result['findings'],
            })

    elif setting_id == 'org-4':
        from common.scanners import check_deny_iam_user_scp
        result = check_deny_iam_user_scp(mgmt_session)
        if not result['compliant']:
            preview.append({
                "action": "SCP 'FleetMarshal-Deny-IAM-User-Credentials' will be created/updated and attached to Organization Root",
                "findings": result['findings'],
            })

    elif setting_id == 'iam-6':
        from common.scanners import check_sts_token_version
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_sts_token_version(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "STS global endpoint token version will be set to v2Token",
                        "findings": result['findings']
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'compute-1':
        from common.scanners import check_imdsv2
        from common.aws_lib import get_all_regions
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                regions = get_all_regions(target_session)
                result = check_imdsv2(target_session, regions)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "Account IMDS defaults and non-compliant instances will require IMDSv2",
                        "findings": result['findings'][:20],
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'storage-2':
        from common.scanners import check_s3_encryption
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_s3_encryption(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "AES256 encryption will be applied",
                        "affected": result['findings']
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'db-1':
        from common.scanners import check_dynamodb_pitr
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_dynamodb_pitr(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "PITR will be enabled",
                        "affected": result['findings']
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id in ('logging-1', 'logging-2'):
        from common.scanners import check_cloudtrail
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                ct_results = check_cloudtrail(target_session)
                result = ct_results[setting_id]
                if not result['compliant']:
                    action = "Multi-region trail will be created/updated" if setting_id == 'logging-1' else "Log file validation will be enabled"
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": action,
                        "findings": result['findings']
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'logging-3':
        from common.scanners import check_cloudtrail_s3_logging
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_cloudtrail_s3_logging(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "S3 access logging will be enabled on CloudTrail buckets",
                        "findings": result['findings']
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'monitor-1':
        from common.scanners import check_unauthorized_api_alarm
        for acc in accounts:
            acc_id = acc['Id']
            try:
                target_session = mgmt_session if acc_id == mgmt_account_id else chained_assume_role(mgmt_session, f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation", session_name="DryRunPreview")
                result = check_unauthorized_api_alarm(target_session)
                if not result['compliant']:
                    preview.append({
                        "accountId": acc_id,
                        "accountName": acc.get('Name', acc_id),
                        "action": "Metric filter and CloudWatch alarm will be created",
                        "findings": result['findings']
                    })
            except Exception as e:
                preview.append({"accountId": acc_id, "error": str(e)})

    elif setting_id == 'bedrock-4':
        preview.append({
            "action": "AISERVICES_OPT_OUT_POLICY type will be enabled, policy 'FleetMarshal-AI-Opt-Out' will be created/updated and attached to Organization Root",
            "impact": "AI model training opt-out will be enforced for all member accounts"
        })
        log("Preview: AI Opt-out policy would be applied.", "INFO")

    else:
        from common.preview_catalog import ACCOUNT_PREVIEW_SPECS, ORG_PREVIEW_SPECS, build_preview
        if setting_id in ACCOUNT_PREVIEW_SPECS or setting_id in ORG_PREVIEW_SPECS:
            preview.extend(build_preview(setting_id, mgmt_session, mgmt_account_id, accounts, log))
        else:
            preview.append({"message": f"No preview available for {setting_id}"})

    return preview


def remediate_worker(event, context):
    """Async worker invoked by remediate(). Not attached to API Gateway."""
    from jobs import finish_from_http_result, fail_job

    job_id = event['jobId']
    fake_event = {
        'body': json.dumps({
            'connectionId': event['connectionId'],
            'settingId': event['settingId'],
            'dryRun': event.get('dryRun', False),
        }),
        'requestContext': {
            'authorizer': {'claims': {'email': event['userEmail']}}
        },
        '_sync': True,
    }
    try:
        _worker_log.info(
            "remediate_worker started",
            jobId=job_id,
            connectionId=event.get('connectionId'),
            settingId=event.get('settingId'),
            dryRun=event.get('dryRun', False),
        )
        result = remediate(fake_event, context)
        finish_from_http_result(job_id, result)
        maybe_invalidate_after_http(result, event.get('connectionId'))
        return result
    except Exception as e:
        _worker_log.exception(
            "remediate_worker failed",
            jobId=job_id,
            connectionId=event.get('connectionId'),
            settingId=event.get('settingId'),
            error=str(e),
        )
        fail_job(job_id, str(e))
        raise

