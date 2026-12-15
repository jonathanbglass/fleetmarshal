"""
Master-organization adoption API.

Plans, policy discovery, disruption findings, landing-OU prepare,
wave execute, OU edits, and IaC export/import.
"""
import json
import os
import time
import uuid
import boto3
from botocore.exceptions import ClientError
from boto3.dynamodb.conditions import Key

from common.access_mode import read_only_denial
from common.utils import get_user_tenant
from common.aws_lib import assume_role
from common.encoders import decimal_default
from common.audit import log_action as _log_audit
import adoption_analysis as analysis
from adoption_lib import awsops

dynamodb = boto3.resource('dynamodb')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
ADOPTION_PLANS_TABLE = os.environ.get('ADOPTION_PLANS_TABLE', 'fleetmarshal-adoption-plans-dev')
IS_OFFLINE = os.environ.get('IS_OFFLINE')
MOCK_FILE = os.path.join(os.path.dirname(__file__), 'adoption_plans.json')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}

VALID_ORG_ROLES = ('standalone', 'master', 'source')
VALID_MODES = ('quarantine', 'mirror-source', 'inherit-master')
VALID_SCOPES = ('org', 'accounts')

ADOPTION_IAM_ERROR = (
    "The FleetMarshalRole in this management account is missing adoption IAM "
    "(organizations:CreateOrganizationalUnit, InviteAccountToOrganization, "
    "MoveAccount, RemoveAccountFromOrganization). Discover and scans only need "
    "read APIs, so they succeed; creating a landing OU does not. "
    "In the Master (and Source) management account: CloudFormation → stack "
    "FleetMarshal-MgmtRole → Update → use the latest template → set "
    "EnableAdoption=true → acknowledge IAM capabilities. Then retry this step."
)


def _is_access_denied(error):
    code = (error.response.get('Error') or {}).get('Code', '')
    return code in ('AccessDeniedException', 'AccessDenied', 'UnauthorizedOperation')


def _client_error_body(error):
    err = error.response.get('Error') or {}
    if _is_access_denied(error):
        return {
            'error': ADOPTION_IAM_ERROR,
            'code': err.get('Code'),
            'awsMessage': err.get('Message'),
        }
    return {
        'error': err.get('Message', str(error)),
        'code': err.get('Code'),
    }


def _resp(status, body):
    return {
        "statusCode": status,
        "headers": CORS_HEADERS,
        "body": json.dumps(body, default=decimal_default) if body is not None else "",
    }


def _body(event):
    raw = event.get('body') or '{}'
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {}


def _require_admin(event):
    user = get_user_tenant(event)
    if user.get('role') != 'Admin':
        raise PermissionError('Admin role required')
    return user


def _query_refresh(event):
    qs = event.get('queryStringParameters') or {}
    return str(qs.get('refresh', '')).lower() in ('1', 'true', 'yes')


def _load_plans():
    if not os.path.exists(MOCK_FILE):
        return []
    try:
        with open(MOCK_FILE, 'r') as f:
            return json.load(f)
    except Exception:
        return []


def _save_plans(plans):
    with open(MOCK_FILE, 'w') as f:
        json.dump(plans, f, indent=2, default=decimal_default)


def _put_plan(plan):
    if IS_OFFLINE:
        plans = [p for p in _load_plans() if p.get('planId') != plan['planId']]
        plans.append(plan)
        _save_plans(plans)
        return plan
    dynamodb.Table(ADOPTION_PLANS_TABLE).put_item(Item=json.loads(json.dumps(plan, default=decimal_default)))
    return plan


def _get_plan(plan_id, tenant_id):
    if IS_OFFLINE:
        plan = next((p for p in _load_plans() if p.get('planId') == plan_id), None)
    else:
        plan = dynamodb.Table(ADOPTION_PLANS_TABLE).get_item(Key={'planId': plan_id}).get('Item')
    if not plan:
        return None
    if plan.get('tenantId') != tenant_id:
        raise PermissionError('Unauthorized')
    return plan


def _list_plans(tenant_id):
    if IS_OFFLINE:
        return [p for p in _load_plans() if p.get('tenantId') == tenant_id]
    table = dynamodb.Table(ADOPTION_PLANS_TABLE)
    resp = table.query(
        IndexName='TenantIndex',
        KeyConditionExpression=Key('tenantId').eq(tenant_id),
    )
    return resp.get('Items', [])


def _get_connection(connection_id, tenant_id):
    if IS_OFFLINE:
        from connections import load_mock_data
        conn = next((c for c in load_mock_data() if c.get('id') == connection_id), None)
    else:
        conn = dynamodb.Table(CONNECTIONS_TABLE).get_item(Key={'id': connection_id}).get('Item')
    if not conn:
        return None
    if conn.get('tenantId') and conn.get('tenantId') != tenant_id:
        raise PermissionError('Unauthorized')
    return conn


def _append_event(plan, message, level='info', extra=None):
    events = list(plan.get('events') or [])
    events.append({
        'ts': int(time.time()),
        'level': level,
        'message': message,
        **(extra or {}),
    })
    plan['events'] = events[-200:]
    plan['updatedAt'] = int(time.time())


def _public_plan(plan):
    """Strip bulky snapshots from list views."""
    out = {k: v for k, v in plan.items() if k not in ('sourceSnapshot', 'masterSnapshot')}
    return out


def _offline_tree(label, mgmt_id, member_ids, extra_scp=None):
    members = []
    for acc_id, name, reachable in member_ids:
        members.append({
            'id': acc_id, 'name': name, 'email': f'{name.lower().replace(" ", "-")}@example.com',
            'status': 'ACTIVE', 'type': 'ACCOUNT', 'reachable': reachable,
        })
    root_id = f'r-{label[:4]}'
    ou_id = f'ou-{label[:4]}-workloads'
    structure = [{
        'id': root_id,
        'name': 'Root',
        'type': 'ROOT',
        'children': [
            {
                'id': ou_id,
                'name': 'Workloads',
                'type': 'OU',
                'children': members,
            },
            {
                'id': mgmt_id,
                'name': f'{label} Management',
                'email': 'mgmt@example.com',
                'status': 'ACTIVE',
                'type': 'ACCOUNT',
                'reachable': True,
            },
        ],
    }]
    policies = extra_scp or []
    attachments = []
    for p in policies:
        attachments.append({
            'targetId': root_id,
            'targetType': 'ROOT',
            'policyId': p['id'],
            'policyType': 'SERVICE_CONTROL_POLICY',
        })
    return {
        'organizationId': root_id,
        'managementAccountId': mgmt_id,
        'structure': structure,
        'policies': policies,
        'attachments': attachments,
        'capturedAt': int(time.time()),
        'offline': True,
    }


def _offline_snapshots(master_conn, source_conn):
    leave_deny = {
        'id': 'p-leave',
        'name': 'DenyLeaveOrganization',
        'type': 'SERVICE_CONTROL_POLICY',
        'awsManaged': False,
        'content': {
            'Version': '2012-10-17',
            'Statement': [{
                'Sid': 'DenyLeave',
                'Effect': 'Deny',
                'Action': 'organizations:LeaveOrganization',
                'Resource': '*',
            }],
        },
    }
    master_bpa = {
        'id': 'p-master-bpa',
        'name': 'FleetMarshal-Enforce-S3-BPA',
        'type': 'SERVICE_CONTROL_POLICY',
        'awsManaged': False,
        'content': {
            'Version': '2012-10-17',
            'Statement': [{
                'Sid': 'DenyPublicAcl',
                'Effect': 'Deny',
                'Action': ['s3:PutBucketAcl', 's3:PutAccountPublicAccessBlock'],
                'Resource': '*',
            }],
        },
    }
    source = _offline_tree(
        'src',
        '999999999999',
        [('111111111111', 'App Prod', True), ('222222222222', 'Data Lake', False)],
        extra_scp=[leave_deny],
    )
    master = _offline_tree(
        'mst',
        '888888888888',
        [('333333333333', 'Master Security', True)],
        extra_scp=[master_bpa],
    )
    source['connectionId'] = source_conn.get('id')
    master['connectionId'] = master_conn.get('id')
    return master, source


def _org_session(conn):
    return assume_role(conn['roleArn'], conn.get('externalId'))


def _probe_adoption_iam(session, child_id):
    """True if EnableAdoption IAM is present.

    ListParents is granted only on the FleetMarshalOrgAdoption policy
    (EnableAdoption=true). Read-only discover uses ListRoots/ListAccounts.
    """
    try:
        return awsops.probe_adoption_iam(session.client('organizations'), child_id)
    except Exception as e:
        print(f"adoption IAM probe skipped: {e}")
        return True


def _live_tree(session):
    return awsops.discover_organization(session.client('organizations'), session.client('sts'))


def _collect_policies(session, structure):
    return awsops.collect_policies(
        session.client('organizations'),
        structure,
        on_error=print,
    )


def _discover_connection(conn):
    if IS_OFFLINE:
        return None  # caller uses paired offline snapshots
    session = _org_session(conn)
    tree = _live_tree(session)
    policies, attachments = _collect_policies(session, tree['structure'])
    tree['policies'] = policies
    tree['attachments'] = attachments
    tree['capturedAt'] = int(time.time())
    tree['connectionId'] = conn.get('id')
    tree['adoptionIamEnabled'] = _probe_adoption_iam(session, tree.get('managementAccountId'))
    return tree


def _cache_tree(connection_id, snapshot):
    tree_data = {
        'organizationId': snapshot.get('organizationId'),
        'structure': snapshot.get('structure') or [],
    }
    try:
        dynamodb.Table(CONNECTIONS_TABLE).update_item(
            Key={'id': connection_id},
            UpdateExpression="SET cachedOrgTree = :t, cachedOrgTreeAt = :ts",
            ExpressionAttributeValues={
                ':t': json.loads(json.dumps(tree_data, default=decimal_default)),
                ':ts': int(time.time()),
            },
        )
    except Exception as e:
        print(f"Failed to cache org tree: {e}")


def _run_findings(plan):
    master = plan.get('masterSnapshot') or {}
    source = plan.get('sourceSnapshot') or {}
    selected = None
    scope = plan.get('scope') or {}
    if scope.get('type') == 'accounts':
        selected = scope.get('accountIds') or []
    findings = analysis.analyze_adoption(
        master, source,
        selected_account_ids=selected,
        mode=plan.get('mode') or 'quarantine',
        master_is_control_tower=bool(plan.get('masterIsControlTower')),
        source_is_control_tower=bool(plan.get('sourceIsControlTower')),
        source_mgmt_account_id=source.get('managementAccountId'),
        master_adoption_iam=master.get('adoptionIamEnabled', True),
        source_adoption_iam=source.get('adoptionIamEnabled', True),
    )
    plan['findings'] = findings
    plan['findingsSummary'] = analysis.summarize_findings(findings)
    blockers = plan['findingsSummary'].get('blocker', 0)
    plan['status'] = 'blocked' if blockers else 'ready'
    return findings


def _default_waves(plan):
    source = plan.get('sourceSnapshot') or {}
    waves = analysis.build_waves(
        source,
        scope=plan.get('scope') or {'type': 'org'},
        source_is_control_tower=bool(plan.get('sourceIsControlTower')),
        master_is_control_tower=bool(plan.get('masterIsControlTower')),
    )
    # Keep the in-app wave copy stable for existing clients.
    for wave in waves:
        if wave.get('id') == 'wave-1':
            wave['label'] = 'Reachable member accounts'
        elif wave.get('id') == 'wave-ct':
            wave['label'] = 'Control Tower — manual unmanage'
    return waves


# ── handlers ──────────────────────────────────────────────────────────────

def create_plan(event, context):
    try:
        user = _require_admin(event)
        body = _body(event)
        master_id = body.get('masterConnectionId')
        source_id = body.get('sourceConnectionId')
        if not master_id or not source_id:
            return _resp(400, {'error': 'masterConnectionId and sourceConnectionId are required'})
        if master_id == source_id:
            return _resp(400, {'error': 'Master and source must be different connections'})

        master = _get_connection(master_id, user['tenantId'])
        source = _get_connection(source_id, user['tenantId'])
        if not master or not source:
            return _resp(404, {'error': 'Connection not found'})

        plan = {
            'planId': str(uuid.uuid4()),
            'tenantId': user['tenantId'],
            'masterConnectionId': master_id,
            'sourceConnectionId': source_id,
            'masterName': master.get('name'),
            'sourceName': source.get('name'),
            'masterIsControlTower': bool(master.get('isControlTower')),
            'sourceIsControlTower': bool(source.get('isControlTower')),
            'status': 'discovering',
            'mode': body.get('mode') if body.get('mode') in VALID_MODES else 'quarantine',
            'scope': {'type': 'org', 'accountIds': []},
            'landingOuName': body.get('landingOuName') or f"Imported — {source.get('name') or 'source'}",
            'mapping': {},
            'waves': [],
            'findings': [],
            'findingsSummary': {},
            'events': [],
            'createdAt': int(time.time()),
            'updatedAt': int(time.time()),
            'createdBy': user.get('email', ''),
        }
        _append_event(plan, 'Plan created')
        _put_plan(plan)

        try:
            _log_audit(user['tenantId'], master_id, 'adoption_plan_created',
                       f"Adoption plan {plan['planId']} source={source.get('name')}",
                       user.get('email', ''), 'success', category='adoption')
        except Exception:
            pass

        # Discover inline so the wizard can proceed without a second round-trip failing
        try:
            return _discover_into(plan, master, source)
        except Exception as e:
            _append_event(plan, f'Discover failed: {e}', 'error')
            plan['status'] = 'failed'
            plan['error'] = str(e)
            _put_plan(plan)
            return _resp(200, _public_plan(plan))
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except Exception as e:
        print(f"create_plan: {e}")
        return _resp(500, {'error': str(e)})


def _discover_into(plan, master_conn, source_conn):
    if IS_OFFLINE:
        master_snap, source_snap = _offline_snapshots(master_conn, source_conn)
    else:
        master_snap = _discover_connection(master_conn)
        source_snap = _discover_connection(source_conn)
        _cache_tree(master_conn['id'], master_snap)
        _cache_tree(source_conn['id'], source_snap)

    plan['masterSnapshot'] = master_snap
    plan['sourceSnapshot'] = source_snap
    plan['landingOuName'] = plan.get('landingOuName') or f"Imported — {source_conn.get('name')}"
    source_root = analysis.root_id(source_snap.get('structure') or [])
    plan['mapping'] = analysis.default_ou_mapping(source_snap.get('structure') or [], 'pending:landing')
    if source_root:
        plan['mapping'][source_root] = 'pending:landing'
    _run_findings(plan)
    plan['waves'] = _default_waves(plan)
    _append_event(plan, 'Discover completed (heuristic findings, not Access Analyzer)')
    _put_plan(plan)
    return _resp(200, _public_plan(plan))


def list_plans(event, context):
    try:
        user = get_user_tenant(event)
        items = [_public_plan(p) for p in _list_plans(user['tenantId'])]
        items.sort(key=lambda p: p.get('createdAt') or 0, reverse=True)
        return _resp(200, items)
    except Exception as e:
        return _resp(500, {'error': str(e)})


def get_plan(event, context):
    try:
        user = get_user_tenant(event)
        plan_id = event['pathParameters']['planId']
        include = (event.get('queryStringParameters') or {}).get('include')
        plan = _get_plan(plan_id, user['tenantId'])
        if not plan:
            return _resp(404, {'error': 'Plan not found'})
        if include == 'snapshots':
            return _resp(200, plan)
        return _resp(200, _public_plan(plan))
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except Exception as e:
        return _resp(500, {'error': str(e)})


def discover(event, context):
    try:
        user = _require_admin(event)
        plan_id = event['pathParameters']['planId']
        plan = _get_plan(plan_id, user['tenantId'])
        if not plan:
            return _resp(404, {'error': 'Plan not found'})
        master = _get_connection(plan['masterConnectionId'], user['tenantId'])
        source = _get_connection(plan['sourceConnectionId'], user['tenantId'])
        if not master or not source:
            return _resp(404, {'error': 'Connection not found'})
        plan['status'] = 'discovering'
        return _discover_into(plan, master, source)
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except Exception as e:
        print(f"discover: {e}")
        return _resp(500, {'error': str(e)})


def get_findings(event, context):
    try:
        user = get_user_tenant(event)
        plan = _get_plan(event['pathParameters']['planId'], user['tenantId'])
        if not plan:
            return _resp(404, {'error': 'Plan not found'})
        if not plan.get('findings') and plan.get('sourceSnapshot'):
            _run_findings(plan)
            _put_plan(plan)
        return _resp(200, {
            'findings': plan.get('findings') or [],
            'summary': plan.get('findingsSummary') or {},
            'heuristic': True,
        })
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except Exception as e:
        return _resp(500, {'error': str(e)})


def update_plan(event, context):
    try:
        user = _require_admin(event)
        plan = _get_plan(event['pathParameters']['planId'], user['tenantId'])
        if not plan:
            return _resp(404, {'error': 'Plan not found'})
        body = _body(event)

        if body.get('mode') in VALID_MODES:
            plan['mode'] = body['mode']
        if isinstance(body.get('landingOuName'), str) and body['landingOuName'].strip():
            plan['landingOuName'] = body['landingOuName'].strip()
        if isinstance(body.get('mapping'), dict):
            plan['mapping'] = body['mapping']
        if isinstance(body.get('waves'), list):
            plan['waves'] = body['waves']
        if isinstance(body.get('scope'), dict):
            stype = body['scope'].get('type')
            if stype in VALID_SCOPES:
                ids = [str(i) for i in (body['scope'].get('accountIds') or [])]
                plan['scope'] = {'type': stype, 'accountIds': ids}

        if plan.get('sourceSnapshot'):
            _run_findings(plan)
            if not body.get('waves'):
                plan['waves'] = _default_waves(plan)
        _append_event(plan, 'Plan updated')
        _put_plan(plan)
        return _resp(200, _public_plan(plan))
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except Exception as e:
        return _resp(500, {'error': str(e)})


def _has_blockers(plan):
    return (plan.get('findingsSummary') or {}).get('blocker', 0) > 0


def prepare(event, context):
    """Create landing OU and recreate source OUs under it (Master org)."""
    try:
        user = _require_admin(event)
        plan = _get_plan(event['pathParameters']['planId'], user['tenantId'])
        if not plan:
            return _resp(404, {'error': 'Plan not found'})
        if _has_blockers(plan):
            return _resp(409, {'error': 'Resolve blocker findings before prepare', 'summary': plan.get('findingsSummary')})

        master = _get_connection(plan['masterConnectionId'], user['tenantId'])
        denial = read_only_denial(master)
        if denial:
            return _resp(403, denial)
        landing_name = plan.get('landingOuName') or 'Imported'
        source_structure = (plan.get('sourceSnapshot') or {}).get('structure') or []
        master_structure = (plan.get('masterSnapshot') or {}).get('structure') or []
        master_root = analysis.root_id(master_structure)

        if IS_OFFLINE:
            landing_id = f"ou-land-{plan['planId'][:8]}"
            mapping = {analysis.root_id(source_structure): landing_id} if analysis.root_id(source_structure) else {}
            for ou in analysis.ous_in(source_structure):
                if ou.get('type') == 'ROOT':
                    continue
                mapping[ou['id']] = f"ou-dst-{ou['id'][-6:]}"
            plan['landingOuId'] = landing_id
            plan['mapping'] = mapping
            plan['status'] = 'prepared'
            _append_event(plan, f'Offline prepare: landing OU {landing_id} ({landing_name})')
            _put_plan(plan)
            return _resp(200, _public_plan(plan))

        session = _org_session(master)
        org = session.client('organizations')
        prepared = awsops.prepare_landing(
            org,
            master_root=master_root,
            landing_name=landing_name,
            source_structure=source_structure,
            mirror_ous=True,
            attach_quarantine=False,
            dry_run=False,
        )
        landing_id = prepared['landingOuId']
        plan['landingOuId'] = landing_id
        plan['mapping'] = prepared['mapping']
        plan['status'] = 'prepared'
        _append_event(plan, f'Created landing OU {landing_id}')
        _put_plan(plan)
        try:
            _log_audit(user['tenantId'], plan['masterConnectionId'], 'adoption_prepare',
                       f"Landing OU {landing_id}", user.get('email', ''), 'success', category='adoption')
        except Exception:
            pass
        return _resp(200, _public_plan(plan))
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except ClientError as e:
        body = _client_error_body(e)
        return _resp(403 if _is_access_denied(e) else 400, body)
    except Exception as e:
        print(f"prepare: {e}")
        return _resp(500, {'error': str(e)})


def _dest_ou_for_account(plan, account_id):
    source = plan.get('sourceSnapshot') or {}
    return analysis.dest_ou_for_account(
        source.get('structure') or [],
        plan.get('mapping') or {},
        account_id,
        plan.get('landingOuId'),
    )


def execute_wave(event, context):
    try:
        user = _require_admin(event)
        plan = _get_plan(event['pathParameters']['planId'], user['tenantId'])
        if not plan:
            return _resp(404, {'error': 'Plan not found'})
        if _has_blockers(plan):
            return _resp(409, {'error': 'Resolve blocker findings before execute', 'summary': plan.get('findingsSummary')})
        if not plan.get('landingOuId'):
            return _resp(409, {'error': 'Run prepare to create the landing OU first'})

        wave_id = event['pathParameters']['waveId']
        wave = next((w for w in (plan.get('waves') or []) if w.get('id') == wave_id), None)
        if not wave:
            return _resp(404, {'error': 'Wave not found'})
        if wave.get('status') == 'needs_manual_ct':
            return _resp(409, {
                'error': 'Control Tower enrolled accounts must be unmanaged manually before execute',
                'wave': wave,
            })

        source = _get_connection(plan['sourceConnectionId'], user['tenantId'])
        master = _get_connection(plan['masterConnectionId'], user['tenantId'])
        denial = read_only_denial(source) or read_only_denial(master)
        if denial:
            return _resp(403, denial)
        source_mgmt = (plan.get('sourceSnapshot') or {}).get('managementAccountId')
        results = []

        wave['status'] = 'executing'
        _put_plan(plan)

        if IS_OFFLINE:
            for acc_id in wave.get('accountIds') or []:
                if acc_id == source_mgmt:
                    results.append({'accountId': acc_id, 'status': 'skipped', 'reason': 'management account'})
                    continue
                dest = _dest_ou_for_account(plan, acc_id)
                results.append({'accountId': acc_id, 'status': 'moved', 'destinationOuId': dest, 'offline': True})
                _append_event(plan, f'Offline move {acc_id} → {dest}', extra={'accountId': acc_id})
            wave['status'] = 'completed'
            wave['results'] = results
            plan['status'] = 'executing'
            if all(w.get('status') in ('completed', 'needs_manual_ct', 'skipped') for w in plan.get('waves') or []):
                plan['status'] = 'completed'
            _put_plan(plan)
            return _resp(200, {'wave': wave, 'plan': _public_plan(plan)})

        source_org = _org_session(source).client('organizations')
        master_org = _org_session(master).client('organizations')
        dest_root = analysis.root_id((plan.get('masterSnapshot') or {}).get('structure') or [])

        for acc_id in wave.get('accountIds') or []:
            dest = _dest_ou_for_account(plan, acc_id)
            result = awsops.migrate_account_in_app(
                source_org, master_org, acc_id,
                dest_ou_id=dest,
                source_mgmt_account_id=source_mgmt,
                dest_root_id=dest_root,
                plan_id=plan['planId'],
            )
            if result.get('accessDenied'):
                result['error'] = ADOPTION_IAM_ERROR
            results.append(result)
            status = result.get('status')
            if status == 'error':
                _append_event(plan, f"Failed {acc_id}: {result.get('error')}", 'error', extra={'accountId': acc_id})
            else:
                _append_event(plan, f"{status} {acc_id}", extra={'accountId': acc_id, 'handshakeId': result.get('handshakeId')})
            if status != 'skipped':
                try:
                    _log_audit(user['tenantId'], plan['masterConnectionId'], 'adoption_account_moved',
                               f"{acc_id} → {dest} ({status})", user.get('email', ''),
                               'success' if status in ('moved', 'invited') else 'failure',
                               category='adoption')
                except Exception:
                    pass

        wave['results'] = results
        wave['status'] = 'completed' if all(r.get('status') in ('moved', 'invited', 'skipped') for r in results) else 'failed'
        if all(w.get('status') in ('completed', 'needs_manual_ct', 'skipped') for w in plan.get('waves') or []):
            plan['status'] = 'completed'
        else:
            plan['status'] = 'executing'
        _put_plan(plan)
        return _resp(200, {'wave': wave, 'plan': _public_plan(plan)})
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except ClientError as e:
        body = _client_error_body(e)
        return _resp(403 if _is_access_denied(e) else 400, body)
    except Exception as e:
        print(f"execute_wave: {e}")
        return _resp(500, {'error': str(e)})


def get_events(event, context):
    try:
        user = get_user_tenant(event)
        plan = _get_plan(event['pathParameters']['planId'], user['tenantId'])
        if not plan:
            return _resp(404, {'error': 'Plan not found'})
        return _resp(200, plan.get('events') or [])
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except Exception as e:
        return _resp(500, {'error': str(e)})


def export_iac(event, context):
    """Generate Terraform + CloudFormation for the Master OU tree. Optionally commit via git_client."""
    try:
        user = _require_admin(event)
        connection_id = event['pathParameters']['connectionId']
        conn = _get_connection(connection_id, user['tenantId'])
        if not conn:
            return _resp(404, {'error': 'Connection not found'})
        body = _body(event)
        commit = bool(body.get('commit'))

        if IS_OFFLINE:
            snapshot = _offline_snapshots(conn, conn)[0]
        else:
            snapshot = _discover_connection(conn)

        org_id = conn.get('orgId') or snapshot.get('awsOrgId') or connection_id
        tf, imports = analysis.generate_org_structure_tf(snapshot.get('structure') or [], org_id)
        cfn = analysis.generate_org_structure_cfn(snapshot.get('structure') or [], org_id)
        result = {
            'orgId': org_id,
            'terraform': tf,
            'importBlocks': imports,
            'cloudformation': cfn,
            'committed': False,
            'note': 'Terraform is the write path. CloudFormation is export-only. close_on_deletion must stay false.',
        }

        if commit and not IS_OFFLINE:
            try:
                import git_client
                files = {
                    f'organizations/{org_id}/org_structure.tf': tf,
                    f'organizations/{org_id}/org_structure_imports.tf': imports,
                    f'organizations/{org_id}/org_structure.yaml': cfn,
                }
                sha = git_client.scaffold_org(org_id, files, f"Import OU structure for {org_id}")
                result['committed'] = True
                result['commit'] = sha
            except Exception as ge:
                result['commitError'] = str(ge)

        if not IS_OFFLINE:
            try:
                dynamodb.Table(CONNECTIONS_TABLE).update_item(
                    Key={'id': connection_id},
                    UpdateExpression="SET iacManaged = :t",
                    ExpressionAttributeValues={':t': True},
                )
            except Exception:
                pass
            result['iacManaged'] = True

        try:
            _log_audit(user['tenantId'], connection_id, 'adoption_iac_import',
                       f"OU IaC generated for {org_id}", user.get('email', ''), 'success', category='adoption')
        except Exception:
            pass
        return _resp(200, result)
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except Exception as e:
        print(f"export_iac: {e}")
        return _resp(500, {'error': str(e)})


def mutate_ou(event, context):
    """Create / rename / move an OU on the Master org."""
    try:
        user = _require_admin(event)
        connection_id = event['pathParameters']['connectionId']
        conn = _get_connection(connection_id, user['tenantId'])
        if not conn:
            return _resp(404, {'error': 'Connection not found'})
        denial = read_only_denial(conn)
        if denial:
            return _resp(403, denial)
        body = _body(event)
        action = (body.get('action') or '').lower()
        if action not in ('create', 'rename', 'move'):
            return _resp(400, {'error': 'action must be create, rename, or move'})

        if IS_OFFLINE:
            fake_id = f"ou-{action}-{str(uuid.uuid4())[:6]}"
            return _resp(200, {
                'offline': True,
                'action': action,
                'organizationalUnit': {
                    'Id': body.get('ouId') or fake_id,
                    'Name': body.get('name') or 'OU',
                    'ParentId': body.get('parentId'),
                },
            })

        org = _org_session(conn).client('organizations')
        if action == 'create':
            parent_id = body.get('parentId')
            name = (body.get('name') or '').strip()
            if not parent_id or not name:
                return _resp(400, {'error': 'parentId and name are required'})
            created = org.create_organizational_unit(ParentId=parent_id, Name=name[:128])
            result = created['OrganizationalUnit']
        elif action == 'rename':
            ou_id = body.get('ouId')
            name = (body.get('name') or '').strip()
            if not ou_id or not name:
                return _resp(400, {'error': 'ouId and name are required'})
            result = org.update_organizational_unit(OrganizationalUnitId=ou_id, Name=name[:128])['OrganizationalUnit']
        else:
            ou_id = body.get('ouId')
            parent_id = body.get('parentId')
            if not ou_id or not parent_id:
                return _resp(400, {'error': 'ouId and parentId are required'})
            org.move_organizational_unit(OrganizationalUnitId=ou_id, DestinationParentId=parent_id)
            result = {'Id': ou_id, 'ParentId': parent_id}

        try:
            _log_audit(user['tenantId'], connection_id, f'adoption_ou_{action}',
                       json.dumps(body), user.get('email', ''), 'success', category='adoption')
        except Exception:
            pass
        return _resp(200, {'action': action, 'organizationalUnit': result})
    except PermissionError as e:
        return _resp(403, {'error': str(e)})
    except ClientError as e:
        body = _client_error_body(e)
        return _resp(403 if _is_access_denied(e) else 400, body)
    except Exception as e:
        return _resp(500, {'error': str(e)})
