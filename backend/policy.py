"""
Policy Handler — API endpoints for the GitOps remediation pipeline.

Endpoints:
  POST /policy/apply         — Accept cart settings, generate tfvars, commit to repo
  GET  /policy/status/{orgId} — Return pipeline status for an org
  POST /policy/callback      — Webhook receiver from GitHub Actions
  GET  /policy/history/{orgId} — Return Git commit history for an org's config
  POST /policy/rollback      — Create a revert commit for the last change
"""

import hmac
import json
import os
import traceback
import boto3
from boto3.dynamodb.conditions import Key
from common.access_mode import read_only_denial
from common.utils import TenantDisabledException, get_user_tenant
from common.audit import log_action
from common.encoders import decimal_default
from policy_generator import (
    ORG_ID_RE,
    PER_ACCOUNT_PIPELINE_SETTINGS,
    SETTING_TO_TFVAR,
    coerce_setting_value,
    coerce_settings,
    generate_tfvars,
    get_settings_diff,
)
import git_client

# Expected callback token (stored in env, set from SSM at deploy time)
CALLBACK_TOKEN = os.environ.get('POLICY_CALLBACK_TOKEN', '')

# DynamoDB tables
dynamodb = boto3.resource('dynamodb')
connections_table = dynamodb.Table(os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections'))


def _response(status_code, body):
    """Standard JSON response."""
    return {
        'statusCode': status_code,
        'headers': {
            'Access-Control-Allow-Origin': '*',
            'Access-Control-Allow-Credentials': True,
            'Content-Type': 'application/json',
        },
        'body': json.dumps(body, default=decimal_default),
    }


PER_ACCOUNT_SETTINGS = PER_ACCOUNT_PIPELINE_SETTINGS


def _authorization_header(event):
    headers = event.get('headers') or {}
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == 'authorization' and isinstance(value, str):
            return value
    return ''


def _callback_authorized(event):
    """Fail closed. Missing, empty, and wrong tokens all return False."""
    expected = CALLBACK_TOKEN if isinstance(CALLBACK_TOKEN, str) else ''
    if not expected:
        return False
    header = _authorization_header(event)
    token = header[7:] if header.lower().startswith('bearer ') else header
    if not isinstance(token, str):
        return False
    return hmac.compare_digest(token, expected)


def _single_line(value):
    return str(value or '').replace('\r', ' ').replace('\n', ' ')


def _connections_for_tenant(tenant_id):
    items = []
    kwargs = {
        'IndexName': 'TenantIndex',
        'KeyConditionExpression': Key('tenantId').eq(tenant_id),
    }
    while True:
        resp = connections_table.query(**kwargs)
        items.extend(resp.get('Items', []))
        last = resp.get('LastEvaluatedKey')
        if not last:
            return items
        kwargs['ExclusiveStartKey'] = last


def _load_authorized_connection(event, org_id, connection_id=None):
    """Admin role plus tenant binding. Returns (user, connection, error_response)."""
    try:
        user = get_user_tenant(event)
    except TenantDisabledException:
        return None, None, _response(403, {'error': 'Tenant is disabled'})
    except Exception as exc:
        message = str(exc)
        if 'Unauthorized' in message or 'not found' in message.lower():
            return None, None, _response(401, {'error': 'Unauthorized'})
        raise

    if user.get('role') != 'Admin':
        return None, None, _response(403, {'error': 'Admin role required'})

    if not isinstance(org_id, str) or ORG_ID_RE.fullmatch(org_id) is None:
        return None, None, _response(400, {
            'error': 'orgId must be an AWS Organization ID (o- followed by 10-32 lowercase letters or digits)',
        })

    if connection_id:
        try:
            conn = connections_table.get_item(Key={'id': connection_id}).get('Item')
        except Exception:
            conn = None
        if not conn or conn.get('tenantId') != user.get('tenantId') or conn.get('orgId') != org_id:
            return None, None, _response(404, {'error': 'Connection not found'})
        return user, conn, None

    matches = [item for item in _connections_for_tenant(user['tenantId']) if item.get('orgId') == org_id]
    if not matches:
        return None, None, _response(404, {'error': 'Connection not found'})
    return user, matches[0], None


def _run_direct_remediations(connection_id, role_arn, settings):
    """Cross-account remediations that Terraform only applies to the management account."""
    enabled_per_account = [sid for sid in PER_ACCOUNT_SETTINGS if settings.get(sid)]
    if not enabled_per_account:
        return {}

    from common.aws_lib import (
        assume_role, chained_assume_role, get_all_accounts,
        enforce_password_policy, enable_ebs_encryption_in_region,
        enable_dynamodb_pitr, create_unauthorized_api_alarm,
        get_all_regions,
        enforce_sts_token_v2, enforce_imdsv2, enforce_imds_hop_limit,
        enforce_guardduty, enforce_security_hub, enforce_access_analyzer,
        enforce_config_recorder, enforce_ami_snapshot_public_block,
        enforce_security_contact,
        block_account_public_access, block_s3_public_access,
        enable_cloudtrail_bucket_logging,
    )
    ext_id = None
    try:
        conn_resp = connections_table.get_item(Key={'id': connection_id})
        ext_id = conn_resp.get('Item', {}).get('externalId')
    except Exception:
        pass

    mgmt_session = assume_role(role_arn, ext_id)
    mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
    accounts = get_all_accounts(mgmt_session)
    direct_results = {}

    for sid in enabled_per_account:
        fixed = 0
        for acc in accounts:
            acc_id = acc['Id']
            try:
                if acc_id == mgmt_account_id:
                    target = mgmt_session
                else:
                    member_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
                    target = chained_assume_role(mgmt_session, member_arn)

                if sid == 'iam-5':
                    fixed += enforce_password_policy(target)
                elif sid == 'iam-6':
                    fixed += enforce_sts_token_v2(target)
                elif sid == 'storage-1':
                    if block_account_public_access(target, acc_id):
                        fixed += 1
                    fixed += block_s3_public_access(target)
                elif sid == 'storage-3':
                    for region in get_all_regions(target):
                        try:
                            status = enable_ebs_encryption_in_region(target, region)
                            if status == 'Enabled':
                                fixed += 1
                        except Exception:
                            pass
                elif sid == 'storage-4':
                    r = enforce_ami_snapshot_public_block(target)
                    fixed += r.get('imagesBlocked', 0) + r.get('snapshotsBlocked', 0)
                elif sid == 'compute-1':
                    r = enforce_imdsv2(target)
                    fixed += r.get('regionsUpdated', 0) + r.get('instancesUpdated', 0)
                elif sid == 'compute-2':
                    r = enforce_imds_hop_limit(target)
                    fixed += r.get('regionsUpdated', 0) + r.get('instancesUpdated', 0)
                elif sid == 'db-1':
                    fixed += enable_dynamodb_pitr(target)
                elif sid == 'logging-3':
                    fixed += enable_cloudtrail_bucket_logging(target, acc_id)
                elif sid == 'logging-4':
                    r = enforce_config_recorder(target)
                    fixed += r.get('regionsRecording', 0)
                elif sid == 'monitor-1':
                    r = create_unauthorized_api_alarm(target)
                    if r == 'created':
                        fixed += 1
                elif sid == 'monitor-2':
                    r = enforce_guardduty(target)
                    fixed += r.get('regionsEnabled', 0)
                elif sid == 'monitor-3':
                    r = enforce_security_hub(target)
                    fixed += r.get('regionsEnabled', 0)
                elif sid == 'monitor-4':
                    r = enforce_access_analyzer(target)
                    fixed += r.get('regionsActive', 0)
                elif sid == 'account-1':
                    try:
                        enforce_security_contact(target)
                        fixed += 1
                    except ValueError as e:
                        print(f"[DIRECT] account-1 skipped for {acc_id}: {e}")
            except Exception as e:
                print(f"[DIRECT] {sid} failed for {acc_id}: {e}")
        direct_results[sid] = fixed
        print(f"[DIRECT] {sid}: fixed {fixed} across {len(accounts)} accounts")
    return direct_results


def apply_policy_worker(event, context):
    """Async worker for per-account remediations after a policy git commit. No HTTP event."""
    try:
        results = _run_direct_remediations(
            event.get('connectionId'),
            event.get('roleArn'),
            event.get('settings') or {},
        )
        print(f"[DIRECT] worker complete: {results}")
        return {'statusCode': 200, 'body': json.dumps({'directRemediation': results})}
    except Exception as e:
        print(f"[DIRECT] worker error: {e}")
        traceback.print_exc()
        raise



def apply_policy(event, context):
    """
    POST /policy/apply
    Accepts a cart of settings, generates tfvars, and commits to the policies repo.

    Body: {
        "connectionId": "abc123",
        "orgId": "o-abc123def4",
        "settings": {"storage-1": true, "iam-1": false, ...},
        "mode": "auto" | "approval",
        "orgName": "Demo Org"
    }
    """
    try:
        body = json.loads(event.get('body', '{}') or '{}')

        connection_id = body.get('connectionId')
        org_id = body.get('orgId')
        settings = body.get('settings', {})
        mode = body.get('mode', 'auto')
        org_name = _single_line(body.get('orgName', ''))
        is_ct = body.get('isControlTower', False)

        if not connection_id or not org_id or not settings:
            return _response(400, {'error': 'connectionId, orgId, and settings are required'})

        user, conn, err = _load_authorized_connection(event, org_id, connection_id)
        if err:
            return err
        denial = read_only_denial(conn)
        if denial:
            return _response(403, denial)

        try:
            settings = coerce_settings(settings)
            is_ct = coerce_setting_value(is_ct)
        except ValueError as exc:
            return _response(400, {'error': str(exc)})

        role_arn = conn.get('roleArn')
        external_id = conn.get('externalId')

        # Generate the new tfvars content
        tfvars = generate_tfvars(org_id, settings, org_name, is_ct)

        # Diff against the live tfvars so the commit message (and pipeline
        # history) lists only this apply's changes — not every already-on control.
        try:
            current_settings = git_client.get_current_tfvars(org_id)
        except Exception:
            current_settings = {}
        changes = get_settings_diff(current_settings, settings)
        if changes:
            change_summary = '; '.join(changes[:5])
            if len(changes) > 5:
                change_summary += f' (+{len(changes) - 5} more)'
        else:
            change_summary = 'refresh configuration'
        # Include org_id so get_pipeline_status can match GitHub Actions runs.
        commit_message = f"Update policies for {org_name or org_id} ({org_id}): {_single_line(change_summary)}"

        if mode == 'approval':
            # Create a branch and PR for approval
            branch_name = f"policy/{org_id}/{int(__import__('time').time())}"
            git_client.create_branch(branch_name)
            result = git_client.commit_policy_update(
                org_id, tfvars, commit_message, branch=branch_name,
                role_arn=role_arn, external_id=external_id
            )
            pr = git_client.create_pr(
                org_id, branch_name,
                f"Policy update: {org_name or org_id}",
                f"## Changes\n\n{chr(10).join('- ' + c for c in changes)}\n\n"
                f"Auto-generated by FleetMarshal."
            )
            result['pr_url'] = pr['pr_url']
            result['pr_number'] = pr['pr_number']
        else:
            # Auto-apply: commit directly to main
            result = git_client.commit_policy_update(
                org_id, tfvars, commit_message, role_arn=role_arn,
                external_id=external_id
            )

        # --- Direct remediation for per-account settings ---
        # Terraform modules for these settings only apply to the management account.
        # Queue that work on a worker so this HTTP call stays under API Gateway's 29s.
        direct_results = {}
        if mode == 'auto' and role_arn and connection_id:
            enabled_per_account = [sid for sid in PER_ACCOUNT_SETTINGS if settings.get(sid)]
            if enabled_per_account:
                if os.environ.get('IS_OFFLINE'):
                    try:
                        direct_results = _run_direct_remediations(connection_id, role_arn, settings)
                    except Exception as e:
                        print(f"[DIRECT] Multi-account remediation error: {e}")
                else:
                    from jobs import launch_async
                    launch_async(
                        os.environ.get('POLICY_WORKER_FUNCTION', 'fleetmarshal-dev-applyPolicyWorker'),
                        {
                            'connectionId': connection_id,
                            'roleArn': role_arn,
                            'settings': settings,
                        },
                    )
                    direct_results = {'queued': True}

        # Store initial pipeline status on the connection record
        try:
            connections_table.update_item(
                Key={'id': connection_id},
                UpdateExpression='SET pipelineStatus = :ps',
                ExpressionAttributeValues={
                    ':ps': {
                        'status': 'submitted',
                        'commitSha': result.get('commit_sha', '')[:7],
                        'updatedAt': int(__import__('time').time()),
                        'mode': mode,
                    }
                },
            )
        except Exception:
            pass  # Non-critical — widget just won't update immediately

        # Log to audit trail
        log_action(
            tenant_id=user.get('tenantId', 'system'),
            connection_id=connection_id,
            action='policy_commit',
            details={
                'orgId': org_id,
                'settings': settings,
                'mode': mode,
                'commitSha': result.get('commit_sha'),
                'directRemediation': direct_results,
            },
            user_email=user.get('email', 'system'),
            result='success',
            category='remediation',
        )

        return _response(202, {
            'message': 'Policy update committed',
            'commitSha': result.get('commit_sha'),
            'commitUrl': result.get('commit_url'),
            'prUrl': result.get('pr_url'),
            'prNumber': result.get('pr_number'),
            'mode': mode,
            'directRemediation': direct_results,
        })

    except Exception as e:
        traceback.print_exc()
        return _response(500, {'error': str(e)})


def get_policy_settings(event, context):
    """
    GET /policy/settings/{orgId}
    Returns the current Terraform-managed settings for an org by reading
    the terraform.tfvars file from the policies repo.

    Response: {"settings": {"iam-5": true, "storage-1": false, ...}}
    """
    try:
        org_id = (event.get('pathParameters') or {}).get('orgId')
        if not org_id:
            return _response(400, {'error': 'orgId is required'})

        _user, _conn, err = _load_authorized_connection(event, org_id)
        if err:
            return err

        settings = git_client.get_current_tfvars(org_id)
        return _response(200, {'settings': settings})

    except Exception as e:
        traceback.print_exc()
        return _response(500, {'error': str(e)})


def get_status(event, context):
    """
    GET /policy/status/{orgId}
    Returns the latest pipeline run status for an org.
    First checks DynamoDB for callback-reported status, falls back to GitHub API.
    """
    try:
        org_id = (event.get('pathParameters') or {}).get('orgId')
        if not org_id:
            return _response(400, {'error': 'orgId is required'})

        _user, conn, err = _load_authorized_connection(event, org_id)
        if err:
            return err

        if conn.get('pipelineStatus'):
            ps = conn['pipelineStatus']
            updated = ps.get('updatedAt')
            try:
                updated_at = int(updated) if updated is not None else None
            except (TypeError, ValueError):
                updated_at = updated
            return _response(200, {
                'status': ps.get('status', 'unknown'),
                'conclusion': ps.get('conclusion'),
                'updated_at': updated_at,
                'commit_sha': ps.get('commitSha') or '',
                'mode': ps.get('mode'),
            })

        # Fallback to GitHub API
        status = git_client.get_pipeline_status(org_id)
        return _response(200, status)

    except Exception as e:
        traceback.print_exc()
        return _response(500, {'error': str(e)})


def callback(event, context):
    """
    POST /policy/callback
    Webhook receiver from GitHub Actions pipeline.
    No Cognito auth — uses a shared secret token instead.

    Body: {
        "orgId": "o-abc123def4",
        "status": "applied" | "failed" | "drift_detected" | "initialized" | "destroyed",
        "runId": "12345",
        "runUrl": "https://github.com/...",
        "actor": "github-actions[bot]",
        "commitSha": "abc123",
        "driftSummary": "2 resources drifted"
    }
    """
    try:
        if not _callback_authorized(event):
            return _response(403, {'error': 'Invalid callback token'})

        body = json.loads(event.get('body', '{}') or '{}')
        org_id = body.get('orgId')
        status = body.get('status')

        if not org_id or not status:
            return _response(400, {'error': 'orgId and status are required'})
        if not isinstance(org_id, str) or ORG_ID_RE.fullmatch(org_id) is None:
            return _response(400, {
                'error': 'orgId must be an AWS Organization ID (o- followed by 10-32 lowercase letters or digits)',
            })

        # Map status to audit action
        action_map = {
            'applied': 'policy_applied',
            'failed': 'policy_apply_failed',
            'drift_detected': 'policy_drift_detected',
            'initialized': 'policy_initialized',
            'destroyed': 'policy_destroyed',
        }
        audit_action = action_map.get(status, f'policy_{status}')

        # Update the pipeline status on the connection record
        import time as _time
        try:
            # Find the connection by orgId
            scan_resp = connections_table.scan(
                FilterExpression='orgId = :oid',
                ExpressionAttributeValues={':oid': org_id},
                ProjectionExpression='id',
            )
            conn_items = scan_resp.get('Items', [])
            if conn_items:
                connections_table.update_item(
                    Key={'id': conn_items[0]['id']},
                    UpdateExpression='SET pipelineStatus = :ps',
                    ExpressionAttributeValues={
                        ':ps': {
                            'status': status,
                            'conclusion': status,
                            'commitSha': body.get('commitSha', ''),
                            'updatedAt': int(_time.time()),
                            'runId': body.get('runId'),
                        }
                    },
                )
        except Exception:
            traceback.print_exc()  # Log but don't fail the callback

        # Log to audit trail
        log_action(
            tenant_id='system',  # Pipeline callbacks are system-level
            connection_id=None,
            action=audit_action,
            details={
                'orgId': org_id,
                'status': status,
                'runId': body.get('runId'),
                'commitSha': body.get('commitSha'),
                'driftSummary': body.get('driftSummary'),
            },
            user_email=body.get('actor', 'github-actions'),
            result='success' if status in ('applied', 'initialized') else status,
            category='remediation',
        )

        return _response(200, {'message': f'Callback received: {status}'})

    except Exception as e:
        traceback.print_exc()
        return _response(500, {'error': str(e)})


def get_history(event, context):
    """
    GET /policy/history/{orgId}
    Returns the Git commit history for an org's configuration.
    """
    try:
        org_id = (event.get('pathParameters') or {}).get('orgId')
        if not org_id:
            return _response(400, {'error': 'orgId is required'})

        _user, _conn, err = _load_authorized_connection(event, org_id)
        if err:
            return err

        history = git_client.get_commit_history(org_id)
        return _response(200, {'commits': history})

    except Exception as e:
        traceback.print_exc()
        return _response(500, {'error': str(e)})


def rollback(event, context):
    """
    POST /policy/rollback
    Sets all controls to false for an org (effectively a rollback/decommission).

    Body: {
        "connectionId": "abc123",
        "orgId": "o-abc123def4",
        "orgName": "Demo Org"
    }
    """
    try:
        body = json.loads(event.get('body', '{}') or '{}')

        connection_id = body.get('connectionId')
        org_id = body.get('orgId')
        org_name = _single_line(body.get('orgName', org_id))

        if not connection_id or not org_id:
            return _response(400, {'error': 'connectionId and orgId are required'})

        user, conn, err = _load_authorized_connection(event, org_id, connection_id)
        if err:
            return err

        # Generate tfvars with all controls disabled
        all_disabled = {sid: False for sid in SETTING_TO_TFVAR}
        tfvars = generate_tfvars(org_id, all_disabled, org_name)

        result = git_client.commit_policy_update(
            org_id, tfvars,
            f"Rollback {org_name or org_id} — disable all controls",
            role_arn=conn.get('roleArn'),
            external_id=conn.get('externalId'),
        )

        log_action(
            tenant_id=user.get('tenantId', 'system'),
            connection_id=connection_id,
            action='policy_rollback',
            details={
                'orgId': org_id,
                'commitSha': result.get('commit_sha'),
            },
            user_email=user.get('email', 'system'),
            result='success',
            category='remediation',
        )

        return _response(200, {
            'message': 'Rollback committed — all controls set to disabled',
            'commitSha': result.get('commit_sha'),
            'commitUrl': result.get('commit_url'),
        })

    except Exception as e:
        traceback.print_exc()
        return _response(500, {'error': str(e)})
