"""
Revert System for FleetMarshal.

Restores AWS configurations to their pre-remediation state using
snapshots captured during Phase 2. Each revert function reads the
preState from the snapshot and makes the inverse AWS API calls.
"""
import boto3
import os
import json
import time
from common.access_mode import read_only_http_response
from common.billing_flag import billing_enabled
from common.utils import get_user_tenant
from common.encoders import decimal_default
from common.audit import log_action
from common.http_cache import maybe_invalidate_after_http
import snapshot as snapshot_module

dynamodb = boto3.resource('dynamodb')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


# ---------------------------------------------------------------------------
#  POST /revert — main handler
# ---------------------------------------------------------------------------

def revert_handler(event, context):
    """
    Reverts a previously remediated setting to its pre-remediation state.
    Accepts: { connectionId, settingId }
    """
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
                "body": json.dumps({"error": "Admin role required to revert"})
            }

        # Tier gate — free trial users cannot revert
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

        log(f"Starting revert for {setting_id}...", "INFO")

        # Find applied snapshots for this setting
        snapshots = snapshot_module.list_snapshots(connection_id, setting_id=setting_id)
        applied = [s for s in snapshots if s.get('status') == 'applied']

        if not applied:
            log(f"No applied snapshots found for {setting_id}. Nothing to revert.", "WARNING")
            return {
                "statusCode": 200,
                "headers": CORS_HEADERS,
                "body": json.dumps({
                    "settingId": setting_id,
                    "reverted": False,
                    "message": "No applied snapshots found to revert",
                    "executionLog": execution_log
                }, default=decimal_default)
            }

        from jobs import maybe_accept
        queued = maybe_accept(
            event,
            job_type='revert',
            function_name=os.environ.get('REVERT_WORKER_FUNCTION', 'fleetmarshal-dev-revertWorker'),
            payload={
                'connectionId': connection_id,
                'settingId': setting_id,
                'userEmail': user['email'],
            },
            tenant_id=user['tenantId'],
            connection_id=connection_id,
            extra={'settingId': setting_id},
            message='Revert started',
        )
        if queued:
            return queued

        log(f"Found {len(applied)} snapshot(s) to revert.", "INFO")

        # Execute revert for each snapshot
        reverted_count = 0
        for snap in applied:
            pre_state = snap.get('preState', {})
            account_id = snap.get('accountId', 'unknown')

            try:
                log(f"Reverting {setting_id} for account {account_id}...", "INFO")
                _revert_setting(conn, setting_id, pre_state, account_id, log)

                # Mark snapshot as reverted
                snapshot_module.mark_snapshot_reverted(connection_id, snap['sk'])
                reverted_count += 1
                log(f"  [{account_id}] Reverted successfully.", "SUCCESS")
            except Exception as e:
                log(f"  [{account_id}] Revert failed: {e}", "ERROR")

        log(f"Revert complete. {reverted_count}/{len(applied)} account(s) reverted.", "SUCCESS")

        log_action(
            tenant_id=user['tenantId'],
            connection_id=connection_id,
            action='revert',
            details={'settingId': setting_id, 'revertedCount': reverted_count},
            user_email=user['email'],
            result='success' if reverted_count > 0 else 'no-op',
            category='remediation'
        )

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "settingId": setting_id,
                "reverted": True,
                "revertedCount": reverted_count,
                "executionLog": execution_log
            }, default=decimal_default)
        }

    except Exception as e:
        log(f"Fatal error: {e}", "ERROR")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "error": str(e),
                "executionLog": execution_log
            }, default=decimal_default)
        }


# ---------------------------------------------------------------------------
#  POST /revert-all — revert ALL applied snapshots for a connection
# ---------------------------------------------------------------------------

def revert_all_handler(event, context):
    """
    Reverts all applied snapshots for a connection.
    Accepts: { connectionId }
    """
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

        if not connection_id:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Missing connectionId"})
            }

        # RBAC & Isolation
        user = get_user_tenant(event)
        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Admin role required to revert"})
            }

        # Tier gate — free trial users cannot revert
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

        log("Starting revert-all...", "INFO")

        # Find ALL applied snapshots (no setting_id filter)
        all_snapshots = snapshot_module.list_snapshots(connection_id)
        applied = [s for s in all_snapshots if s.get('status') == 'applied']

        if not applied:
            log("No applied snapshots found. Nothing to revert.", "WARNING")
            return {
                "statusCode": 200,
                "headers": CORS_HEADERS,
                "body": json.dumps({
                    "reverted": False,
                    "message": "No applied snapshots found to revert",
                    "executionLog": execution_log
                }, default=decimal_default)
            }

        from jobs import maybe_accept
        queued = maybe_accept(
            event,
            job_type='revert_all',
            function_name=os.environ.get('REVERT_ALL_WORKER_FUNCTION', 'fleetmarshal-dev-revertAllWorker'),
            payload={
                'connectionId': connection_id,
                'userEmail': user['email'],
            },
            tenant_id=user['tenantId'],
            connection_id=connection_id,
            message='Revert-all started',
        )
        if queued:
            return queued

        result = revert_all_applied(
            conn,
            user_email=user['email'],
            reason='manual_revert_all',
            execution_log=execution_log,
        )

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "reverted": result['revertedCount'] > 0,
                "revertedCount": result['revertedCount'],
                "totalApplied": result['totalApplied'],
                "errors": result.get('errors') or [],
                "executionLog": result.get('executionLog') or execution_log,
            }, default=decimal_default)
        }

    except Exception as e:
        log(f"Fatal error: {e}", "ERROR")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "error": str(e),
                "executionLog": execution_log
            }, default=decimal_default)
        }


def revert_all_applied(conn, *, user_email='', reason='manual', execution_log=None):
    """
    Revert every applied remediation snapshot for a connection.

    Shared by manual revert-all, disconnect restore, and trial-expiry restore.
    Does not enforce subscription tier — callers gate that when needed.
    """
    if execution_log is None:
        execution_log = []

    def log(message, status="INFO"):
        print(f"[{status}] {message}")
        execution_log.append({
            "message": message,
            "status": status,
            "timestamp": time.time()
        })

    connection_id = conn.get('id')
    if not connection_id:
        raise ValueError('Connection missing id')

    all_snapshots = snapshot_module.list_snapshots(connection_id)
    applied = [s for s in all_snapshots if s.get('status') == 'applied']

    if not applied:
        log("No applied snapshots found. Nothing to revert.", "WARNING")
        return {
            'reverted': False,
            'revertedCount': 0,
            'totalApplied': 0,
            'errors': [],
            'executionLog': execution_log,
            'message': 'No applied remediation snapshots to restore.',
            'reason': reason,
        }

    log(f"Found {len(applied)} snapshot(s) to revert across all settings.", "INFO")

    reverted_count = 0
    errors = []
    for snap in applied:
        setting_id = snap.get('sk', '').split('#')[0] if '#' in snap.get('sk', '') else 'unknown'
        pre_state = snap.get('preState', {})
        account_id = snap.get('accountId', 'unknown')

        try:
            log(f"Reverting {setting_id} for account {account_id}...", "INFO")
            _revert_setting(conn, setting_id, pre_state, account_id, log)
            snapshot_module.mark_snapshot_reverted(connection_id, snap['sk'])
            reverted_count += 1
            log(f"  [{account_id}] {setting_id} reverted.", "SUCCESS")
        except Exception as e:
            msg = f"[{account_id}] {setting_id} revert failed: {e}"
            log(msg, "ERROR")
            errors.append(msg)

    log(f"Revert-all complete. {reverted_count}/{len(applied)} reverted.", "SUCCESS")

    try:
        log_action(
            tenant_id=conn.get('tenantId', ''),
            connection_id=connection_id,
            action='restore_remediations',
            details={
                'revertedCount': reverted_count,
                'totalApplied': len(applied),
                'errorCount': len(errors),
                'reason': reason,
            },
            user_email=user_email or 'system',
            result='success' if reverted_count > 0 and not errors else (
                'failure' if errors else 'success'
            ),
            category='remediation',
        )
    except Exception as audit_err:
        print(f"[REVERT] audit log failed: {audit_err}")

    return {
        'reverted': reverted_count > 0,
        'revertedCount': reverted_count,
        'totalApplied': len(applied),
        'errors': errors,
        'executionLog': execution_log,
        'message': (
            f'Restored {reverted_count}/{len(applied)} remediation snapshot(s).'
            if applied else 'No applied remediation snapshots to restore.'
        ),
        'reason': reason,
    }


# ---------------------------------------------------------------------------
#  Setting-specific revert dispatcher
# ---------------------------------------------------------------------------

def _revert_setting(conn, setting_id, pre_state, account_id, log):
    """Routes to the correct revert function based on settingId."""
    from common.aws_lib import assume_role, chained_assume_role

    mgmt_role_arn = conn.get('roleArn')
    mgmt_ext_id = conn.get('externalId')
    mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
    mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']

    # Get target session for the specific account
    if account_id in (mgmt_account_id, 'management', 'org-root'):
        target_session = mgmt_session
    else:
        member_role_arn = f"arn:aws:iam::{account_id}:role/FleetMarshal-SecurityRemediation"
        target_session = chained_assume_role(mgmt_session, member_role_arn,
                                              session_name="FleetMarshalRevert")

    if setting_id == 'storage-1':
        _revert_storage1(target_session, mgmt_session, pre_state, account_id, log)
    elif setting_id == 'storage-2':
        _revert_storage2(target_session, pre_state, log)
    elif setting_id == 'storage-3':
        _revert_storage3(target_session, pre_state, log)
    elif setting_id == 'iam-1':
        _revert_iam1(mgmt_session, pre_state, log)
    elif setting_id == 'iam-5':
        _revert_iam5(target_session, pre_state, log)
    elif setting_id == 'iam-6':
        _revert_iam6(target_session, pre_state, log)
    elif setting_id == 'compute-1':
        _revert_compute1(target_session, pre_state, log)
    elif setting_id == 'logging-1':
        _revert_logging1(target_session, pre_state, log)
    elif setting_id == 'logging-2':
        _revert_logging2(target_session, pre_state, log)
    elif setting_id == 'logging-3':
        _revert_logging3(target_session, pre_state, log)
    elif setting_id == 'db-1':
        _revert_db1(target_session, pre_state, log)
    elif setting_id == 'monitor-1':
        _revert_monitor1(target_session, pre_state, log)
    elif setting_id == 'monitor-2':
        _revert_monitor2(target_session, pre_state, log)
    elif setting_id == 'monitor-3':
        _revert_monitor3(target_session, pre_state, log)
    elif setting_id == 'logging-4':
        _revert_logging4(target_session, pre_state, log)
    elif setting_id == 'org-1':
        _revert_named_scp(mgmt_session, pre_state, 'FleetMarshal-Restrict-Regions', log)
    elif setting_id == 'org-2':
        _revert_named_scp(mgmt_session, pre_state, 'FleetMarshal-Protect-Security-Services', log)
    elif setting_id == 'monitor-4':
        _revert_monitor4(target_session, pre_state, log)
    elif setting_id == 'storage-4':
        _revert_storage4(target_session, pre_state, log)
    elif setting_id == 'compute-2':
        _revert_compute2(target_session, pre_state, log)
    elif setting_id == 'account-1':
        _revert_account1(target_session, pre_state, log)
    elif setting_id == 'org-3':
        _revert_org3(mgmt_session, pre_state, log)
    elif setting_id == 'org-4':
        _revert_named_scp(mgmt_session, pre_state, 'FleetMarshal-Deny-IAM-User-Credentials', log)
    elif setting_id == 'bedrock-4':
        _revert_bedrock4(mgmt_session, pre_state, log)
    else:
        raise ValueError(f"Unknown setting: {setting_id}")


# ---------------------------------------------------------------------------
#  Setting-specific revert implementations
# ---------------------------------------------------------------------------

def _revert_storage1(target_session, mgmt_session, pre_state, account_id, log):
    """Revert S3 Block Public Access to previous configuration."""
    # Restore account-level BPA
    prev_bpa = pre_state.get('accountBPA')
    if prev_bpa is None:
        # BPA was not set before — remove it
        try:
            s3control = target_session.client('s3control', region_name='us-east-1')
            s3control.delete_public_access_block(AccountId=account_id)
            log(f"  Removed account-level S3 BPA for {account_id}.", "INFO")
        except Exception as e:
            log(f"  Could not remove BPA: {e}", "WARNING")
    else:
        # Restore previous BPA settings
        s3control = target_session.client('s3control', region_name='us-east-1')
        s3control.put_public_access_block(
            AccountId=account_id,
            PublicAccessBlockConfiguration=prev_bpa
        )
        log(f"  Restored BPA settings for {account_id}.", "INFO")

    # Detach + delete FleetMarshal SCPs
    prev_scps = pre_state.get('scpIds', [])
    if mgmt_session:
        from common.aws_lib import detach_and_delete_scp
        try:
            orgs = mgmt_session.client('organizations')
            paginator = orgs.get_paginator('list_policies')
            for page in paginator.paginate(Filter='SERVICE_CONTROL_POLICY'):
                for policy in page['Policies']:
                    if 'FleetMarshal' in policy.get('Name', ''):
                        # Only delete if it wasn't in the pre-state
                        was_existing = any(s.get('id') == policy['Id'] for s in prev_scps)
                        if not was_existing:
                            detach_and_delete_scp(mgmt_session, policy['Id'])
                            log(f"  Removed FleetMarshal SCP: {policy['Name']}", "INFO")
        except Exception as e:
            log(f"  SCP cleanup warning: {e}", "WARNING")


def _revert_storage2(target_session, pre_state, log):
    """Remove encryption from buckets that didn't have it before."""
    s3 = target_session.client('s3')
    for bucket in pre_state.get('buckets', []):
        name = bucket.get('name')
        if bucket.get('encryption') is None:
            try:
                s3.delete_bucket_encryption(Bucket=name)
                log(f"  Removed encryption from bucket: {name}", "INFO")
            except Exception as e:
                log(f"  Could not remove encryption from {name}: {e}", "WARNING")


def _revert_storage3(target_session, pre_state, log):
    """Disable EBS encryption-by-default in regions where it was previously disabled."""
    from common.aws_lib import disable_ebs_encryption_in_region
    for region_info in pre_state.get('regions', []):
        region = region_info.get('region')
        was_enabled = region_info.get('enabled', False)
        if not was_enabled:
            try:
                disable_ebs_encryption_in_region(target_session, region)
                log(f"  Disabled EBS encryption in {region}.", "INFO")
            except Exception as e:
                log(f"  Could not disable EBS encryption in {region}: {e}", "WARNING")


def _revert_iam1(mgmt_session, pre_state, log):
    """Detach + delete FleetMarshal root-access SCPs."""
    from common.aws_lib import detach_and_delete_scp
    existing_scps = pre_state.get('existingScps', [])

    try:
        orgs = mgmt_session.client('organizations')
        paginator = orgs.get_paginator('list_policies')
        for page in paginator.paginate(Filter='SERVICE_CONTROL_POLICY'):
            for policy in page['Policies']:
                if policy.get('Name', '').startswith('FleetMarshal'):
                    was_preexisting = any(
                        s.get('id') == policy['Id'] and s.get('isFleetMarshal')
                        for s in existing_scps
                    )
                    if not was_preexisting:
                        detach_and_delete_scp(mgmt_session, policy['Id'])
                        log(f"  Removed SCP: {policy['Name']}", "INFO")
    except Exception as e:
        log(f"  SCP revert warning: {e}", "WARNING")


def _revert_iam5(target_session, pre_state, log):
    """Restore previous password policy."""
    iam = target_session.client('iam')
    prev_policy = pre_state.get('passwordPolicy')

    if prev_policy is None:
        # No policy existed before — delete the current one
        try:
            iam.delete_account_password_policy()
            log("  Deleted password policy (none existed before).", "INFO")
        except Exception as e:
            log(f"  Could not delete password policy: {e}", "WARNING")
    else:
        # Restore previous policy settings
        try:
            params = {
                'MinimumPasswordLength': int(prev_policy.get('MinimumPasswordLength', 8)),
                'RequireSymbols': bool(prev_policy.get('RequireSymbols', False)),
                'RequireNumbers': bool(prev_policy.get('RequireNumbers', False)),
                'RequireUppercaseCharacters': bool(prev_policy.get('RequireUppercaseCharacters', False)),
                'RequireLowercaseCharacters': bool(prev_policy.get('RequireLowercaseCharacters', False)),
                'AllowUsersToChangePassword': bool(prev_policy.get('AllowUsersToChangePassword', True)),
            }
            if prev_policy.get('MaxPasswordAge'):
                params['MaxPasswordAge'] = int(prev_policy['MaxPasswordAge'])
            if prev_policy.get('PasswordReusePrevention'):
                params['PasswordReusePrevention'] = int(prev_policy['PasswordReusePrevention'])

            iam.update_account_password_policy(**params)
            log("  Restored previous password policy.", "INFO")
        except Exception as e:
            log(f"  Could not restore password policy: {e}", "WARNING")




def _revert_iam6(target_session, pre_state, log):
    """Restore previous STS global endpoint token version."""
    iam = target_session.client('iam')
    prev = pre_state.get('globalEndpointTokenVersion')
    # AWS accepts v1Token / v2Token
    if prev in (1, '1', 'v1Token', 'V1Token', None, ''):
        version = 'v1Token'
    elif prev in (2, '2', 'v2Token', 'V2Token'):
        version = 'v2Token'
    else:
        version = 'v1Token'
    try:
        iam.set_security_token_service_preferences(GlobalEndpointTokenVersion=version)
        log(f"  Restored STS global endpoint token version to {version}.", "INFO")
    except Exception as e:
        log(f"  Could not restore STS token version: {e}", "WARNING")


def _revert_compute1(target_session, pre_state, log):
    """Restore IMDS account defaults and instance metadata options."""
    for entry in pre_state.get('regions', []):
        region = entry.get('region')
        if not region:
            continue
        ec2 = target_session.client('ec2', region_name=region)
        prev_default = entry.get('accountHttpTokens') or 'optional'
        try:
            ec2.modify_instance_metadata_defaults(HttpTokens=prev_default)
            log(f"  [{region}] Restored IMDS account default HttpTokens={prev_default}.", "INFO")
        except Exception as e:
            log(f"  [{region}] Could not restore IMDS defaults: {e}", "WARNING")
        for inst in entry.get('instances', []):
            tokens = inst.get('httpTokens') or 'optional'
            try:
                ec2.modify_instance_metadata_options(
                    InstanceId=inst['id'],
                    HttpTokens=tokens,
                    HttpEndpoint='enabled',
                )
                log(f"  [{region}] Restored {inst['id']} HttpTokens={tokens}.", "INFO")
            except Exception as e:
                log(f"  [{region}] Could not restore {inst.get('id')}: {e}", "WARNING")

def _revert_logging1(target_session, pre_state, log):
    """Restore CloudTrail trails to pre-remediation state."""
    ct = target_session.client('cloudtrail')
    prev_trails = pre_state.get('trails', [])

    for trail in prev_trails:
        arn = trail.get('arn')
        if not arn:
            continue

        try:
            # Restore multi-region setting
            if not trail.get('isMultiRegion', False):
                ct.update_trail(Name=arn, IsMultiRegionTrail=False)
                log(f"  Restored trail {trail.get('name')} to single-region.", "INFO")

            # Restore logging state
            if not trail.get('isLogging', False):
                ct.stop_logging(Name=arn)
                log(f"  Stopped logging on trail {trail.get('name')}.", "INFO")
        except Exception as e:
            log(f"  Could not revert trail {trail.get('name')}: {e}", "WARNING")


def _revert_logging2(target_session, pre_state, log):
    """Disable log file validation on trails that didn't have it."""
    ct = target_session.client('cloudtrail')
    for trail in pre_state.get('trails', []):
        arn = trail.get('arn')
        if not arn:
            continue
        if not trail.get('logFileValidation', False):
            try:
                ct.update_trail(Name=arn, EnableLogFileValidation=False)
                log(f"  Disabled log validation on {trail.get('name')}.", "INFO")
            except Exception as e:
                log(f"  Could not disable validation on {trail.get('name')}: {e}", "WARNING")


def _revert_logging3(target_session, pre_state, log):
    """Remove S3 access logging on buckets that didn't have it."""
    s3 = target_session.client('s3')
    for bucket in pre_state.get('buckets', []):
        name = bucket.get('name')
        if bucket.get('logging') is None:
            try:
                s3.put_bucket_logging(
                    Bucket=name,
                    BucketLoggingStatus={}  # Disables logging
                )
                log(f"  Disabled access logging on {name}.", "INFO")
            except Exception as e:
                log(f"  Could not disable logging on {name}: {e}", "WARNING")


def _revert_db1(target_session, pre_state, log):
    """Disable PITR on tables that didn't have it before."""
    ddb = target_session.client('dynamodb')
    for table in pre_state.get('tables', []):
        name = table.get('name')
        if not table.get('pitrEnabled', False):
            try:
                ddb.update_continuous_backups(
                    TableName=name,
                    PointInTimeRecoverySpecification={
                        'PointInTimeRecoveryEnabled': False
                    }
                )
                log(f"  Disabled PITR on table {name}.", "INFO")
            except Exception as e:
                log(f"  Could not disable PITR on {name}: {e}", "WARNING")


def _revert_monitor1(target_session, pre_state, log):
    """Delete FleetMarshal-created metric filters and alarms."""
    cw_logs = target_session.client('logs')
    cw = target_session.client('cloudwatch')

    # Delete alarms
    for alarm in pre_state.get('alarms', []):
        # These were NOT present before remediation, so they were created by FM
        pass  # The pre_state records what existed BEFORE, so we delete anything new

    # Delete FleetMarshal metric filters and alarms that were created
    try:
        resp = cw_logs.describe_metric_filters(
            logGroupName='aws-cloudtrail-logs',
            filterNamePrefix='FleetMarshal'
        )
        for f in resp.get('metricFilters', []):
            # Only delete if it wasn't in the pre-state
            was_existing = any(
                pf.get('name') == f['filterName']
                for pf in pre_state.get('filters', [])
            )
            if not was_existing:
                cw_logs.delete_metric_filter(
                    logGroupName='aws-cloudtrail-logs',
                    filterName=f['filterName']
                )
                log(f"  Deleted metric filter: {f['filterName']}", "INFO")
    except Exception as e:
        log(f"  Could not clean up metric filters: {e}", "WARNING")

    try:
        resp = cw.describe_alarms(AlarmNamePrefix='FleetMarshal')
        for alarm in resp.get('MetricAlarms', []):
            was_existing = any(
                pa.get('name') == alarm['AlarmName']
                for pa in pre_state.get('alarms', [])
            )
            if not was_existing:
                cw.delete_alarms(AlarmNames=[alarm['AlarmName']])
                log(f"  Deleted alarm: {alarm['AlarmName']}", "INFO")
    except Exception as e:
        log(f"  Could not clean up alarms: {e}", "WARNING")


def _revert_monitor2(target_session, pre_state, log):
    """Restore GuardDuty detectors to pre-remediation state."""
    for entry in pre_state.get('regions', []):
        region = entry.get('region')
        if not region:
            continue
        prev = {d['id']: d for d in entry.get('detectors', []) if d.get('id')}
        try:
            gd = target_session.client('guardduty', region_name=region)
            current_ids = gd.list_detectors().get('DetectorIds', [])
            for det_id in current_ids:
                if det_id not in prev:
                    try:
                        gd.delete_detector(DetectorId=det_id)
                        log(f"  [{region}] Deleted GuardDuty detector {det_id} (created by remediation).", "INFO")
                    except Exception as e:
                        log(f"  [{region}] Could not delete detector {det_id}: {e}", "WARNING")
                else:
                    prev_status = prev[det_id].get('status')
                    if prev_status and prev_status != 'ENABLED':
                        try:
                            gd.update_detector(DetectorId=det_id, Enable=False)
                            log(f"  [{region}] Disabled GuardDuty detector {det_id}.", "INFO")
                        except Exception as e:
                            log(f"  [{region}] Could not disable detector {det_id}: {e}", "WARNING")
        except Exception as e:
            log(f"  [{region}] GuardDuty revert warning: {e}", "WARNING")


def _revert_monitor3(target_session, pre_state, log):
    """Restore Security Hub / CIS standards to pre-remediation state."""
    for entry in pre_state.get('regions', []):
        region = entry.get('region')
        if not region:
            continue
        try:
            sh = target_session.client('securityhub', region_name=region)
            try:
                sh.describe_hub()
            except Exception:
                continue  # Hub was not and is not enabled

            prev_arns = {s.get('arn') for s in entry.get('standards', []) if s.get('arn')}
            current = sh.get_enabled_standards().get('StandardsSubscriptions', [])
            to_disable = []
            for sub in current:
                arn = sub.get('StandardsArn')
                if arn and arn not in prev_arns and 'cis-aws-foundations-benchmark' in arn.lower():
                    sub_arn = sub.get('StandardsSubscriptionArn')
                    if sub_arn:
                        to_disable.append(sub_arn)
            if to_disable:
                try:
                    sh.batch_disable_standards(StandardsSubscriptionArns=to_disable)
                    log(f"  [{region}] Disabled {len(to_disable)} CIS standard subscription(s).", "INFO")
                except Exception as e:
                    log(f"  [{region}] Could not disable standards: {e}", "WARNING")

            if not entry.get('hubEnabled'):
                try:
                    sh.disable_security_hub()
                    log(f"  [{region}] Disabled Security Hub (was not enabled before).", "INFO")
                except Exception as e:
                    log(f"  [{region}] Could not disable Security Hub: {e}", "WARNING")
        except Exception as e:
            log(f"  [{region}] Security Hub revert warning: {e}", "WARNING")


def _revert_logging4(target_session, pre_state, log):
    """Restore Config recorder state; remove FleetMarshal-created recorders/channels."""
    for entry in pre_state.get('regions', []):
        region = entry.get('region')
        if not region:
            continue
        prev_recorders = {r['name']: r for r in entry.get('recorders', []) if r.get('name')}
        prev_channels = {c['name']: c for c in entry.get('channels', []) if c.get('name')}
        try:
            cfg = target_session.client('config', region_name=region)
            for rec in cfg.describe_configuration_recorders().get('ConfigurationRecorders', []):
                name = rec.get('name')
                if name not in prev_recorders:
                    try:
                        cfg.stop_configuration_recorder(ConfigurationRecorderName=name)
                    except Exception:
                        pass
                    try:
                        cfg.delete_configuration_recorder(ConfigurationRecorderName=name)
                        log(f"  [{region}] Deleted Config recorder {name}.", "INFO")
                    except Exception as e:
                        log(f"  [{region}] Could not delete recorder {name}: {e}", "WARNING")
                elif not prev_recorders[name].get('recording'):
                    try:
                        cfg.stop_configuration_recorder(ConfigurationRecorderName=name)
                        log(f"  [{region}] Stopped Config recorder {name}.", "INFO")
                    except Exception as e:
                        log(f"  [{region}] Could not stop recorder {name}: {e}", "WARNING")

            for ch in cfg.describe_delivery_channels().get('DeliveryChannels', []):
                name = ch.get('name')
                if name and name not in prev_channels:
                    try:
                        cfg.delete_delivery_channel(DeliveryChannelName=name)
                        log(f"  [{region}] Deleted Config delivery channel {name}.", "INFO")
                    except Exception as e:
                        log(f"  [{region}] Could not delete delivery channel {name}: {e}", "WARNING")
        except Exception as e:
            log(f"  [{region}] Config revert warning: {e}", "WARNING")


def _revert_monitor4(target_session, pre_state, log):
    """Delete Access Analyzers that were created by remediation."""
    for entry in pre_state.get('regions', []):
        region = entry.get('region')
        if not region:
            continue
        prev_names = {a.get('name') for a in entry.get('analyzers', []) if a.get('name')}
        try:
            aa = target_session.client('accessanalyzer', region_name=region)
            for a in aa.list_analyzers().get('analyzers', []):
                name = a.get('name')
                if name and name not in prev_names and name == 'FleetMarshalAccountAnalyzer':
                    try:
                        aa.delete_analyzer(analyzerName=name)
                        log(f"  [{region}] Deleted Access Analyzer {name}.", "INFO")
                    except Exception as e:
                        log(f"  [{region}] Could not delete analyzer {name}: {e}", "WARNING")
        except Exception as e:
            log(f"  [{region}] Access Analyzer revert warning: {e}", "WARNING")


def _revert_storage4(target_session, pre_state, log):
    """Restore AMI/snapshot block-public-access to prior state."""
    for entry in pre_state.get('regions', []):
        region = entry.get('region')
        if not region:
            continue
        try:
            ec2 = target_session.client('ec2', region_name=region)
            prev_img = (entry.get('imageBlockState') or '').lower()
            if prev_img not in ('block-new-sharing', 'block-all-sharing'):
                try:
                    ec2.disable_image_block_public_access()
                    log(f"  [{region}] Disabled AMI block public access.", "INFO")
                except Exception as e:
                    log(f"  [{region}] Could not disable AMI block: {e}", "WARNING")
            prev_snap = (entry.get('snapshotBlockState') or '').lower()
            if prev_snap not in ('block-all-sharing', 'block-new-sharing'):
                try:
                    ec2.disable_snapshot_block_public_access()
                    log(f"  [{region}] Disabled snapshot block public access.", "INFO")
                except Exception as e:
                    log(f"  [{region}] Could not disable snapshot block: {e}", "WARNING")
        except Exception as e:
            log(f"  [{region}] Storage-4 revert warning: {e}", "WARNING")


def _revert_compute2(target_session, pre_state, log):
    """Restore IMDS hop limits to prior values."""
    for entry in pre_state.get('regions', []):
        region = entry.get('region')
        if not region:
            continue
        ec2 = target_session.client('ec2', region_name=region)
        prev_default = entry.get('accountHopLimit')
        if prev_default is not None:
            try:
                ec2.modify_instance_metadata_defaults(HttpPutResponseHopLimit=int(prev_default))
                log(f"  [{region}] Restored account IMDS hop limit to {prev_default}.", "INFO")
            except Exception as e:
                log(f"  [{region}] Could not restore account hop limit: {e}", "WARNING")
        prev_hops = {i['id']: i.get('hopLimit') for i in entry.get('instances', []) if i.get('id')}
        for inst_id, hop in prev_hops.items():
            if hop is None:
                continue
            try:
                ec2.modify_instance_metadata_options(
                    InstanceId=inst_id,
                    HttpPutResponseHopLimit=int(hop),
                )
                log(f"  [{region}] Restored {inst_id} hop limit to {hop}.", "INFO")
            except Exception as e:
                log(f"  [{region}] Could not restore hop on {inst_id}: {e}", "WARNING")


def _revert_account1(target_session, pre_state, log):
    """Restore or delete SECURITY alternate contact."""
    acct = target_session.client('account')
    if not pre_state.get('existed'):
        try:
            acct.delete_alternate_contact(AlternateContactType='SECURITY')
            log("  Removed SECURITY alternate contact (was not set before).", "INFO")
        except Exception as e:
            log(f"  Could not delete SECURITY contact: {e}", "WARNING")
        return
    contact = pre_state.get('contact') or {}
    try:
        acct.put_alternate_contact(
            AlternateContactType='SECURITY',
            EmailAddress=contact.get('email') or 'security@example.com',
            Name=contact.get('name') or 'Security',
            PhoneNumber=contact.get('phone') or '+10000000000',
            Title=contact.get('title') or 'Security',
        )
        log("  Restored SECURITY alternate contact.", "INFO")
    except Exception as e:
        log(f"  Could not restore SECURITY contact: {e}", "WARNING")


def _revert_org3(mgmt_session, pre_state, log):
    """Detach/delete FleetMarshal mandatory tag policy if it was not attached before."""
    policy_name = pre_state.get('policyName') or 'FleetMarshal-Mandatory-Cost-Tags'
    try:
        org = mgmt_session.client('organizations')
        roots = org.list_roots().get('Roots', [])
        if not roots:
            return
        root_id = roots[0]['Id']
        if not pre_state.get('wasAttached'):
            # Find and detach/delete our policy
            policies = org.list_policies(Filter='TAG_POLICY').get('Policies', [])
            target = next((p for p in policies if p.get('Name') == policy_name), None)
            if target:
                try:
                    org.detach_policy(PolicyId=target['Id'], TargetId=root_id)
                except Exception as e:
                    log(f"  Tag policy detach note: {e}", "WARNING")
                try:
                    org.delete_policy(PolicyId=target['Id'])
                    log(f"  Deleted tag policy {policy_name}.", "INFO")
                except Exception as e:
                    log(f"  Could not delete tag policy: {e}", "WARNING")
        if not pre_state.get('typeEnabled'):
            try:
                org.disable_policy_type(RootId=root_id, PolicyType='TAG_POLICY')
                log("  Disabled TAG_POLICY type (was not enabled before).", "INFO")
            except Exception as e:
                log(f"  Could not disable TAG_POLICY type: {e}", "WARNING")
    except Exception as e:
        log(f"  Org-3 revert warning: {e}", "WARNING")


def _revert_named_scp(mgmt_session, pre_state, scp_name, log):
    """Detach and delete a named FleetMarshal SCP if it was not attached before."""
    if pre_state.get('wasAttached'):
        log(f"  SCP {scp_name} was already attached; leaving in place.", "INFO")
        return
    from common.aws_lib import detach_and_delete_scp
    try:
        orgs = mgmt_session.client('organizations')
        paginator = orgs.get_paginator('list_policies')
        for page in paginator.paginate(Filter='SERVICE_CONTROL_POLICY'):
            for policy in page['Policies']:
                if policy.get('Name') == scp_name:
                    detach_and_delete_scp(mgmt_session, policy['Id'])
                    log(f"  Removed SCP: {scp_name}", "INFO")
                    return
        log(f"  SCP {scp_name} not found (already removed).", "INFO")
    except Exception as e:
        log(f"  SCP revert warning for {scp_name}: {e}", "WARNING")


def _revert_bedrock4(mgmt_session, pre_state, log):
    """Revert AI Services Opt-out Policy to previous configuration."""
    org = mgmt_session.client('organizations')
    try:
        roots = org.list_roots().get('Roots', [])
        if not roots:
            return
        root_id = roots[0]['Id']
        
        policy_name = "FleetMarshal-AI-Opt-Out"
        
        # 1. Detach and delete our policy if it wasn't attached before
        policies = org.list_policies(Filter='AISERVICES_OPT_OUT_POLICY').get('Policies', [])
        target_policy = next((p for p in policies if p['Name'] == policy_name), None)
        
        was_attached = False
        for p in pre_state.get('attachedPolicies', []):
            if p.get('name') == policy_name:
                was_attached = True
                break
        
        if target_policy and not was_attached:
            log(f"Detaching revert target policy {policy_name} ({target_policy['Id']}) from root...", "INFO")
            try:
                org.detach_policy(PolicyId=target_policy['Id'], TargetId=root_id)
            except Exception as e:
                log(f"Error detaching policy during revert: {e}", "WARNING")
            
            log(f"Deleting revert target policy {policy_name}...", "INFO")
            try:
                org.delete_policy(PolicyId=target_policy['Id'])
            except Exception as e:
                log(f"Error deleting policy during revert: {e}", "WARNING")
        
        # 2. Restore policy type if it was originally disabled
        was_type_enabled = pre_state.get('typeEnabled', False)
        if not was_type_enabled:
            log("Disabling AISERVICES_OPT_OUT_POLICY type...", "INFO")
            try:
                org.disable_policy_type(RootId=root_id, PolicyType='AISERVICES_OPT_OUT_POLICY')
            except Exception as e:
                log(f"Error disabling policy type: {e}", "WARNING")
                
    except Exception as e:
        log(f"Error during revert of bedrock-4: {e}", "ERROR")
        raise


def revert_worker(event, context):
    """Async worker invoked by revert_handler(). Not attached to API Gateway."""
    from jobs import finish_from_http_result, fail_job

    job_id = event['jobId']
    fake_event = {
        'body': json.dumps({
            'connectionId': event['connectionId'],
            'settingId': event['settingId'],
        }),
        'requestContext': {
            'authorizer': {'claims': {'email': event['userEmail']}}
        },
        '_sync': True,
    }
    try:
        result = revert_handler(fake_event, context)
        finish_from_http_result(job_id, result)
        maybe_invalidate_after_http(result, event.get('connectionId'))
        return result
    except Exception as e:
        print(f"revert_worker error: {e}")
        fail_job(job_id, str(e))
        raise


def revert_all_worker(event, context):
    """Async worker invoked by revert_all_handler(). Not attached to API Gateway."""
    from jobs import finish_from_http_result, fail_job

    job_id = event['jobId']
    fake_event = {
        'body': json.dumps({'connectionId': event['connectionId']}),
        'requestContext': {
            'authorizer': {'claims': {'email': event['userEmail']}}
        },
        '_sync': True,
    }
    try:
        result = revert_all_handler(fake_event, context)
        finish_from_http_result(job_id, result)
        maybe_invalidate_after_http(result, event.get('connectionId'))
        return result
    except Exception as e:
        print(f"revert_all_worker error: {e}")
        fail_job(job_id, str(e))
        raise

