"""
State Snapshot System for FleetMarshal Demo Environment.

Captures pre-remediation AWS state so it can be reverted later.
Each snapshot records what was in place before remediation, what was
applied, and provides the data needed for Phase 3 revert handlers.
"""
import boto3
import os
import json
import time
from decimal import Decimal
from common.utils import get_user_tenant
from common.encoders import decimal_default
from common.audit import log_action

dynamodb = boto3.resource('dynamodb')
SNAPSHOTS_TABLE = os.environ.get('SNAPSHOTS_TABLE', 'fleetmarshal-remediation-snapshots-dev')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


# ---------------------------------------------------------------------------
#  Pre-State Capture — reads current AWS config for a setting/account
# ---------------------------------------------------------------------------

def capture_pre_state(target_session, setting_id, account_id, mgmt_session=None):
    """
    Reads current AWS state for a given setting and account.
    Returns a dict describing the pre-remediation configuration.
    
    Does NOT modify anything — purely read-only calls.
    """
    try:
        if setting_id == 'storage-1':
            return _capture_storage1(target_session, account_id, mgmt_session)
        elif setting_id == 'storage-2':
            return _capture_storage2(target_session)
        elif setting_id == 'storage-3':
            return _capture_storage3(target_session)
        elif setting_id == 'iam-1':
            return _capture_iam1(mgmt_session or target_session)
        elif setting_id == 'iam-5':
            return _capture_iam5(target_session)
        elif setting_id == 'iam-6':
            return _capture_iam6(target_session)
        elif setting_id == 'compute-1':
            return _capture_compute1(target_session)
        elif setting_id == 'logging-1':
            return _capture_logging1(target_session)
        elif setting_id == 'logging-2':
            return _capture_logging2(target_session)
        elif setting_id == 'logging-3':
            return _capture_logging3(target_session)
        elif setting_id == 'db-1':
            return _capture_db1(target_session)
        elif setting_id == 'monitor-1':
            return _capture_monitor1(target_session)
        elif setting_id == 'monitor-2':
            return _capture_monitor2(target_session)
        elif setting_id == 'monitor-3':
            return _capture_monitor3(target_session)
        elif setting_id == 'logging-4':
            return _capture_logging4(target_session)
        elif setting_id == 'org-1':
            return _capture_named_scp(mgmt_session or target_session, 'FleetMarshal-Restrict-Regions')
        elif setting_id == 'org-2':
            return _capture_named_scp(mgmt_session or target_session, 'FleetMarshal-Protect-Security-Services')
        elif setting_id == 'monitor-4':
            return _capture_monitor4(target_session)
        elif setting_id == 'storage-4':
            return _capture_storage4(target_session)
        elif setting_id == 'compute-2':
            return _capture_compute2(target_session)
        elif setting_id == 'account-1':
            return _capture_account1(target_session)
        elif setting_id == 'org-3':
            return _capture_org3(mgmt_session or target_session)
        elif setting_id == 'org-4':
            return _capture_named_scp(mgmt_session or target_session, 'FleetMarshal-Deny-IAM-User-Credentials')
        elif setting_id == 'bedrock-4':
            return _capture_bedrock4(mgmt_session or target_session)
        else:
            return {'error': f'Unknown setting: {setting_id}'}
    except Exception as e:
        return {'error': str(e), 'partial': True}


def _capture_storage1(session, account_id, mgmt_session=None):
    """Capture account-level S3 BPA settings + existing SCPs."""
    state = {'accountBPA': None, 'scpIds': []}
    
    # Account-level Block Public Access
    try:
        s3control = session.client('s3control')
        resp = s3control.get_public_access_block(AccountId=account_id)
        state['accountBPA'] = resp.get('PublicAccessBlockConfiguration', {})
    except session.client('s3control').exceptions.NoSuchPublicAccessBlockConfiguration:
        state['accountBPA'] = None
    except Exception:
        state['accountBPA'] = None
    
    # Existing SCPs (from management session)
    if mgmt_session:
        try:
            orgs = mgmt_session.client('organizations')
            roots = orgs.list_roots()['Roots']
            if roots:
                root_id = roots[0]['Id']
                paginator = orgs.get_paginator('list_policies_for_target')
                for page in paginator.paginate(TargetId=root_id, Filter='SERVICE_CONTROL_POLICY'):
                    for policy in page['Policies']:
                        if 'FleetMarshal' in policy.get('Name', ''):
                            state['scpIds'].append({
                                'id': policy['Id'],
                                'name': policy['Name']
                            })
        except Exception:
            pass
    
    return state


def _capture_storage2(session):
    """Capture per-bucket encryption config."""
    s3 = session.client('s3')
    buckets = []
    try:
        for bucket in s3.list_buckets().get('Buckets', []):
            name = bucket['Name']
            try:
                enc = s3.get_bucket_encryption(Bucket=name)
                rules = enc.get('ServerSideEncryptionConfiguration', {}).get('Rules', [])
                buckets.append({'name': name, 'encryption': rules})
            except s3.exceptions.ClientError:
                buckets.append({'name': name, 'encryption': None})
    except Exception:
        pass
    return {'buckets': buckets}


def _capture_storage3(session):
    """Capture EBS encryption-by-default per region."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        for region in get_all_regions(session):
            try:
                ec2 = session.client('ec2', region_name=region)
                resp = ec2.get_ebs_encryption_by_default()
                regions.append({
                    'region': region,
                    'enabled': resp.get('EbsEncryptionByDefault', False)
                })
            except Exception:
                regions.append({'region': region, 'enabled': None})
    except Exception:
        pass
    return {'regions': regions}


def _capture_iam1(mgmt_session):
    """Capture SCPs attached to org root."""
    scps = []
    try:
        orgs = mgmt_session.client('organizations')
        roots = orgs.list_roots()['Roots']
        if roots:
            root_id = roots[0]['Id']
            paginator = orgs.get_paginator('list_policies_for_target')
            for page in paginator.paginate(TargetId=root_id, Filter='SERVICE_CONTROL_POLICY'):
                for policy in page['Policies']:
                    scps.append({
                        'id': policy['Id'],
                        'name': policy['Name'],
                        'isFleetMarshal': 'FleetMarshal' in policy.get('Name', '')
                    })
    except Exception:
        pass
    return {'existingScps': scps}


def _capture_iam5(session):
    """Capture current password policy."""
    try:
        iam = session.client('iam')
        policy = iam.get_account_password_policy()['PasswordPolicy']
        return {'passwordPolicy': policy}
    except Exception:
        return {'passwordPolicy': None}




def _capture_iam6(session):
    """Capture STS global endpoint token version."""
    try:
        iam = session.client('iam')
        summary = iam.get_account_summary().get('SummaryMap', {})
        return {'globalEndpointTokenVersion': summary.get('GlobalEndpointTokenVersion')}
    except Exception:
        return {'globalEndpointTokenVersion': None}


def _capture_compute1(session):
    """Capture IMDS account defaults and instance HttpTokens per region."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        for region in get_all_regions(session):
            entry = {'region': region, 'accountHttpTokens': None, 'instances': []}
            try:
                ec2 = session.client('ec2', region_name=region)
                defaults = ec2.get_instance_metadata_defaults().get('AccountLevel', {})
                entry['accountHttpTokens'] = defaults.get('HttpTokens')
                paginator = ec2.get_paginator('describe_instances')
                for page in paginator.paginate(
                    Filters=[{'Name': 'instance-state-name', 'Values': ['pending', 'running', 'stopping', 'stopped']}]
                ):
                    for reservation in page.get('Reservations', []):
                        for inst in reservation.get('Instances', []):
                            opts = inst.get('MetadataOptions') or {}
                            entry['instances'].append({
                                'id': inst['InstanceId'],
                                'httpTokens': opts.get('HttpTokens'),
                            })
            except Exception:
                pass
            regions.append(entry)
    except Exception:
        pass
    return {'regions': regions}

def _capture_logging1(session):
    """Capture CloudTrail trail configs."""
    trails = []
    try:
        ct = session.client('cloudtrail')
        for trail in ct.describe_trails().get('trailList', []):
            try:
                status = ct.get_trail_status(Name=trail['TrailARN'])
                trails.append({
                    'name': trail.get('Name'),
                    'arn': trail.get('TrailARN'),
                    'isMultiRegion': trail.get('IsMultiRegionTrail', False),
                    'isLogging': status.get('IsLogging', False),
                    'homeRegion': trail.get('HomeRegion'),
                })
            except Exception:
                trails.append({
                    'name': trail.get('Name'),
                    'arn': trail.get('TrailARN'),
                    'isMultiRegion': trail.get('IsMultiRegionTrail', False),
                })
    except Exception:
        pass
    return {'trails': trails}


def _capture_logging2(session):
    """Capture log file validation status per trail."""
    trails = []
    try:
        ct = session.client('cloudtrail')
        for trail in ct.describe_trails().get('trailList', []):
            trails.append({
                'name': trail.get('Name'),
                'arn': trail.get('TrailARN'),
                'logFileValidation': trail.get('LogFileValidationEnabled', False),
            })
    except Exception:
        pass
    return {'trails': trails}


def _capture_logging3(session):
    """Capture S3 access logging config on CloudTrail buckets."""
    buckets = []
    try:
        ct = session.client('cloudtrail')
        s3 = session.client('s3')
        seen = set()
        for trail in ct.describe_trails().get('trailList', []):
            bucket_name = trail.get('S3BucketName')
            if bucket_name and bucket_name not in seen:
                seen.add(bucket_name)
                try:
                    logging_config = s3.get_bucket_logging(Bucket=bucket_name)
                    status = logging_config.get('LoggingEnabled')
                    buckets.append({
                        'name': bucket_name,
                        'logging': status,  # None if not enabled
                    })
                except Exception:
                    buckets.append({'name': bucket_name, 'logging': None})
    except Exception:
        pass
    return {'buckets': buckets}


def _capture_db1(session):
    """Capture DynamoDB PITR status per table."""
    tables = []
    try:
        ddb = session.client('dynamodb')
        paginator = ddb.get_paginator('list_tables')
        for page in paginator.paginate():
            for table_name in page.get('TableNames', []):
                try:
                    resp = ddb.describe_continuous_backups(TableName=table_name)
                    pitr = resp.get('ContinuousBackupsDescription', {}).get(
                        'PointInTimeRecoveryDescription', {}
                    )
                    tables.append({
                        'name': table_name,
                        'pitrEnabled': pitr.get('PointInTimeRecoveryStatus') == 'ENABLED',
                    })
                except Exception:
                    tables.append({'name': table_name, 'pitrEnabled': None})
    except Exception:
        pass
    return {'tables': tables}


def _capture_monitor1(session):
    """Capture existing metric filters and alarms for unauthorized API calls."""
    filters = []
    alarms = []
    try:
        cw_logs = session.client('logs')
        cw = session.client('cloudwatch')
        
        # Check for FleetMarshal-created resources
        try:
            resp = cw_logs.describe_metric_filters(
                logGroupName='aws-cloudtrail-logs',
                filterNamePrefix='FleetMarshal'
            )
            filters = [{'name': f['filterName'], 'pattern': f.get('filterPattern', '')}
                       for f in resp.get('metricFilters', [])]
        except Exception:
            pass
        
        try:
            resp = cw.describe_alarms(AlarmNamePrefix='FleetMarshal')
            alarms = [{'name': a['AlarmName']} for a in resp.get('MetricAlarms', [])]
        except Exception:
            pass
    except Exception:
        pass
    return {'filters': filters, 'alarms': alarms}


def _capture_monitor2(session):
    """Capture GuardDuty detector presence/status per region."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        region_list = get_all_regions(session)
    except Exception:
        region_list = ['us-east-1']
    for region in region_list:
        entry = {'region': region, 'detectors': []}
        try:
            gd = session.client('guardduty', region_name=region)
            for det_id in gd.list_detectors().get('DetectorIds', []):
                try:
                    det = gd.get_detector(DetectorId=det_id)
                    entry['detectors'].append({
                        'id': det_id,
                        'status': det.get('Status'),
                    })
                except Exception:
                    entry['detectors'].append({'id': det_id, 'status': None})
        except Exception:
            pass
        regions.append(entry)
    return {'regions': regions}


def _capture_monitor3(session):
    """Capture Security Hub enablement and CIS standard subscriptions per region."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        region_list = get_all_regions(session)
    except Exception:
        region_list = ['us-east-1']
    for region in region_list:
        entry = {'region': region, 'hubEnabled': False, 'standards': []}
        try:
            sh = session.client('securityhub', region_name=region)
            try:
                sh.describe_hub()
                entry['hubEnabled'] = True
            except Exception:
                entry['hubEnabled'] = False
                regions.append(entry)
                continue
            for sub in sh.get_enabled_standards().get('StandardsSubscriptions', []):
                entry['standards'].append({
                    'arn': sub.get('StandardsArn'),
                    'subscriptionArn': sub.get('StandardsSubscriptionArn'),
                    'status': sub.get('StandardsStatus'),
                })
        except Exception:
            pass
        regions.append(entry)
    return {'regions': regions}


def _capture_logging4(session):
    """Capture Config recorder and delivery channel state per region."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        region_list = get_all_regions(session)
    except Exception:
        region_list = ['us-east-1']
    for region in region_list:
        entry = {'region': region, 'recorders': [], 'channels': []}
        try:
            cfg = session.client('config', region_name=region)
            statuses = {
                s['name']: s
                for s in cfg.describe_configuration_recorder_status().get('ConfigurationRecordersStatus', [])
            }
            for rec in cfg.describe_configuration_recorders().get('ConfigurationRecorders', []):
                name = rec.get('name')
                entry['recorders'].append({
                    'name': name,
                    'roleARN': rec.get('roleARN'),
                    'recording': bool(statuses.get(name, {}).get('recording')),
                })
            for ch in cfg.describe_delivery_channels().get('DeliveryChannels', []):
                entry['channels'].append({
                    'name': ch.get('name'),
                    's3BucketName': ch.get('s3BucketName'),
                })
        except Exception:
            pass
        regions.append(entry)
    return {'regions': regions}


def _capture_named_scp(mgmt_session, scp_name):
    """Capture whether a named SCP is attached to the organization root."""
    state = {'scpName': scp_name, 'wasAttached': False, 'policyId': None, 'existingScps': []}
    try:
        orgs = mgmt_session.client('organizations')
        roots = orgs.list_roots().get('Roots', [])
        if not roots:
            return state
        root_id = roots[0]['Id']
        paginator = orgs.get_paginator('list_policies_for_target')
        for page in paginator.paginate(TargetId=root_id, Filter='SERVICE_CONTROL_POLICY'):
            for policy in page['Policies']:
                item = {
                    'id': policy['Id'],
                    'name': policy['Name'],
                    'isFleetMarshal': 'FleetMarshal' in policy.get('Name', ''),
                }
                state['existingScps'].append(item)
                if policy.get('Name') == scp_name:
                    state['wasAttached'] = True
                    state['policyId'] = policy['Id']
    except Exception:
        pass
    return state


def _capture_monitor4(session):
    """Capture Access Analyzer presence per region."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        region_list = get_all_regions(session)
    except Exception:
        region_list = ['us-east-1']
    for region in region_list:
        entry = {'region': region, 'analyzers': []}
        try:
            aa = session.client('accessanalyzer', region_name=region)
            for a in aa.list_analyzers().get('analyzers', []):
                entry['analyzers'].append({
                    'name': a.get('name'),
                    'arn': a.get('arn'),
                    'status': a.get('status'),
                    'type': a.get('type'),
                })
        except Exception:
            pass
        regions.append(entry)
    return {'regions': regions}


def _capture_storage4(session):
    """Capture AMI / snapshot block-public-access state per region."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        region_list = get_all_regions(session)
    except Exception:
        region_list = ['us-east-1']
    for region in region_list:
        entry = {'region': region, 'imageBlockState': None, 'snapshotBlockState': None}
        try:
            ec2 = session.client('ec2', region_name=region)
            try:
                entry['imageBlockState'] = ec2.get_image_block_public_access_state().get('ImageBlockPublicAccessState')
            except Exception:
                pass
            try:
                entry['snapshotBlockState'] = ec2.get_snapshot_block_public_access_state().get('State')
            except Exception:
                pass
        except Exception:
            pass
        regions.append(entry)
    return {'regions': regions}


def _capture_compute2(session):
    """Capture IMDS hop-limit defaults and per-instance hop limits."""
    from common.aws_lib import get_all_regions
    regions = []
    try:
        region_list = get_all_regions(session)
    except Exception:
        region_list = ['us-east-1']
    for region in region_list:
        entry = {'region': region, 'accountHopLimit': None, 'instances': []}
        try:
            ec2 = session.client('ec2', region_name=region)
            try:
                defaults = ec2.get_instance_metadata_defaults().get('AccountLevel', {})
                entry['accountHopLimit'] = defaults.get('HttpPutResponseHopLimit')
            except Exception:
                pass
            paginator = ec2.get_paginator('describe_instances')
            for page in paginator.paginate(
                Filters=[{'Name': 'instance-state-name', 'Values': ['pending', 'running', 'stopping', 'stopped']}]
            ):
                for reservation in page.get('Reservations', []):
                    for inst in reservation.get('Instances', []):
                        opts = inst.get('MetadataOptions') or {}
                        entry['instances'].append({
                            'id': inst['InstanceId'],
                            'hopLimit': opts.get('HttpPutResponseHopLimit'),
                        })
        except Exception:
            pass
        regions.append(entry)
    return {'regions': regions}


def _capture_account1(session):
    """Capture SECURITY alternate contact."""
    state = {'contact': None, 'existed': False}
    try:
        acct = session.client('account')
        contact = acct.get_alternate_contact(AlternateContactType='SECURITY').get('AlternateContact', {})
        state['contact'] = {
            'name': contact.get('Name'),
            'email': contact.get('EmailAddress'),
            'title': contact.get('Title'),
            'phone': contact.get('PhoneNumber'),
        }
        state['existed'] = bool(contact.get('EmailAddress'))
    except Exception:
        state['existed'] = False
    return state


def _capture_org3(mgmt_session):
    """Capture Organizations TAG_POLICY enablement and FleetMarshal mandatory tag policy."""
    state = {
        'typeEnabled': False,
        'policyName': 'FleetMarshal-Mandatory-Cost-Tags',
        'wasAttached': False,
        'policyId': None,
        'attachedPolicies': [],
    }
    try:
        org = mgmt_session.client('organizations')
        roots = org.list_roots().get('Roots', [])
        if not roots:
            return state
        root_id = roots[0]['Id']
        for p_type in roots[0].get('PolicyTypes', []):
            if p_type.get('Type') == 'TAG_POLICY' and p_type.get('Status') == 'ENABLED':
                state['typeEnabled'] = True
                break
        attached = org.list_policies_for_target(TargetId=root_id, Filter='TAG_POLICY').get('Policies', [])
        for p in attached:
            item = {'id': p['Id'], 'name': p['Name']}
            state['attachedPolicies'].append(item)
            if p.get('Name') == state['policyName']:
                state['wasAttached'] = True
                state['policyId'] = p['Id']
    except Exception:
        pass
    return state


def _capture_bedrock4(mgmt_session):
    """Capture AWS Organizations AI Services Opt-out Policy state."""
    state = {'typeEnabled': False, 'attachedPolicies': []}
    try:
        org = mgmt_session.client('organizations')
        roots = org.list_roots().get('Roots', [])
        if roots:
            root_id = roots[0]['Id']
            # Check if policy type is enabled
            for p_type in roots[0].get('PolicyTypes', []):
                if p_type.get('Type') == 'AISERVICES_OPT_OUT_POLICY' and p_type.get('Status') == 'ENABLED':
                    state['typeEnabled'] = True
                    break
            
            # List attached policies of this type
            attached = org.list_policies_for_target(TargetId=root_id, Filter='AISERVICES_OPT_OUT_POLICY').get('Policies', [])
            for p in attached:
                try:
                    p_desc = org.describe_policy(PolicyId=p['Id']).get('Policy', {})
                    state['attachedPolicies'].append({
                        'id': p['Id'],
                        'name': p['Name'],
                        'content': p_desc.get('Content', '')
                    })
                except Exception:
                    pass
    except Exception:
        pass
    return state


# ---------------------------------------------------------------------------
#  Snapshot Persistence — DynamoDB table operations
# ---------------------------------------------------------------------------

def save_snapshot(connection_id, setting_id, account_id, pre_state):
    """
    Saves a pre-state snapshot to DynamoDB.
    Returns the sort key (settingId#accountId#timestamp) for later updates.
    """
    table = dynamodb.Table(SNAPSHOTS_TABLE)
    ts = str(int(time.time() * 1000))  # millisecond precision
    sk = f"{setting_id}#{account_id}#{ts}"
    
    # Convert to DynamoDB-safe types (no floats)
    item = {
        'connectionId': connection_id,
        'sk': sk,
        'settingId': setting_id,
        'accountId': account_id,
        'preState': json.loads(json.dumps(pre_state, default=decimal_default)),
        'postState': {},
        'status': 'captured',
        'capturedAt': ts,
        'ttl': int(time.time()) + (30 * 24 * 3600),  # 30-day expiry
    }
    table.put_item(Item=item)
    return sk


def mark_snapshot_applied(connection_id, sk, post_state=None):
    """Updates a snapshot's status to 'applied' and optionally stores post-state."""
    table = dynamodb.Table(SNAPSHOTS_TABLE)
    update_expr = "SET #st = :status, appliedAt = :ts"
    expr_values = {
        ':status': 'applied',
        ':ts': str(int(time.time() * 1000)),
    }
    expr_names = {'#st': 'status'}
    
    if post_state:
        update_expr += ", postState = :post"
        expr_values[':post'] = json.loads(json.dumps(post_state, default=decimal_default))
    
    table.update_item(
        Key={'connectionId': connection_id, 'sk': sk},
        UpdateExpression=update_expr,
        ExpressionAttributeValues=expr_values,
        ExpressionAttributeNames=expr_names,
    )


def mark_snapshot_reverted(connection_id, sk):
    """Updates a snapshot's status to 'reverted'."""
    table = dynamodb.Table(SNAPSHOTS_TABLE)
    table.update_item(
        Key={'connectionId': connection_id, 'sk': sk},
        UpdateExpression="SET #st = :status, revertedAt = :ts",
        ExpressionAttributeValues={
            ':status': 'reverted',
            ':ts': str(int(time.time() * 1000)),
        },
        ExpressionAttributeNames={'#st': 'status'},
    )


def list_snapshots(connection_id, setting_id=None):
    """
    Returns all snapshots for a connection, optionally filtered by setting.
    Ordered by sort key (most recent last).
    """
    table = dynamodb.Table(SNAPSHOTS_TABLE)
    
    if setting_id:
        resp = table.query(
            KeyConditionExpression='connectionId = :cid AND begins_with(sk, :prefix)',
            ExpressionAttributeValues={
                ':cid': connection_id,
                ':prefix': f'{setting_id}#',
            }
        )
    else:
        resp = table.query(
            KeyConditionExpression='connectionId = :cid',
            ExpressionAttributeValues={':cid': connection_id}
        )
    
    return resp.get('Items', [])


# ---------------------------------------------------------------------------
#  API Handler — GET /snapshots/{connectionId}
# ---------------------------------------------------------------------------

def list_snapshots_handler(event, context):
    """
    HTTP handler: GET /snapshots/{connectionId}?settingId=xxx
    Returns all remediation snapshots for a connection.
    """
    try:
        user = get_user_tenant(event)
        connection_id = event.get('pathParameters', {}).get('connectionId')
        
        if not connection_id:
            return {
                'statusCode': 400,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Missing connectionId'})
            }
        
        # Verify connection belongs to user's tenant
        conn_table = dynamodb.Table(CONNECTIONS_TABLE)
        conn = conn_table.get_item(Key={'id': connection_id}).get('Item')
        if not conn or conn.get('tenantId') != user['tenantId']:
            return {
                'statusCode': 404,
                'headers': CORS_HEADERS,
                'body': json.dumps({'error': 'Connection not found'})
            }
        
        setting_filter = (event.get('queryStringParameters') or {}).get('settingId')
        snapshots = list_snapshots(connection_id, setting_id=setting_filter)
        
        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'connectionId': connection_id,
                'snapshots': snapshots,
                'count': len(snapshots),
            }, default=decimal_default)
        }
    
    except Exception as e:
        return {
            'statusCode': 500,
            'headers': CORS_HEADERS,
            'body': json.dumps({'error': str(e)})
        }
