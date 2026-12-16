"""
Nightly Demo Reset — Scheduled Lambda

Runs every night to reset the demo environment by directly making
AWS API calls to break security settings, then running a scan.

This ensures the demo always starts the day with settings to fix.
"""
import json
import time
import os
import boto3
from common.aws_lib import get_all_accounts
from common.encoders import decimal_default

dynamodb = boto3.resource('dynamodb')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')

# Settings we intentionally break for demo
DEMO_SETTINGS = ['storage-1', 'storage-3', 'iam-5', 'logging-2', 'db-1']

lambda_client = boto3.client('lambda')


def _get_function_name(base_name):
    """Derive the full function name from our own Lambda name."""
    own_name = os.environ.get('AWS_LAMBDA_FUNCTION_NAME', 'fleetmarshal-dev-resetDemo')
    parts = own_name.rsplit('-', 1)
    prefix = parts[0] if len(parts) > 1 else 'fleetmarshal-dev'
    return f'{prefix}-{base_name}'


def _find_demo_connections():
    """Find connections explicitly tagged isDemo.

    A name that contains "demo" is not enough. That match used to reset
    customer accounts whose display name happened to include the word.
    """
    table = dynamodb.Table(CONNECTIONS_TABLE)
    resp = table.scan()
    return [c for c in resp.get('Items', []) if c.get('isDemo') is True]


def _assume_mgmt_role(role_arn, external_id=None):
    """Assume the management account role.

    FleetMarshalRole's trust policy requires the connection's ExternalId.
    """
    sts = boto3.client('sts')
    params = {
        'RoleArn': role_arn,
        'RoleSessionName': 'DemoReset',
    }
    if external_id:
        params['ExternalId'] = external_id
    creds = sts.assume_role(**params)['Credentials']
    return boto3.Session(
        aws_access_key_id=creds['AccessKeyId'],
        aws_secret_access_key=creds['SecretAccessKey'],
        aws_session_token=creds['SessionToken'],
        region_name='us-east-1'
    )


def _assume_member_role(mgmt_session, account_id):
    """Assume the member account remediation role."""
    creds = mgmt_session.client('sts').assume_role(
        RoleArn=f'arn:aws:iam::{account_id}:role/FleetMarshal-SecurityRemediation',
        RoleSessionName='DemoReset'
    )['Credentials']
    return boto3.Session(
        aws_access_key_id=creds['AccessKeyId'],
        aws_secret_access_key=creds['SecretAccessKey'],
        aws_session_token=creds['SessionToken'],
        region_name='us-east-1'
    )


def _get_member_accounts(mgmt_session):
    """List active member accounts (excluding management).

    A demo connection that is not in an organization resets that one account.
    """
    mgmt_acct = mgmt_session.client('sts').get_caller_identity()['Account']
    accounts = [
        acc for acc in get_all_accounts(mgmt_session)
        if acc.get('Id') != mgmt_acct and acc.get('Status', 'ACTIVE') == 'ACTIVE'
    ]
    return accounts, mgmt_acct


# ---------------------------------------------------------------------------
#  Direct AWS API calls to break settings
# ---------------------------------------------------------------------------

def break_storage1(session, account_id):
    """Disable S3 Block Public Access at account level."""
    try:
        s3c = session.client('s3control', region_name='us-east-1')
        s3c.put_public_access_block(
            AccountId=account_id,
            PublicAccessBlockConfiguration={
                'BlockPublicAcls': False,
                'IgnorePublicAcls': False,
                'BlockPublicPolicy': False,
                'RestrictPublicBuckets': False
            }
        )
        return True, 'Disabled S3 BPA'
    except Exception as e:
        return False, str(e)


def break_storage3(session, account_id):
    """Disable EBS encryption-by-default in us-east-1."""
    try:
        ec2 = session.client('ec2', region_name='us-east-1')
        ec2.disable_ebs_encryption_by_default()
        return True, 'Disabled EBS encryption'
    except Exception as e:
        return False, str(e)


def break_iam5(session, account_id):
    """Delete the account password policy."""
    try:
        iam = session.client('iam')
        iam.delete_account_password_policy()
        return True, 'Deleted password policy'
    except Exception as e:
        if 'NoSuchEntity' in str(e):
            return True, 'Already no password policy'
        return False, str(e)


def break_logging2(session, account_id):
    """Disable CloudTrail log file validation on all trails."""
    try:
        ct = session.client('cloudtrail')
        trails = ct.describe_trails().get('trailList', [])
        disabled = 0
        for trail in trails:
            if trail.get('LogFileValidationEnabled'):
                ct.update_trail(
                    Name=trail['TrailARN'],
                    EnableLogFileValidation=False
                )
                disabled += 1
        return True, f'Disabled validation on {disabled} trail(s)'
    except Exception as e:
        return False, str(e)


def break_db1(session, account_id):
    """Disable DynamoDB PITR on all tables."""
    try:
        ddb_client = session.client('dynamodb')
        tables = ddb_client.list_tables().get('TableNames', [])
        disabled = 0
        for table_name in tables:
            try:
                ddb_client.update_continuous_backups(
                    TableName=table_name,
                    PointInTimeRecoverySpecification={'PointInTimeRecoveryEnabled': False}
                )
                disabled += 1
            except Exception:
                pass
        return True, f'Disabled PITR on {disabled} table(s)'
    except Exception as e:
        return False, str(e)


BREAK_FUNCTIONS = {
    'storage-1': break_storage1,
    'storage-3': break_storage3,
    'iam-5': break_iam5,
    'logging-2': break_logging2,
    'db-1': break_db1,
}


def handler(event, context):
    """
    Scheduled handler: resets demo environments nightly.
    Directly calls AWS APIs to break settings, then triggers a scan.
    """
    print('[DEMO RESET] Starting nightly demo reset...')

    demo_connections = _find_demo_connections()
    if not demo_connections:
        print('[DEMO RESET] No demo connections found. Skipping.')
        return {'statusCode': 200, 'body': 'No demo connections found'}

    results = []

    for conn in demo_connections:
        connection_id = conn['id']
        conn_name = conn.get('name', connection_id)
        role_arn = conn.get('roleArn')
        tenant_id = conn.get('tenantId')

        print(f'\n[DEMO RESET] Processing: {conn_name} ({connection_id})')

        if not role_arn:
            print(f'  No roleArn — skipping.')
            continue

        try:
            mgmt_session = _assume_mgmt_role(role_arn, conn.get('externalId'))
            members, mgmt_acct = _get_member_accounts(mgmt_session)
        except Exception as e:
            print(f'  Failed to assume mgmt role: {e}')
            continue

        all_accounts = members + [{'Id': mgmt_acct, 'Name': 'Management'}]
        broken = 0

        for acc in all_accounts:
            aid = acc['Id']
            aname = acc.get('Name', aid)
            print(f'\n  --- {aname} ({aid}) ---')

            if aid == mgmt_acct:
                session = mgmt_session
            else:
                try:
                    session = _assume_member_role(mgmt_session, aid)
                except Exception as e:
                    print(f'    Cannot assume role: {e}')
                    continue

            for sid in DEMO_SETTINGS:
                fn = BREAK_FUNCTIONS.get(sid)
                if fn:
                    ok, msg = fn(session, aid)
                    icon = '✓' if ok else '✗'
                    print(f'    {icon} [{sid}] {msg}')
                    if ok:
                        broken += 1

        print(f'\n  Broken {broken} settings across {len(all_accounts)} accounts')

        # Clear existing snapshots so they don't interfere with future fix→revert
        try:
            snap_table = dynamodb.Table(
                os.environ.get('SNAPSHOTS_TABLE', 'fleetmarshal-remediation-snapshots-dev')
            )
            snap_resp = snap_table.query(
                KeyConditionExpression='connectionId = :cid',
                ExpressionAttributeValues={':cid': connection_id}
            )
            with snap_table.batch_writer() as batch:
                for item in snap_resp.get('Items', []):
                    batch.delete_item(Key={
                        'connectionId': item['connectionId'],
                        'sk': item['sk']
                    })
            print(f'  Cleared {len(snap_resp.get("Items", []))} old snapshots')
        except Exception as e:
            print(f'  Snapshot cleanup warning: {e}')

        # Trigger a scan to update compliance score
        try:
            # Find admin user for this tenant
            users_table = dynamodb.Table(
                os.environ.get('USERS_TABLE', 'fleetmarshal-users-dev')
            )
            users_resp = users_table.scan()
            admin_email = None
            for user in users_resp.get('Items', []):
                if user.get('tenantId') == tenant_id and user.get('role') == 'Admin':
                    admin_email = user['email']
                    break

            if admin_email:
                scan_fn = _get_function_name('scanOrganization')
                lambda_client.invoke(
                    FunctionName=scan_fn,
                    InvocationType='Event',  # async
                    Payload=json.dumps({
                        'requestContext': {
                            'authorizer': {'claims': {'email': admin_email}}
                        },
                        'pathParameters': {'connectionId': connection_id},
                        'body': json.dumps({'connectionId': connection_id}),
                    }),
                )
                print(f'  Scan triggered (async)')
        except Exception as e:
            print(f'  Scan trigger warning: {e}')

        results.append({'connection': conn_name, 'broken': broken})

    print(f'\n[DEMO RESET] Complete. {len(results)} connection(s) reset.')
    return {
        'statusCode': 200,
        'body': json.dumps({'results': results}, default=decimal_default),
    }
