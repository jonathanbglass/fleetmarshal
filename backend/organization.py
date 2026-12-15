import json
import boto3
import time
from botocore.exceptions import ClientError
from common.utils import get_user_tenant
from common.aws_lib import assume_role, chained_assume_role
from common.encoders import decimal_default
from common.http_cache import cacheable_json, etag_for

dynamodb = boto3.resource('dynamodb')
import os
CONNECTIONS_TABLE = os.environ['CONNECTIONS_TABLE']

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}

ASSUME_ROLE_DENIED = (
    "FleetMarshal could not assume the IAM role on this connection ({role_arn}). "
    "Most often the role trust policy is missing the FleetMarshal account principal "
    "or the External ID does not match this connection. Fix trust "
    "(Connections → CloudFormation stack FleetMarshal-MgmtRole, or IAM → Roles → "
    "Trust relationships), confirm the Role ARN, then retry."
)

ORG_API_DENIED = (
    "FleetMarshal assumed {role_arn} but AWS Organizations denied the call. "
    "The management role is missing Organizations read APIs "
    "(especially organizations:ListAccountsForParent, used to build the OU tree). "
    "Update CloudFormation stack FleetMarshal-MgmtRole with the latest template "
    "from Connections (or add ListAccountsForParent to the role policy), then retry."
)


def _response(status_code, body):
    return {
        "statusCode": status_code,
        "headers": CORS_HEADERS,
        "body": json.dumps(body, default=decimal_default),
    }


def _is_assume_role_denied(code, message):
    combined = f"{code} {message}"
    return (
        code in ('AccessDenied', 'AccessDeniedException', 'UnauthorizedOperation')
        or 'AccessDenied' in combined
        or 'not authorized' in combined
    ) and ('AssumeRole' in combined or 'sts:AssumeRole' in combined)


def _is_org_api_denied(code, message):
    """Organizations AccessDenied after a successful AssumeRole.

    Organizations returns a generic AccessDenied with:
    "You don't have permissions to access this resource."
    """
    if _is_assume_role_denied(code, message):
        return False
    combined = f"{code} {message}".lower()
    return (
        "don't have permissions to access this resource" in combined
        or "don't have permission to access this resource" in combined
        or "you don't have permissions" in combined
    )


def _org_fetch_error(exc, role_arn=None):
    """Map AWS/client failures to a user-facing status + body."""
    if isinstance(exc, ClientError):
        err = exc.response.get('Error') or {}
        code = err.get('Code', '')
        aws_message = err.get('Message', str(exc))
        if _is_assume_role_denied(code, aws_message):
            return 403, {
                'error': ASSUME_ROLE_DENIED.format(role_arn=role_arn or 'unknown'),
                'code': code or 'AccessDenied',
                'awsMessage': aws_message,
            }
        if _is_org_api_denied(code, aws_message):
            return 403, {
                'error': ORG_API_DENIED.format(role_arn=role_arn or 'unknown'),
                'code': code or 'AccessDenied',
                'awsMessage': aws_message,
            }
        if code in ('NoSuchEntity', 'NoSuchEntityException'):
            return 404, {
                'error': (
                    f"The connection IAM role was not found ({role_arn or 'unknown'}). "
                    "Update the Role ARN on Connections, or recreate CloudFormation "
                    "stack FleetMarshal-MgmtRole in the management account."
                ),
                'code': code,
                'awsMessage': aws_message,
            }
        return 502, {
            'error': f"Failed to fetch organization details: {aws_message}",
            'code': code,
            'awsMessage': aws_message,
        }
    # Fallback when ClientError was stringified/wrapped upstream
    text = str(exc)
    if _is_assume_role_denied('', text):
        return 403, {
            'error': ASSUME_ROLE_DENIED.format(role_arn=role_arn or 'unknown'),
            'code': 'AccessDenied',
            'awsMessage': text,
        }
    if _is_org_api_denied('AccessDenied', text):
        return 403, {
            'error': ORG_API_DENIED.format(role_arn=role_arn or 'unknown'),
            'code': 'AccessDenied',
            'awsMessage': text,
        }
    return 500, {'error': f"Failed to fetch organization details: {text}"}


def get_details(event, context):
    try:
        connection_id = event['pathParameters']['connectionId']

        # 1. Security Check
        user = get_user_tenant(event)

        # 2. Get Connection Info
        conn_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn = conn_table.get_item(Key={'id': connection_id}).get('Item')

        if not conn:
            return _response(404, {"error": "Connection not found"})

        if conn.get('tenantId') != user['tenantId']:
            return _response(403, {"error": "Unauthorized"})

        qs = event.get('queryStringParameters') or {}
        refresh = str(qs.get('refresh', '')).lower() in ('1', 'true', 'yes')
        # Live STS-per-account checks easily exceed API Gateway's ~29s limit.
        # Default off for interactive GETs; scans still populate reachability via cache.
        include_reachability = str(qs.get('includeReachability', '')).lower() in ('1', 'true', 'yes')

        # 3. Cache-first: return cached tree if available (unless refresh=true)
        cached_tree = conn.get('cachedOrgTree')
        if cached_tree and not refresh:
            cached_at = conn.get('cachedOrgTreeAt', 0)
            print(f"Returning cached org tree for {connection_id} (cached at {cached_at})")
            payload = {
                "organizationId": cached_tree.get('organizationId', 'unknown'),
                "structure": cached_tree.get('structure', []),
                "cachedAt": cached_at,
            }
            etag = etag_for({
                'tenantId': user['tenantId'],
                'connectionId': connection_id,
                'cachedAt': int(cached_at or 0),
            })
            return cacheable_json(event, payload, etag=etag)

        # 4. Cache miss — build live and cache the result
        print(f"Cache miss for {connection_id}, building org tree live...")
        mgmt_role_arn = conn.get('roleArn')
        mgmt_ext_id = conn.get('externalId')

        try:
            mgmt_session = assume_role(mgmt_role_arn, mgmt_ext_id)
            org_client = mgmt_session.client('organizations')
            mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']

            roots = org_client.list_roots()['Roots']
            structure = []

            for root in roots:
                root_node = {
                    "id": root['Id'],
                    "name": root['Name'],
                    "type": "ROOT",
                    "children": build_tree(
                        org_client,
                        root['Id'],
                        mgmt_session,
                        mgmt_account_id,
                        include_reachability=include_reachability,
                    )
                }
                structure.append(root_node)

            org_id = structure[0]['id'] if structure else 'unknown'
            tree_data = {"organizationId": org_id, "structure": structure}

            # Write to cache
            try:
                conn_table.update_item(
                    Key={'id': connection_id},
                    UpdateExpression="SET cachedOrgTree = :t, cachedOrgTreeAt = :ts",
                    ExpressionAttributeValues={
                        ':t': json.loads(json.dumps(tree_data, default=decimal_default)),
                        ':ts': int(time.time())
                    }
                )
            except Exception as cache_err:
                print(f"Failed to write org tree cache: {cache_err}")

            return cacheable_json(event, tree_data)

        except Exception as e:
            print(f"Error fetching org details: {e}")
            status, body = _org_fetch_error(e, mgmt_role_arn)
            return _response(status, body)

    except Exception as e:
        status, body = _org_fetch_error(e)
        return _response(status, body)


def build_and_cache_org_tree(connection_id, mgmt_session):
    """
    Build the full org tree and write it to cachedOrgTree on the connection item.
    Called by the scan worker after a successful scan.
    """
    try:
        org_client = mgmt_session.client('organizations')
        mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']

        roots = org_client.list_roots()['Roots']
        structure = []

        for root in roots:
            root_node = {
                "id": root['Id'],
                "name": root['Name'],
                "type": "ROOT",
                # Scans can afford per-account STS; interactive GETs cannot.
                "children": build_tree(
                    org_client, root['Id'], mgmt_session, mgmt_account_id, include_reachability=True
                )
            }
            structure.append(root_node)

        org_id = structure[0]['id'] if structure else 'unknown'
        tree_data = {"organizationId": org_id, "structure": structure}

        conn_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn_table.update_item(
            Key={'id': connection_id},
            UpdateExpression="SET cachedOrgTree = :t, cachedOrgTreeAt = :ts",
            ExpressionAttributeValues={
                ':t': json.loads(json.dumps(tree_data, default=decimal_default)),
                ':ts': int(time.time())
            }
        )
        print(f"Cached org tree for {connection_id} ({len(structure)} roots)")
    except Exception as e:
        print(f"Failed to build/cache org tree for {connection_id}: {e}")


def build_tree(org_client, parent_id, session, mgmt_account_id=None, include_reachability=False):
    nodes = []

    # 1. List OUs
    paginator = org_client.get_paginator('list_organizational_units_for_parent')
    for page in paginator.paginate(ParentId=parent_id):
        for ou in page['OrganizationalUnits']:
            node = {
                "id": ou['Id'],
                "name": ou['Name'],
                "type": "OU",
                "children": build_tree(
                    org_client, ou['Id'], session, mgmt_account_id, include_reachability
                )
            }
            nodes.append(node)

    # 2. List Accounts
    acc_paginator = org_client.get_paginator('list_accounts_for_parent')
    for page in acc_paginator.paginate(ParentId=parent_id):
        for acc in page['Accounts']:
            node = {
                "id": acc['Id'],
                "name": acc['Name'],
                "email": acc['Email'],
                "status": acc['Status'],
                "type": "ACCOUNT",
            }
            if include_reachability:
                node["reachable"] = check_reachability(acc['Id'], session, mgmt_account_id)
            nodes.append(node)

    return nodes


def check_reachability(account_id, management_session, mgmt_account_id=None):
    # Management account uses its own session — no SecurityRemediation role there
    if mgmt_account_id and account_id == mgmt_account_id:
        return True
    # Chain through management_session because Member Roles trust the
    # Management Account, not the Lambda's deployment account.
    try:
        role_arn = f"arn:aws:iam::{account_id}:role/FleetMarshal-SecurityRemediation"
        chained_assume_role(management_session, role_arn, session_name="ReachabilityCheck")
        return True
    except Exception as e:
        print(f"Reachability Check Failed for {account_id}: {e}")
        return False
