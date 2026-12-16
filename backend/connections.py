import boto3
from botocore.exceptions import ClientError
import os
import json
import uuid
import time
from common.access_mode import parse_access_mode, read_only_http_response
from common.demo_admin import can_set_demo_flag
from common.utils import get_user_tenant
from common.aws_lib import assume_role, standalone_account
from common.audit import log_action as _log_audit
from boto3.dynamodb.conditions import Key
from common.encoders import decimal_default
from common.http_cache import cacheable_json, public_connection

dynamodb = boto3.resource('dynamodb')
TABLE_NAME = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')
IS_OFFLINE = os.environ.get('IS_OFFLINE')
MOCK_FILE = 'connections.json'

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}

# CloudFormation resources created during connect / baseline deploy.
MGMT_STACK_NAMES = ('FleetMarshal-MgmtRole',)
MEMBER_ROLE_STACKSET_PREFIXES = ('FleetMarshal-Member-Roles', 'FleetMarshal-Member-Role')
BASELINE_STACKSET_PREFIXES = ('FleetMarshal-SecurityBaseline', 'FleetMarshal-Security-Baseline')
FLEETMARSHAL_STACKSET_PREFIX = 'FleetMarshal-'
MGMT_ROLE_TEMPLATE_URL = os.environ.get(
    'MGMT_ROLE_TEMPLATE_URL',
    os.environ.get(
        'MGMT_ROLE_TEMPLATE_URL',
        'https://example.com/cf/fleetmarshal-mgmt-role.yaml',
    ),
)
MGMT_STACK_REGION = os.environ.get(
    'MGMT_STACK_REGION',
    os.environ.get('MGMT_STACK_REGION', 'us-east-1'),
)


def _query_flag(qs, *keys):
    qs = qs or {}
    for key in keys:
        val = str(qs.get(key, '')).lower()
        if val in ('1', 'true', 'yes'):
            return True
    return False


def _matches_prefix(name, prefixes):
    return any(name == p or name.startswith(p) for p in prefixes)


def _delete_stackset_instances(cfn, stack_set_name):
    """Delete all instances for a StackSet (self-managed or service-managed)."""
    describe = cfn.describe_stack_set(StackSetName=stack_set_name)['StackSet']
    permission_model = describe.get('PermissionModel', 'SELF_MANAGED')

    summaries = []
    paginator = cfn.get_paginator('list_stack_instances')
    for page in paginator.paginate(StackSetName=stack_set_name):
        summaries.extend(page.get('Summaries') or [])

    if not summaries:
        return {'stackSet': stack_set_name, 'instances': 0, 'status': 'empty'}

    # Group accounts by region for fewer API calls
    by_region = {}
    for item in summaries:
        region = item.get('Region') or 'us-east-1'
        account = item.get('Account')
        if not account:
            continue
        by_region.setdefault(region, set()).add(account)

    op_ids = []
    for region, accounts in by_region.items():
        params = {
            'StackSetName': stack_set_name,
            'Regions': [region],
            'RetainStacks': False,
        }
        if permission_model == 'SERVICE_MANAGED':
            # Prefer account list from instances; OU-wide delete needs org tree walk.
            params['DeploymentTargets'] = {'Accounts': sorted(accounts)}
            params['CallAs'] = describe.get('CallAs', 'SELF')
        else:
            params['Accounts'] = sorted(accounts)
        resp = cfn.delete_stack_instances(**params)
        op_ids.append(resp.get('OperationId'))

    return {
        'stackSet': stack_set_name,
        'instances': len(summaries),
        'operations': op_ids,
        'status': 'instances_delete_started',
    }


def _cleanup_customer_cloudformation(session, delete_member_roles=False,
                                     delete_baseline=False, delete_mgmt_stack=False):
    """
    Best-effort cleanup of FleetMarshal CloudFormation in the customer mgmt account.
    StackSets are deleted before the management role stack (role is required to call CFN).
    """
    cfn = session.client('cloudformation')
    result = {
        'memberRoles': [],
        'baseline': [],
        'mgmtStack': None,
        'warnings': [],
        'errors': [],
    }

    want_stacksets = delete_member_roles or delete_baseline
    stack_sets = []
    if want_stacksets:
        try:
            paginator = cfn.get_paginator('list_stack_sets')
            for page in paginator.paginate(Status='ACTIVE'):
                for summary in page.get('Summaries') or []:
                    name = summary.get('StackSetName') or ''
                    if name.startswith(FLEETMARSHAL_STACKSET_PREFIX):
                        stack_sets.append(name)
        except ClientError as e:
            result['errors'].append(f"ListStackSets failed: {e.response['Error'].get('Message', str(e))}")
            return result

    for name in stack_sets:
        is_member = _matches_prefix(name, MEMBER_ROLE_STACKSET_PREFIXES)
        is_baseline = _matches_prefix(name, BASELINE_STACKSET_PREFIXES)
        if delete_member_roles and is_member:
            bucket = 'memberRoles'
        elif delete_baseline and is_baseline:
            bucket = 'baseline'
        elif delete_member_roles and delete_baseline and name.startswith(FLEETMARSHAL_STACKSET_PREFIX):
            # Other FleetMarshal-* StackSets when both org cleanups are selected
            bucket = 'baseline' if 'Baseline' in name or 'baseline' in name else 'memberRoles'
        elif (delete_member_roles or delete_baseline) and not (is_member or is_baseline):
            # Skip unrelated FleetMarshal StackSets unless both toggles are on
            if not (delete_member_roles and delete_baseline):
                continue
            bucket = 'memberRoles'
        else:
            continue

        try:
            info = _delete_stackset_instances(cfn, name)
            try:
                cfn.delete_stack_set(StackSetName=name)
                info['status'] = 'stack_set_deleted'
            except ClientError as e:
                # Instances delete is async — StackSet may still have instances briefly.
                info['status'] = 'instances_delete_started'
                info['stackSetDeleteError'] = e.response['Error'].get('Message', str(e))
                result['warnings'].append(
                    f"{name}: stack instances delete started; finish StackSet removal in AWS if needed."
                )
            result[bucket].append(info)
        except ClientError as e:
            msg = e.response['Error'].get('Message', str(e))
            result['errors'].append(f"{name}: {msg}")

    if delete_mgmt_stack:
        deleted = False
        last_err = None
        for stack_name in MGMT_STACK_NAMES:
            try:
                cfn.delete_stack(StackName=stack_name)
                result['mgmtStack'] = {'stack': stack_name, 'status': 'delete_started'}
                deleted = True
                break
            except ClientError as e:
                code = e.response['Error'].get('Code', '')
                last_err = e.response['Error'].get('Message', str(e))
                if code in ('ValidationError',):
                    # Stack does not exist — try next alias
                    continue
                result['errors'].append(f"{stack_name}: {last_err}")
                break
        if not deleted and last_err and not result['mgmtStack']:
            result['warnings'].append(
                f"Management stack not deleted ({last_err}). "
                "Confirm stack name FleetMarshal-MgmtRole exists in the management account."
            )

    return result



def load_mock_data():
    if not os.path.exists(MOCK_FILE):
        return []
    try:
        with open(MOCK_FILE, 'r') as f:
            return json.load(f)
    except:
        return []


def save_mock_data(data):
    with open(MOCK_FILE, 'w') as f:
        json.dump(data, f, indent=2)


def _validate_connection(role_arn, external_id):
    """
    Validates a connection by assuming the IAM role and calling DescribeOrganization.
    Returns (org_id, is_control_tower) on success, raises on failure.

    An account that is not in an organization still connects. Its org id is
    standalone-<account id> and scans treat that account as the only target.
    AccessDenied and other errors still fail the connection.
    """
    session = assume_role(role_arn, external_id)
    org_client = session.client('organizations')
    try:
        org_resp = org_client.describe_organization()
    except ClientError as exc:
        code = exc.response.get('Error', {}).get('Code', '')
        if code != 'AWSOrganizationsNotInUseException':
            raise
        account = standalone_account(session)
        return f"standalone-{account['Id']}", False
    org_id = org_resp['Organization']['Id']

    # Detect Control Tower by probing for the AWSControlTowerExecution role
    is_control_tower = False
    try:
        iam_client = session.client('iam')
        iam_client.get_role(RoleName='AWSControlTowerExecution')
        is_control_tower = True
    except ClientError:
        pass

    return org_id, is_control_tower


def get_all(event, context):
    try:
        if IS_OFFLINE:
            items = load_mock_data()
        else:
            user = get_user_tenant(event)
            tenant_id = user['tenantId']

            table = dynamodb.Table(TABLE_NAME)
            response = table.query(
                IndexName='TenantIndex',
                KeyConditionExpression=Key('tenantId').eq(tenant_id)
            )
            items = response.get('Items', [])

        return cacheable_json(event, [public_connection(i) for i in items])
    except Exception as e:
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def create(event, context):
    try:
        body = json.loads(event.get('body', '{}'))

        # Get Tenant Context
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Admin role required"})
            }

        # Enforce organization limit for trial-tier tenants
        if not IS_OFFLINE and user.get('tier') == 'free_trial':
            tenants_table = dynamodb.Table(os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev'))
            tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
            tenant = tenant_resp.get('Item', {})
            max_orgs = int(tenant.get('maxOrganizations', 1))

            table = dynamodb.Table(TABLE_NAME)
            existing = table.query(
                IndexName='TenantIndex',
                KeyConditionExpression=Key('tenantId').eq(tenant_id),
                Select='COUNT'
            )
            current_count = existing.get('Count', 0)
            if current_count >= max_orgs:
                return {
                    "statusCode": 403,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({
                        "error": f"Free trial allows {max_orgs} organization(s). Upgrade to connect more.",
                        "code": "LIMIT_EXCEEDED"
                    })
                }

        name = body.get('name')
        role_arn = body.get('roleArn')
        external_id = body.get('externalId')
        try:
            access_mode = parse_access_mode(body.get('accessMode'))
        except ValueError as exc:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": str(exc)})
            }

        if not name or not role_arn or not external_id:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Missing name, roleArn, or externalId"})
            }

        # --- Validate connection by assuming role and calling DescribeOrganization ---
        org_id = "o-unknown"
        is_control_tower = False

        if not IS_OFFLINE:
            try:
                org_id, is_control_tower = _validate_connection(role_arn, external_id)
            except ClientError as e:
                error_code = e.response['Error']['Code']
                error_msg = e.response['Error']['Message']
                print(f"Connection validation failed: [{error_code}] {error_msg}")
                return {
                    "statusCode": 400,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({
                        "error": f"Connection validation failed: {error_msg}",
                        "code": error_code
                    })
                }
            except Exception as e:
                print(f"Connection validation failed: {str(e)}")
                return {
                    "statusCode": 400,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({
                        "error": f"Connection validation failed: {str(e)}"
                    })
                }

        item = {
            'id': str(uuid.uuid4()),
            'tenantId': tenant_id,
            'name': name,
            'roleArn': role_arn,
            'orgId': org_id,
            'isControlTower': is_control_tower,
            'externalId': external_id,
            'accessMode': access_mode,
            'status': 'Connected',
            'lastScan': None,
            'createdAt': int(time.time()),
            'orgRole': 'standalone',
        }

        if IS_OFFLINE:
            current_data = load_mock_data()
            current_data.append(item)
            save_mock_data(current_data)
        else:
            table = dynamodb.Table(TABLE_NAME)
            table.put_item(Item=item)

        try:
            _log_audit(tenant_id, item['id'], 'connection_created',
                       f'Connected "{name}" ({org_id})',
                       user.get('email', ''), 'success', category='connection')
        except Exception:
            pass

        return {
            "statusCode": 201,
            "headers": CORS_HEADERS,
            "body": json.dumps(item)
        }

    except Exception as e:
        print(f"Error: {str(e)}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def update(event, context):
    """
    Update an existing connection (name and/or roleArn).
    Re-validates if the roleArn is changed.
    """
    try:
        connection_id = event['pathParameters']['id']
        body = json.loads(event.get('body', '{}'))

        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Admin role required"})
            }

        table = dynamodb.Table(TABLE_NAME)
        resp = table.get_item(Key={'id': connection_id})
        item = resp.get('Item')

        if not item:
            return {"statusCode": 404, "headers": CORS_HEADERS, "body": json.dumps({"error": "Connection not found"})}

        if item.get('tenantId') != tenant_id:
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Unauthorized access to this resource"})
            }

        new_name = body.get('name', item['name'])
        new_role_arn = body.get('roleArn', item['roleArn'])

        # Re-validate if ARN changed
        update_expr_parts = ["#n = :name"]
        expr_names = {"#n": "name"}
        expr_values = {":name": new_name}

        if new_role_arn != item['roleArn']:
            try:
                org_id, is_control_tower = _validate_connection(new_role_arn, item['externalId'])
                update_expr_parts.extend(["roleArn = :arn", "orgId = :oid", "isControlTower = :ct"])
                expr_values[":arn"] = new_role_arn
                expr_values[":oid"] = org_id
                expr_values[":ct"] = is_control_tower
            except Exception as e:
                return {
                    "statusCode": 400,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": f"Connection validation failed: {str(e)}"})
                }

        if 'orgRole' in body:
            org_role = body.get('orgRole') or 'standalone'
            if org_role not in ('standalone', 'master', 'source'):
                return {
                    "statusCode": 400,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": "orgRole must be standalone, master, or source"})
                }
            if org_role == 'master':
                existing = table.query(
                    IndexName='TenantIndex',
                    KeyConditionExpression=Key('tenantId').eq(tenant_id),
                ).get('Items', [])
                for other in existing:
                    if other.get('id') != connection_id and other.get('orgRole') == 'master':
                        return {
                            "statusCode": 409,
                            "headers": CORS_HEADERS,
                            "body": json.dumps({
                                "error": f"Tenant already has a Master org ({other.get('name') or other.get('id')}). Demote it first."
                            })
                        }
            update_expr_parts.append("orgRole = :orgRole")
            expr_values[":orgRole"] = org_role

        if 'accessMode' in body:
            try:
                access_mode = parse_access_mode(body.get('accessMode'), default=None)
            except ValueError as exc:
                return {
                    "statusCode": 400,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": str(exc)})
                }
            if access_mode is None:
                return {
                    "statusCode": 400,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": "accessMode must be read-only or manage"})
                }
            update_expr_parts.append("accessMode = :accessMode")
            expr_values[":accessMode"] = access_mode

        # isDemo is a hosted-demo switch. DEMO_ADMIN_EMAILS lists who may set it.
        if 'isDemo' in body:
            user_email = user.get('email', '')
            if not can_set_demo_flag(user_email):
                return {
                    "statusCode": 403,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({
                        "error": "Only a configured demo admin can set the isDemo flag"
                    })
                }
            update_expr_parts.append("isDemo = :demo")
            expr_values[":demo"] = bool(body['isDemo'])

        table.update_item(
            Key={'id': connection_id},
            UpdateExpression="SET " + ", ".join(update_expr_parts),
            ExpressionAttributeNames=expr_names,
            ExpressionAttributeValues=expr_values
        )

        # Fetch updated item
        updated = table.get_item(Key={'id': connection_id}).get('Item', {})

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps(updated, default=decimal_default)
        }

    except Exception as e:
        print(f"Error updating connection: {str(e)}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def delete(event, context):
    """
    Disconnect a connection. Optional query flags (Admin only):
      restoreRemediations=true — revert applied remediation snapshots before cleanup
      deleteMemberRoles=true  — delete FleetMarshal-Member-Roles StackSet(s)
      deleteBaseline=true     — delete FleetMarshal-SecurityBaseline StackSet(s) (destructive)
      deleteMgmtStack=true    — delete FleetMarshal-MgmtRole stack (do after StackSets)
    """
    try:
        connection_id = event['pathParameters']['id']
        qs = event.get('queryStringParameters') or {}
        restore_remediations = _query_flag(qs, 'restoreRemediations', 'restoreOriginal')
        delete_member_roles = _query_flag(qs, 'deleteMemberRoles', 'deleteStackSets')
        delete_baseline = _query_flag(qs, 'deleteBaseline', 'deleteSecurityBaseline')
        delete_mgmt_stack = _query_flag(qs, 'deleteMgmtStack', 'deleteMgmtRole')
        wants_aws_cleanup = delete_member_roles or delete_baseline or delete_mgmt_stack

        if IS_OFFLINE:
            current_data = load_mock_data()
            new_data = [c for c in current_data if c['id'] != connection_id]
            save_mock_data(new_data)
            if restore_remediations or wants_aws_cleanup:
                return {
                    "statusCode": 200,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({
                        "deleted": True,
                        "restore": {
                            "revertedCount": 0,
                            "message": "Offline mode — remediation restore skipped.",
                        } if restore_remediations else None,
                        "cleanup": {
                            "memberRoles": [],
                            "baseline": [],
                            "mgmtStack": {"status": "skipped_offline"} if delete_mgmt_stack else None,
                            "warnings": ["Offline mode — AWS CloudFormation cleanup skipped."],
                            "errors": [],
                        } if wants_aws_cleanup else None,
                    })
                }
        else:
            # Verify ownership
            user = get_user_tenant(event)
            tenant_id = user['tenantId']

            if user['role'] != 'Admin':
                return {
                    "statusCode": 403,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": "Admin role required"})
                }

            table = dynamodb.Table(TABLE_NAME)
            resp = table.get_item(Key={'id': connection_id})
            item = resp.get('Item')

            if not item:
                return {
                    "statusCode": 404,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": "Connection not found"})
                }

            if item.get('tenantId') != tenant_id:
                return {
                    "statusCode": 403,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({"error": "Unauthorized access to this resource"})
                }

            restore_result = None
            if restore_remediations:
                if not item.get('roleArn'):
                    return {
                        "statusCode": 400,
                        "headers": CORS_HEADERS,
                        "body": json.dumps({
                            "error": "Connection has no roleArn; cannot restore remediations in AWS."
                        })
                    }
                try:
                    from inventory import restore_remediations_for_connection
                    restore_result = restore_remediations_for_connection(
                        item,
                        user_email=user.get('email', ''),
                        reason='disconnect',
                    )
                except Exception as e:
                    return {
                        "statusCode": 502,
                        "headers": CORS_HEADERS,
                        "body": json.dumps({
                            "error": (
                                "Remediation restore failed before disconnect; "
                                f"connection was NOT removed. {e}"
                            ),
                        })
                    }
                if restore_result.get('errors'):
                    return {
                        "statusCode": 502,
                        "headers": CORS_HEADERS,
                        "body": json.dumps({
                            "error": (
                                "Remediation restore reported errors; connection was NOT removed. "
                                + "; ".join(restore_result['errors'])
                            ),
                            "restore": restore_result,
                        }, default=decimal_default)
                    }

            cleanup = None
            if wants_aws_cleanup:
                role_arn = item.get('roleArn')
                external_id = item.get('externalId')
                if not role_arn:
                    return {
                        "statusCode": 400,
                        "headers": CORS_HEADERS,
                        "body": json.dumps({
                            "error": "Connection has no roleArn; cannot clean up CloudFormation in AWS."
                        })
                    }
                try:
                    session = assume_role(role_arn, external_id)
                    cleanup = _cleanup_customer_cloudformation(
                        session,
                        delete_member_roles=delete_member_roles,
                        delete_baseline=delete_baseline,
                        delete_mgmt_stack=delete_mgmt_stack,
                    )
                except ClientError as e:
                    err = e.response.get('Error') or {}
                    return {
                        "statusCode": 502,
                        "headers": CORS_HEADERS,
                        "body": json.dumps({
                            "error": (
                                "Could not assume the connection role to clean up CloudFormation. "
                                f"{err.get('Message', str(e))} "
                                "Disconnect without AWS cleanup, or fix the role trust/permissions and retry."
                            ),
                            "code": err.get('Code', 'AccessDenied'),
                            "restore": restore_result,
                        }, default=decimal_default)
                    }
                except Exception as e:
                    return {
                        "statusCode": 502,
                        "headers": CORS_HEADERS,
                        "body": json.dumps({
                            "error": f"AWS cleanup failed before disconnect: {str(e)}",
                            "restore": restore_result,
                        }, default=decimal_default)
                    }

                if cleanup.get('errors'):
                    # Keep the connection so the admin can fix IAM / retry cleanup.
                    return {
                        "statusCode": 502,
                        "headers": CORS_HEADERS,
                        "body": json.dumps({
                            "error": (
                                "AWS cleanup reported errors; connection was NOT removed. "
                                + "; ".join(cleanup['errors'])
                            ),
                            "cleanup": cleanup,
                            "restore": restore_result,
                        }, default=decimal_default)
                    }

            # Drop inventory rows for this connection (best-effort)
            try:
                inv_table_name = os.environ.get('INVENTORY_TABLE')
                if inv_table_name:
                    inv = dynamodb.Table(inv_table_name)
                    resp_inv = inv.query(
                        KeyConditionExpression=Key('connectionId').eq(connection_id),
                    )
                    for row in resp_inv.get('Items') or []:
                        inv.delete_item(Key={'connectionId': connection_id, 'sk': row['sk']})
            except Exception as inv_err:
                print(f"[CONNECTIONS] inventory cleanup non-fatal: {inv_err}")

            table.delete_item(Key={'id': connection_id})

            scope_bits = ['connection']
            if restore_remediations:
                scope_bits.append('restoreRemediations')
            if delete_member_roles:
                scope_bits.append('memberRoles')
            if delete_baseline:
                scope_bits.append('baseline')
            if delete_mgmt_stack:
                scope_bits.append('mgmtStack')
            try:
                _log_audit(
                    tenant_id, connection_id, 'connection_deleted',
                    f'Deleted connection "{item.get("name", connection_id)}" '
                    f'(scope: {", ".join(scope_bits)})',
                    user.get('email', ''), 'success', category='connection'
                )
            except Exception:
                pass

            if restore_remediations or wants_aws_cleanup:
                return {
                    "statusCode": 200,
                    "headers": CORS_HEADERS,
                    "body": json.dumps({
                        "deleted": True,
                        "restore": restore_result,
                        "cleanup": cleanup,
                    }, default=decimal_default)
                }

        # 204 with empty body is correct REST; clients must not call response.json().
        return {
            "statusCode": 204,
            "headers": CORS_HEADERS,
            "body": ""
        }
    except Exception as e:
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def _truthy(val):
    return str(val or '').lower() in ('1', 'true', 'yes')


def _update_mgmt_role_stack(session, *, enable_adoption=None, template_url=None, stack_name=None):
    """
    Update FleetMarshal-MgmtRole in the customer management account to the latest template.
    Preserves existing parameters unless enable_adoption is explicitly provided.
    """
    stack_name = stack_name or MGMT_STACK_NAMES[0]
    template_url = template_url or MGMT_ROLE_TEMPLATE_URL
    cfn = session.client('cloudformation', region_name=MGMT_STACK_REGION)

    # Confirm stack exists and capture current params
    try:
        desc = cfn.describe_stacks(StackName=stack_name)['Stacks'][0]
    except ClientError as e:
        code = (e.response.get('Error') or {}).get('Code', '')
        msg = (e.response.get('Error') or {}).get('Message', str(e))
        if code in ('ValidationError',) or 'does not exist' in msg.lower():
            raise ValueError(
                f"CloudFormation stack {stack_name} was not found in {MGMT_STACK_REGION}. "
                "Deploy it from Connections first, then retry Update stack."
            ) from e
        raise

    status = desc.get('StackStatus', '')
    if status.endswith('_IN_PROGRESS'):
        raise ValueError(
            f"Stack {stack_name} is currently {status}. Wait for that operation to finish, then retry."
        )

    params = []
    for p in desc.get('Parameters') or []:
        key = p['ParameterKey']
        if key == 'EnableAdoption' and enable_adoption is not None:
            params.append({
                'ParameterKey': key,
                'ParameterValue': 'true' if enable_adoption else 'false',
            })
        else:
            params.append({'ParameterKey': key, 'UsePreviousValue': True})

    try:
        resp = cfn.update_stack(
            StackName=stack_name,
            TemplateURL=template_url,
            Parameters=params,
            Capabilities=['CAPABILITY_NAMED_IAM', 'CAPABILITY_IAM'],
        )
    except ClientError as e:
        err = e.response.get('Error') or {}
        code = err.get('Code', '')
        msg = err.get('Message', str(e))
        if 'No updates are to be performed' in msg:
            return {
                'stackName': stack_name,
                'stackId': desc.get('StackId'),
                'status': status,
                'updated': False,
                'message': 'Stack is already up to date with the published template.',
                'templateUrl': template_url,
            }
        if code in ('AccessDenied', 'AccessDeniedException') or 'not authorized' in msg.lower():
            raise PermissionError(
                "The connection role is not allowed to update CloudFormation "
                f"({msg}). FleetMarshalRole cannot edit its own trust policy. "
                f"Apply template updates for stack {stack_name} in the AWS console as an IAM admin."
            ) from e
        raise

    return {
        'stackName': stack_name,
        'stackId': resp.get('StackId') or desc.get('StackId'),
        'status': 'UPDATE_IN_PROGRESS',
        'updated': True,
        'message': (
            f"Update started for {stack_name}. CloudFormation will apply the latest "
            "FleetMarshalRole template; this usually finishes within a few minutes."
        ),
        'templateUrl': template_url,
    }


def update_mgmt_stack(event, context):
    """
    POST /connections/{id}/update-stack

    Assumes the connection role and runs CloudFormation UpdateStack on
    FleetMarshal-MgmtRole using the published S3 template URL.
    Optional body: { "enableAdoption": true|false }
    """
    try:
        connection_id = event['pathParameters']['id']
        body = {}
        raw = event.get('body') or '{}'
        if isinstance(raw, dict):
            body = raw
        else:
            try:
                body = json.loads(raw)
            except (TypeError, ValueError):
                body = {}

        enable_adoption = body.get('enableAdoption', None)
        if enable_adoption is not None:
            enable_adoption = _truthy(enable_adoption)

        if IS_OFFLINE:
            return {
                'statusCode': 200,
                'headers': CORS_HEADERS,
                'body': json.dumps({
                    'stackName': MGMT_STACK_NAMES[0],
                    'updated': False,
                    'status': 'skipped_offline',
                    'message': 'Offline mode — CloudFormation update skipped.',
                }),
            }

        user = get_user_tenant(event)
        tenant_id = user['tenantId']
        if user.get('role') != 'Admin':
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Admin role required'}),
            }

        table = dynamodb.Table(TABLE_NAME)
        item = table.get_item(Key={'id': connection_id}).get('Item')
        if not item:
            return {
                'statusCode': 404,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Connection not found'}),
            }
        if item.get('tenantId') != tenant_id:
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Unauthorized access to this resource'}),
            }
        denied = read_only_http_response(item, CORS_HEADERS)
        if denied:
            return denied

        role_arn = item.get('roleArn')
        external_id = item.get('externalId')
        if not role_arn:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Connection has no roleArn'}),
            }

        try:
            session = assume_role(role_arn, external_id)
            result = _update_mgmt_role_stack(session, enable_adoption=enable_adoption)
        except PermissionError as e:
            return {
                'statusCode': 403,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e), 'code': 'UpdateStackAccessDenied'}),
            }
        except ValueError as e:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)}),
            }
        except ClientError as e:
            err = e.response.get('Error') or {}
            return {
                'statusCode': 502,
                'headers': CORS_HEADERS,
                'body': json.dumps({
                    'error': err.get('Message', str(e)),
                    'code': err.get('Code', 'ClientError'),
                }),
            }

        try:
            _log_audit(
                tenant_id, connection_id, 'mgmt_stack_update',
                f'Updated CloudFormation stack {result.get("stackName")} '
                f'(updated={result.get("updated")})',
                user.get('email', ''), 'success', category='connection',
            )
        except Exception:
            pass

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps(result, default=decimal_default),
        }
    except Exception as e:
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)}),
        }


def connection_http(event, context):
    """
    Shared HTTP entry for PUT /connections/{id} and POST /connections/{id}/update-stack.

    Sharing one Lambda avoids an extra Function + LogGroup near the CFN 500-resource limit.
    """
    method = (event.get('httpMethod') or '').upper()
    path = event.get('path') or ''
    resource = event.get('resource') or ''
    if method == 'POST' and (
        path.rstrip('/').endswith('/update-stack')
        or resource.rstrip('/').endswith('/update-stack')
    ):
        return update_mgmt_stack(event, context)
    return update(event, context)
