import boto3
import json
from botocore.exceptions import ClientError

def assume_role(role_arn, external_id=None, session_name="FleetMarshalScan"):
    """
    Assumes an IAM role and returns a boto3 Session.
    Uses the Lambda's own identity (default boto3 credentials).
    """
    sts_client = boto3.client('sts')
    params = {
        'RoleArn': role_arn,
        'RoleSessionName': session_name
    }
    if external_id:
        params['ExternalId'] = external_id
        
    assumed_role_object = sts_client.assume_role(**params)
    credentials = assumed_role_object['Credentials']
    
    return boto3.Session(
        aws_access_key_id=credentials['AccessKeyId'],
        aws_secret_access_key=credentials['SecretAccessKey'],
        aws_session_token=credentials['SessionToken']
    )

def chained_assume_role(source_session, role_arn, session_name="FleetMarshalChained"):
    """
    Assumes an IAM role using a SOURCE session's credentials (chained assumption).
    
    Use this when the target role trusts the source role, NOT the
    Lambda's own account. E.g. Lambda → FleetMarshalRole in the org
    management account → member role (trusts that FleetMarshalRole).
    """
    sts_client = source_session.client('sts')
    assumed_role_object = sts_client.assume_role(
        RoleArn=role_arn,
        RoleSessionName=session_name
    )
    credentials = assumed_role_object['Credentials']
    
    return boto3.Session(
        aws_access_key_id=credentials['AccessKeyId'],
        aws_secret_access_key=credentials['SecretAccessKey'],
        aws_session_token=credentials['SessionToken']
    )

def _organizations_not_in_use(error):
    return error.response.get('Error', {}).get('Code') == 'AWSOrganizationsNotInUseException'


def standalone_account(session):
    """The caller account, for a role that is not a member of an organization."""
    identity = session.client('sts').get_caller_identity()
    account_id = identity['Account']
    return {
        'Id': account_id,
        'Arn': identity.get('Arn', ''),
        'Name': account_id,
        'Email': '',
        'Status': 'ACTIVE',
        'Standalone': True,
    }


def get_all_accounts(org_session):
    """
    Lists all ACTIVE accounts in the AWS Organization.

    An account that is not in an organization is returned as the only account.
    AccessDenied and other Organizations errors still raise.
    """
    org_client = org_session.client('organizations')
    accounts = []
    try:
        paginator = org_client.get_paginator('list_accounts')
        for page in paginator.paginate():
            for acc in page['Accounts']:
                if acc['Status'] == 'ACTIVE':
                    accounts.append(acc)
    except ClientError as exc:
        if not _organizations_not_in_use(exc):
            raise
        return [standalone_account(org_session)]
    return accounts

def check_s3_public_access(session):
    """
    Checks all buckets in the session for Public Access Block configuration.
    Returns a list of bucket ARNs that do NOT have full restriction enabled.
    """
    s3 = session.client('s3')
    public_buckets = []
    try:
        response = s3.list_buckets()
        for bucket in response.get('Buckets', []):
            b_name = bucket['Name']
            try:
                # Check Public Access Block
                pab = s3.get_public_access_block(Bucket=b_name)
                conf = pab.get('PublicAccessBlockConfiguration', {})
                if not (conf.get('BlockPublicAcls') and conf.get('IgnorePublicAcls') and 
                        conf.get('BlockPublicPolicy') and conf.get('RestrictPublicBuckets')):
                    public_buckets.append(f"arn:aws:s3:::{b_name} (Public Access Block not fully enabled)")
            except s3.exceptions.ClientError as e:
                # If 404, it might mean no config exists (default is NOT blocked), or permission denied
                error_code = e.response['Error']['Code']
                if error_code == 'NoSuchPublicAccessBlockConfiguration':
                     public_buckets.append(f"arn:aws:s3:::{b_name} (No Public Access Block found)")
    except Exception as e:
        print(f"Error checking S3 in account: {e}")
        
    return public_buckets

def block_s3_public_access(session):
    """
    Applies Block Public Access configuration to ALL buckets in the session.
    """
    s3 = session.client('s3')
    applied_count = 0
    try:
        response = s3.list_buckets()
        for bucket in response.get('Buckets', []):
            b_name = bucket['Name']
            try:
                # Apply Block Public Access
                s3.put_public_access_block(
                    Bucket=b_name,
                    PublicAccessBlockConfiguration={
                        'BlockPublicAcls': True,
                        'IgnorePublicAcls': True,
                        'BlockPublicPolicy': True,
                        'RestrictPublicBuckets': True
                    }
                )
                applied_count += 1
            except Exception as e:
                print(f"Failed to block public access for {b_name}: {e}")
                # We optionally re-raise or just return incomplete count
                # For bucket level, it's better to try others, so we print and continue.
                pass
    except Exception as e:
        print(f"Error checking S3 in account: {e}")
        raise e # Re-raise at account level failure
        
    return applied_count

def block_account_public_access(session, account_id):
    """
    Applies Block Public Access configuration at the ACCOUNT level using s3control.
    """
    # s3control requires account ID in calls and 'us-east-1' is standard global endpoint behavior
    s3control = session.client('s3control', region_name='us-east-1')
    # s3control requires account ID in calls and 'us-east-1' is standard global endpoint behavior
    s3control = session.client('s3control', region_name='us-east-1')
    
    # We allow exception to propagate to the caller (remediation.py) for better logging
    s3control.put_public_access_block(
        AccountId=account_id,
        PublicAccessBlockConfiguration={
            'BlockPublicAcls': True,
            'IgnorePublicAcls': True,
            'BlockPublicPolicy': True,
            'RestrictPublicBuckets': True
        }
    )
    return True

def ensure_scp_exists(session, name, content, description="Created by FleetMarshal"):
    """
    Ensures an SCP with the given name and content exists. Returns the Policy ID.
    """
    org = session.client('organizations')
    
    # 1. Check if it exists
    paginator = org.get_paginator('list_policies')
    for page in paginator.paginate(Filter='SERVICE_CONTROL_POLICY'):
        for policy in page['Policies']:
            if policy['Name'] == name:
                # Update existing policy content
                try:
                    org.update_policy(
                        PolicyId=policy['Id'],
                        Content=json.dumps(content)
                    )
                    return policy['Id']
                except Exception as e:
                    print(f"Failed to update SCP {name}: {e}")
                    raise e
                
    # 2. Create if not found
    try:
        response = org.create_policy(
            Content=json.dumps(content),
            Description=description,
            Name=name,
            Type='SERVICE_CONTROL_POLICY'
        )
        return response['Policy']['PolicySummary']['Id']
    except Exception as e:
        print(f"Failed to create SCP {name}: {e}")
        raise e

def attach_scp_to_root(session, policy_id):
    """
    Attaches the specified SCP to the Organization Root. 
    Ensures SERVICE_CONTROL_POLICY type is enabled.
    """
    org = session.client('organizations')
    
    try:
        # 1. Get Root
        roots = org.list_roots()
        root_id = roots['Roots'][0]['Id'] # Assume single root
        
        # 2. Enable SCP policy type if not enabled
        try:
            org.enable_policy_type(RootId=root_id, PolicyType='SERVICE_CONTROL_POLICY')
        except org.exceptions.PolicyTypeAlreadyEnabledException:
            pass
            
        # 3. Attach Policy
        try:
            org.attach_policy(PolicyId=policy_id, TargetId=root_id)
            print(f"Attached SCP {policy_id} to Root {root_id}")
        except org.exceptions.DuplicatePolicyAttachmentException:
            print(f"SCP {policy_id} already attached to Root {root_id}")
            
        return True
    except Exception as e:
        print(f"Failed to verify/attach SCP to root: {e}")
        return False

def get_all_regions(session):
    """
    Returns a list of all enabled regions for the account.
    """
    ec2 = session.client('ec2', region_name='us-east-1')
    try:
        response = ec2.describe_regions(AllRegions=False)
        return [r['RegionName'] for r in response['Regions']]
    except Exception as e:
        print(f"Failed to list regions: {e}")
        return ['us-east-1'] # Fallback

def enable_ebs_encryption_in_region(session, region):
    """
    Enables EBS Encryption by Default in the specified region.
    Returns True if successful or already enabled.
    """
    ec2 = session.client('ec2', region_name=region)
    try:
        # Check first
        resp = ec2.get_ebs_encryption_by_default()
        if resp['EbsEncryptionByDefault']:
            return "Already Enabled"
        
        # Enable
        ec2.enable_ebs_encryption_by_default()
        return "Enabled"
    except Exception as e:
        print(f"Failed to enable EBS encryption in {region}: {e}")
        raise e


def disable_ebs_encryption_in_region(session, region):
    """
    Disables EBS Encryption by Default in the specified region.
    Used by the revert system to restore pre-remediation state.
    """
    ec2 = session.client('ec2', region_name=region)
    try:
        resp = ec2.get_ebs_encryption_by_default()
        if not resp['EbsEncryptionByDefault']:
            return "Already Disabled"
        ec2.disable_ebs_encryption_by_default()
        return "Disabled"
    except Exception as e:
        print(f"Failed to disable EBS encryption in {region}: {e}")
        raise e


def detach_and_delete_scp(session, policy_id):
    """
    Detaches an SCP from the organization root and deletes it.
    Used by the revert system to remove FleetMarshal-created SCPs.
    """
    org = session.client('organizations')
    try:
        # Find root
        roots = org.list_roots()
        root_id = roots['Roots'][0]['Id']

        # Detach from root
        try:
            org.detach_policy(PolicyId=policy_id, TargetId=root_id)
            print(f"Detached SCP {policy_id} from root {root_id}")
        except Exception:
            pass  # May not be attached

        # Delete policy
        org.delete_policy(PolicyId=policy_id)
        print(f"Deleted SCP {policy_id}")
    except Exception as e:
        print(f"Failed to detach/delete SCP {policy_id}: {e}")
        raise e


# ---------------------------------------------------------------------------
# iam-5: Password Policy — enforce uppercase requirement
# ---------------------------------------------------------------------------
def enforce_password_policy(session):
    """
    Updates the account password policy to require uppercase characters.
    Preserves existing policy settings where possible.
    Returns the number of changes made (0 if already compliant, 1 if updated).
    """
    iam = session.client('iam')
    try:
        policy = iam.get_account_password_policy()['PasswordPolicy']
    except iam.exceptions.NoSuchEntityException:
        policy = {}

    if policy.get('RequireUppercaseCharacters', False):
        return 0  # Already compliant

    # Build update params, preserving existing settings
    params = {
        'MinimumPasswordLength': policy.get('MinimumPasswordLength', 8),
        'RequireSymbols': policy.get('RequireSymbols', True),
        'RequireNumbers': policy.get('RequireNumbers', True),
        'RequireUppercaseCharacters': True,
        'RequireLowercaseCharacters': policy.get('RequireLowercaseCharacters', True),
        'AllowUsersToChangePassword': policy.get('AllowUsersToChangePassword', True),
    }
    if policy.get('MaxPasswordAge'):
        params['MaxPasswordAge'] = policy['MaxPasswordAge']
    if policy.get('PasswordReusePrevention'):
        params['PasswordReusePrevention'] = policy['PasswordReusePrevention']

    iam.update_account_password_policy(**params)
    return 1


# ---------------------------------------------------------------------------
# iam-6: STS global endpoint token version v2
# ---------------------------------------------------------------------------
def enforce_sts_token_v2(session):
    """
    Set STS global-endpoint session tokens to v2Token.
    Returns 1 if updated, 0 if already compliant.
    """
    iam = session.client('iam')
    summary = iam.get_account_summary().get('SummaryMap', {})
    version = summary.get('GlobalEndpointTokenVersion')
    if version in (2, '2', 'v2Token', 'V2Token'):
        return 0
    iam.set_security_token_service_preferences(GlobalEndpointTokenVersion='v2Token')
    return 1


# ---------------------------------------------------------------------------
# compute-1: Require IMDSv2 (account defaults + existing instances)
# ---------------------------------------------------------------------------
def enforce_imdsv2(session, regions=None):
    """
    Set account IMDS defaults to HttpTokens=required in each region and
    upgrade existing instances that still allow IMDSv1.
    Returns dict: {regionsUpdated, instancesUpdated}.
    """
    if regions is None:
        regions = get_all_regions(session)

    regions_updated = 0
    instances_updated = 0

    for region in regions:
        ec2 = session.client('ec2', region_name=region)
        try:
            defaults = ec2.get_instance_metadata_defaults().get('AccountLevel', {})
            if (defaults.get('HttpTokens') or '').lower() != 'required':
                ec2.modify_instance_metadata_defaults(HttpTokens='required')
                regions_updated += 1
        except Exception as e:
            print(f"Failed to set IMDS defaults in {region}: {e}")

        try:
            paginator = ec2.get_paginator('describe_instances')
            for page in paginator.paginate(
                Filters=[{'Name': 'instance-state-name', 'Values': ['pending', 'running', 'stopping', 'stopped']}]
            ):
                for reservation in page.get('Reservations', []):
                    for inst in reservation.get('Instances', []):
                        opts = inst.get('MetadataOptions') or {}
                        if (opts.get('HttpTokens') or '').lower() == 'required':
                            continue
                        try:
                            ec2.modify_instance_metadata_options(
                                InstanceId=inst['InstanceId'],
                                HttpTokens='required',
                                HttpEndpoint='enabled',
                            )
                            instances_updated += 1
                        except Exception as e:
                            print(f"Failed IMDSv2 on {inst['InstanceId']} in {region}: {e}")
        except Exception as e:
            print(f"Failed describing instances in {region}: {e}")

    return {'regionsUpdated': regions_updated, 'instancesUpdated': instances_updated}


# ---------------------------------------------------------------------------
# storage-2: S3 Bucket Encryption — enable AES256 on unencrypted buckets
# ---------------------------------------------------------------------------
def encrypt_s3_buckets(session):
    """
    Applies AES256 default encryption to all S3 buckets that lack encryption.
    Returns the number of buckets fixed.
    """
    s3 = session.client('s3')
    fixed = 0
    buckets = s3.list_buckets().get('Buckets', [])
    for bucket in buckets:
        name = bucket['Name']
        try:
            s3.get_bucket_encryption(Bucket=name)
            # Already has encryption
        except s3.exceptions.ClientError as e:
            code = e.response['Error']['Code']
            if code == 'ServerSideEncryptionConfigurationNotFoundError':
                try:
                    s3.put_bucket_encryption(
                        Bucket=name,
                        ServerSideEncryptionConfiguration={
                            'Rules': [{
                                'ApplyServerSideEncryptionByDefault': {
                                    'SSEAlgorithm': 'AES256'
                                },
                                'BucketKeyEnabled': True
                            }]
                        }
                    )
                    fixed += 1
                except Exception as enc_err:
                    print(f"Failed to encrypt bucket {name}: {enc_err}")
    return fixed


# ---------------------------------------------------------------------------
# db-1: DynamoDB PITR — enable point-in-time recovery on all tables
# ---------------------------------------------------------------------------
def enable_dynamodb_pitr(session):
    """
    Enables Point-In-Time Recovery on all DynamoDB tables that lack it.
    Returns the number of tables fixed.
    """
    ddb = session.client('dynamodb')
    fixed = 0
    paginator = ddb.get_paginator('list_tables')
    for page in paginator.paginate():
        for table_name in page.get('TableNames', []):
            try:
                resp = ddb.describe_continuous_backups(TableName=table_name)
                pitr = resp['ContinuousBackupsDescription'].get(
                    'PointInTimeRecoveryDescription', {}
                )
                if pitr.get('PointInTimeRecoveryStatus') != 'ENABLED':
                    ddb.update_continuous_backups(
                        TableName=table_name,
                        PointInTimeRecoverySpecification={
                            'PointInTimeRecoveryEnabled': True
                        }
                    )
                    fixed += 1
            except Exception as e:
                print(f"Failed to enable PITR for {table_name}: {e}")
    return fixed


# ---------------------------------------------------------------------------
# logging-1: CloudTrail — ensure a multi-region trail exists and is logging
# ---------------------------------------------------------------------------
def ensure_cloudtrail_multiregion(session, account_id):
    """
    Ensures at least one multi-region CloudTrail trail is actively logging.
    If no multi-region trail exists, updates the first trail or creates one.
    Returns: 'created', 'updated', or 'already_compliant'.
    """
    ct = session.client('cloudtrail')
    s3 = session.client('s3')
    trails = ct.describe_trails(includeShadowTrails=False).get('trailList', [])

    # Check if any trail is already multi-region and logging
    for trail in trails:
        if trail.get('IsMultiRegionTrail'):
            status = ct.get_trail_status(Name=trail['TrailARN'])
            if status.get('IsLogging'):
                return 'already_compliant'
            # Multi-region trail exists but not logging — start it
            ct.start_logging(Name=trail['TrailARN'])
            return 'updated'

    # No multi-region trail. Update first existing trail to be multi-region.
    if trails:
        trail_name = trails[0]['Name']
        ct.update_trail(Name=trail_name, IsMultiRegionTrail=True)
        ct.start_logging(Name=trails[0]['TrailARN'])
        return 'updated'

    # No trails at all — create one with a new S3 bucket
    bucket_name = f"fleetmarshal-cloudtrail-{account_id}"
    try:
        s3.head_bucket(Bucket=bucket_name)
    except Exception:
        try:
            region = session.region_name or 'us-east-1'
            create_params = {'Bucket': bucket_name}
            if region != 'us-east-1':
                create_params['CreateBucketConfiguration'] = {
                    'LocationConstraint': region
                }
            s3.create_bucket(**create_params)
            # Set bucket policy for CloudTrail
            s3.put_bucket_policy(
                Bucket=bucket_name,
                Policy=json.dumps({
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Sid": "AWSCloudTrailAclCheck",
                            "Effect": "Allow",
                            "Principal": {"Service": "cloudtrail.amazonaws.com"},
                            "Action": "s3:GetBucketAcl",
                            "Resource": f"arn:aws:s3:::{bucket_name}"
                        },
                        {
                            "Sid": "AWSCloudTrailWrite",
                            "Effect": "Allow",
                            "Principal": {"Service": "cloudtrail.amazonaws.com"},
                            "Action": "s3:PutObject",
                            "Resource": f"arn:aws:s3:::{bucket_name}/AWSLogs/{account_id}/*",
                            "Condition": {
                                "StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control"}
                            }
                        }
                    ]
                })
            )
        except Exception as e:
            print(f"Failed to create CloudTrail bucket: {e}")
            raise

    ct.create_trail(
        Name='FleetMarshal-MultiRegionTrail',
        S3BucketName=bucket_name,
        IsMultiRegionTrail=True,
        EnableLogFileValidation=True
    )
    ct.start_logging(Name='FleetMarshal-MultiRegionTrail')
    return 'created'


# ---------------------------------------------------------------------------
# logging-2: CloudTrail Log Validation — enable on all trails
# ---------------------------------------------------------------------------
def enable_cloudtrail_validation(session):
    """
    Enables LogFileValidation on all CloudTrail trails that lack it.
    Returns the number of trails updated.
    """
    ct = session.client('cloudtrail')
    trails = ct.describe_trails(includeShadowTrails=False).get('trailList', [])
    fixed = 0
    for trail in trails:
        if not trail.get('LogFileValidationEnabled'):
            ct.update_trail(
                Name=trail['Name'],
                EnableLogFileValidation=True
            )
            fixed += 1
    return fixed


# ---------------------------------------------------------------------------
# logging-3: S3 Access Logging on CloudTrail buckets
# ---------------------------------------------------------------------------
def enable_cloudtrail_bucket_logging(session, account_id):
    """
    Enables S3 server access logging on CloudTrail destination buckets.
    Creates a hardened logging target bucket if needed.
    Returns the number of buckets fixed.
    """
    ct = session.client('cloudtrail')
    s3 = session.client('s3')
    trails = ct.describe_trails(includeShadowTrails=False).get('trailList', [])
    fixed = 0

    for trail in trails:
        bucket = trail.get('S3BucketName')
        if not bucket:
            continue
        try:
            logging_resp = s3.get_bucket_logging(Bucket=bucket)
            if logging_resp.get('LoggingEnabled'):
                continue  # Already has logging

            # Create or use a logging target bucket
            log_bucket = f"{bucket}-access-logs"
            try:
                s3.head_bucket(Bucket=log_bucket)
            except Exception:
                try:
                    region = session.region_name or 'us-east-1'
                    create_params = {'Bucket': log_bucket}
                    if region != 'us-east-1':
                        create_params['CreateBucketConfiguration'] = {
                            'LocationConstraint': region
                        }
                    s3.create_bucket(**create_params)

                    # Harden the new log bucket
                    s3.put_public_access_block(
                        Bucket=log_bucket,
                        PublicAccessBlockConfiguration={
                            'BlockPublicAcls': True,
                            'IgnorePublicAcls': True,
                            'BlockPublicPolicy': True,
                            'RestrictPublicBuckets': True
                        }
                    )
                    s3.put_bucket_encryption(
                        Bucket=log_bucket,
                        ServerSideEncryptionConfiguration={
                            'Rules': [{
                                'ApplyServerSideEncryptionByDefault': {
                                    'SSEAlgorithm': 'AES256'
                                }
                            }]
                        }
                    )
                    s3.put_bucket_ownership_controls(
                        Bucket=log_bucket,
                        OwnershipControls={
                            'Rules': [{'ObjectOwnership': 'BucketOwnerPreferred'}]
                        }
                    )
                    s3.put_bucket_lifecycle_configuration(
                        Bucket=log_bucket,
                        LifecycleConfiguration={
                            'Rules': [{
                                'ID': 'RetainAccessLogs90Days',
                                'Status': 'Enabled',
                                'Expiration': {'Days': 90},
                                'Filter': {'Prefix': ''}
                            }]
                        }
                    )
                except Exception as e:
                    print(f"Failed to create log bucket {log_bucket}: {e}")
                    continue

            s3.put_bucket_logging(
                Bucket=bucket,
                BucketLoggingStatus={
                    'LoggingEnabled': {
                        'TargetBucket': log_bucket,
                        'TargetPrefix': f"s3-access-logs/{bucket}/"
                    }
                }
            )
            fixed += 1
        except Exception as e:
            print(f"Failed to enable logging for {bucket}: {e}")

    return fixed


# ---------------------------------------------------------------------------
# monitor-1: Unauthorized API Alarm — metric filter + CloudWatch alarm
# ---------------------------------------------------------------------------
def create_unauthorized_api_alarm(session):
    """
    Creates a CloudWatch metric filter for unauthorized API calls on the
    CloudTrail log group, plus a CloudWatch alarm.
    Returns: 'created', 'already_exists', or raises on failure.
    """
    logs_client = session.client('logs')
    cw = session.client('cloudwatch')

    # Find the CloudTrail log group
    log_groups = []
    paginator = logs_client.get_paginator('describe_log_groups')
    for page in paginator.paginate():
        for lg in page['logGroups']:
            name = lg['logGroupName']
            if 'cloudtrail' in name.lower() or 'trail' in name.lower():
                log_groups.append(name)

    if not log_groups:
        raise Exception("No CloudTrail log group found. Ensure CloudTrail is logging to CloudWatch first.")

    target_lg = log_groups[0]

    # Check if filter already exists
    existing = logs_client.describe_metric_filters(logGroupName=target_lg)
    for mf in existing.get('metricFilters', []):
        if mf.get('filterName') == 'FleetMarshal-UnauthorizedAPICalls':
            return 'already_exists'

    # Create metric filter
    filter_pattern = '{ ($.errorCode = "*UnauthorizedAccess*") || ($.errorCode = "AccessDenied*") }'
    metric_name = 'FleetMarshalUnauthorizedAPICalls'
    metric_namespace = 'FleetMarshal/Security'

    logs_client.put_metric_filter(
        logGroupName=target_lg,
        filterName='FleetMarshal-UnauthorizedAPICalls',
        filterPattern=filter_pattern,
        metricTransformations=[{
            'metricName': metric_name,
            'metricNamespace': metric_namespace,
            'metricValue': '1',
            'defaultValue': 0
        }]
    )

    # Create alarm
    cw.put_metric_alarm(
        AlarmName='FleetMarshal-UnauthorizedAPICalls',
        AlarmDescription='Alarm for unauthorized API calls detected by FleetMarshal',
        MetricName=metric_name,
        Namespace=metric_namespace,
        Statistic='Sum',
        Period=300,
        EvaluationPeriods=1,
        Threshold=5,
        ComparisonOperator='GreaterThanOrEqualToThreshold',
        TreatMissingData='notBreaching'
    )

    return 'created'


# ---------------------------------------------------------------------------
# monitor-2: GuardDuty enable
# ---------------------------------------------------------------------------
def enforce_guardduty(session, regions=None):
    """Enable GuardDuty detectors in all regions. Returns {regionsEnabled, detectorsCreated}."""
    if regions is None:
        regions = get_all_regions(session)
    regions_enabled = 0
    detectors_created = 0
    for region in regions:
        try:
            gd = session.client('guardduty', region_name=region)
            ids = gd.list_detectors().get('DetectorIds', [])
            if not ids:
                gd.create_detector(Enable=True)
                detectors_created += 1
                regions_enabled += 1
                continue
            for det_id in ids:
                det = gd.get_detector(DetectorId=det_id)
                if det.get('Status') != 'ENABLED':
                    gd.update_detector(DetectorId=det_id, Enable=True)
                regions_enabled += 1
        except Exception as e:
            print(f"GuardDuty enable failed in {region}: {e}")
    return {'regionsEnabled': regions_enabled, 'detectorsCreated': detectors_created}


# ---------------------------------------------------------------------------
# monitor-3: Security Hub + CIS standard
# ---------------------------------------------------------------------------
def enforce_security_hub(session, regions=None):
    """Enable Security Hub and CIS Foundations standard. Returns {regionsEnabled, cisEnabled}."""
    if regions is None:
        regions = get_all_regions(session)
    regions_enabled = 0
    cis_enabled = 0
    for region in regions:
        try:
            sh = session.client('securityhub', region_name=region)
            try:
                sh.describe_hub()
            except Exception:
                sh.enable_security_hub(EnableDefaultStandards=False)
            regions_enabled += 1

            # Find CIS standard ARN for this region
            standards = sh.describe_standards().get('Standards', [])
            cis_arns = [
                s['StandardsArn'] for s in standards
                if 'cis-aws-foundations-benchmark' in s.get('StandardsArn', '').lower()
            ]
            if not cis_arns:
                # Fallback common ARN pattern
                cis_arns = [f'arn:aws:securityhub:{region}::standards/cis-aws-foundations-benchmark/v/1.4.0']

            enabled = sh.get_enabled_standards().get('StandardsSubscriptions', [])
            enabled_arns = {s.get('StandardsArn') for s in enabled}
            to_enable = [{'StandardsArn': arn} for arn in cis_arns if arn not in enabled_arns]
            if to_enable:
                sh.batch_enable_standards(StandardsSubscriptionRequests=to_enable)
                cis_enabled += 1
            elif any('cis-aws-foundations-benchmark' in a.lower() for a in enabled_arns if a):
                cis_enabled += 1
        except Exception as e:
            print(f"Security Hub enable failed in {region}: {e}")
    return {'regionsEnabled': regions_enabled, 'cisEnabled': cis_enabled}


# ---------------------------------------------------------------------------
# logging-4: Config recorder
# ---------------------------------------------------------------------------
def enforce_config_recorder(session, regions=None):
    """
    Ensure Config recorder is recording in each region.
    Creates a delivery bucket/channel/recorder when missing.
    Returns {regionsRecording, recordersStarted, recordersCreated}.
    """
    if regions is None:
        regions = get_all_regions(session)
    account_id = session.client('sts').get_caller_identity()['Account']
    regions_recording = 0
    started = 0
    created = 0

    for region in regions:
        try:
            cfg = session.client('config', region_name=region)
            s3 = session.client('s3', region_name='us-east-1')
            iam = session.client('iam')

            recorders = cfg.describe_configuration_recorders().get('ConfigurationRecorders', [])
            statuses = {
                s['name']: s
                for s in cfg.describe_configuration_recorder_status().get('ConfigurationRecordersStatus', [])
            }

            if recorders:
                for rec in recorders:
                    name = rec['name']
                    if not statuses.get(name, {}).get('recording'):
                        cfg.start_configuration_recorder(ConfigurationRecorderName=name)
                        started += 1
                    regions_recording += 1
                continue

            # Create minimal recorder setup
            bucket = f'fleetmarshal-config-{account_id}-{region}'
            role_name = 'FleetMarshal-ConfigRecorderRole'
            role_arn = f'arn:aws:iam::{account_id}:role/{role_name}'

            # Ensure role
            try:
                iam.get_role(RoleName=role_name)
            except Exception:
                trust = {
                    "Version": "2012-10-17",
                    "Statement": [{
                        "Effect": "Allow",
                        "Principal": {"Service": "config.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }],
                }
                iam.create_role(
                    RoleName=role_name,
                    AssumeRolePolicyDocument=json.dumps(trust),
                    Description='FleetMarshal AWS Config recorder role',
                    PermissionsBoundary='arn:aws:iam::aws:policy/service-role/AWS_ConfigRole',
                )
                iam.attach_role_policy(
                    RoleName=role_name,
                    PolicyArn='arn:aws:iam::aws:policy/service-role/AWS_ConfigRole',
                )

            # Ensure bucket (create in same region via LocationConstraint except us-east-1)
            try:
                s3_regional = session.client('s3', region_name=region)
                if region == 'us-east-1':
                    s3_regional.create_bucket(Bucket=bucket)
                else:
                    s3_regional.create_bucket(
                        Bucket=bucket,
                        CreateBucketConfiguration={'LocationConstraint': region},
                    )
            except Exception as be:
                # Bucket may already exist
                if 'BucketAlreadyOwnedByYou' not in str(be) and 'BucketAlreadyExists' not in str(be):
                    print(f"Config bucket create note in {region}: {be}")

            # Bucket policy for Config delivery
            try:
                s3_regional = session.client('s3', region_name=region)
                policy = {
                    "Version": "2012-10-17",
                    "Statement": [
                        {
                            "Sid": "AWSConfigBucketPermissionsCheck",
                            "Effect": "Allow",
                            "Principal": {"Service": "config.amazonaws.com"},
                            "Action": "s3:GetBucketAcl",
                            "Resource": f"arn:aws:s3:::{bucket}",
                            "Condition": {"StringEquals": {"AWS:SourceAccount": account_id}},
                        },
                        {
                            "Sid": "AWSConfigBucketDelivery",
                            "Effect": "Allow",
                            "Principal": {"Service": "config.amazonaws.com"},
                            "Action": "s3:PutObject",
                            "Resource": f"arn:aws:s3:::{bucket}/AWSLogs/{account_id}/Config/*",
                            "Condition": {
                                "StringEquals": {
                                    "s3:x-amz-acl": "bucket-owner-full-control",
                                    "AWS:SourceAccount": account_id,
                                }
                            },
                        },
                    ],
                }
                s3_regional.put_bucket_policy(Bucket=bucket, Policy=json.dumps(policy))
            except Exception as pe:
                print(f"Config bucket policy note in {region}: {pe}")

            cfg.put_configuration_recorder(
                ConfigurationRecorder={
                    'name': 'FleetMarshalConfigRecorder',
                    'roleARN': role_arn,
                    'recordingGroup': {
                        'allSupported': True,
                        'includeGlobalResourceTypes': region == 'us-east-1',
                    },
                }
            )
            cfg.put_delivery_channel(
                DeliveryChannel={
                    'name': 'FleetMarshalConfigDelivery',
                    's3BucketName': bucket,
                }
            )
            cfg.start_configuration_recorder(ConfigurationRecorderName='FleetMarshalConfigRecorder')
            created += 1
            regions_recording += 1
        except Exception as e:
            print(f"Config recorder enforce failed in {region}: {e}")

    return {
        'regionsRecording': regions_recording,
        'recordersStarted': started,
        'recordersCreated': created,
    }


APPROVED_REGIONS_DEFAULT = [
    'us-east-1', 'us-east-2', 'us-west-1', 'us-west-2',
    'eu-west-1', 'eu-west-2', 'eu-central-1',
    'ap-northeast-1', 'ap-southeast-1', 'ap-southeast-2',
]


def region_restriction_scp_document(allowed_regions=None):
    regions = allowed_regions or APPROVED_REGIONS_DEFAULT
    return {
        "Version": "2012-10-17",
        "Statement": [{
            "Sid": "DenyOutsideApprovedRegions",
            "Effect": "Deny",
            "NotAction": [
                "a4b:*", "acm:*", "aws-marketplace-management:*", "aws-marketplace:*",
                "aws-portal:*", "budgets:*", "ce:*", "chatbot:*", "cloudfront:*",
                "config:*", "cur:*", "directconnect:*", "ec2:DescribeRegions",
                "freetier:*", "globalaccelerator:*", "health:*", "iam:*",
                "importexport:*", "mobileanalytics:*", "networkmanager:*",
                "organizations:*", "pricing:*", "route53:*", "route53domains:*",
                "s3:GetAccountPublic*", "s3:ListAllMyBuckets", "s3:PutAccountPublic*",
                "shield:*", "sts:*", "support:*", "trustedadvisor:*",
                "waf-regional:*", "waf:*", "wafv2:*", "wellarchitected:*",
            ],
            "Resource": "*",
            "Condition": {
                "StringNotEquals": {
                    "aws:RequestedRegion": list(regions),
                }
            },
        }],
    }


def security_services_scp_document():
    fleet_roles = [
        "arn:aws:iam::*:role/FleetMarshal-*",
        "arn:aws:iam::*:role/aws-service-role/*",
    ]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "DenyLeaveOrganization",
                "Effect": "Deny",
                "Action": "organizations:LeaveOrganization",
                "Resource": "*",
            },
            {
                "Sid": "DenyDisableCloudTrail",
                "Effect": "Deny",
                "Action": [
                    "cloudtrail:StopLogging",
                    "cloudtrail:DeleteTrail",
                ],
                "Resource": "*",
                "Condition": {"ArnNotLike": {"aws:PrincipalArn": fleet_roles}},
            },
            {
                "Sid": "DenyDisableConfig",
                "Effect": "Deny",
                "Action": [
                    "config:DeleteConfigurationRecorder",
                    "config:DeleteDeliveryChannel",
                    "config:StopConfigurationRecorder",
                ],
                "Resource": "*",
                "Condition": {"ArnNotLike": {"aws:PrincipalArn": fleet_roles}},
            },
            {
                "Sid": "DenyDisableGuardDuty",
                "Effect": "Deny",
                "Action": [
                    "guardduty:DeleteDetector",
                    "guardduty:DisassociateFromAdministratorAccount",
                ],
                "Resource": "*",
                "Condition": {"ArnNotLike": {"aws:PrincipalArn": fleet_roles}},
            },
            {
                "Sid": "DenyDisableSecurityHub",
                "Effect": "Deny",
                "Action": [
                    "securityhub:DisableSecurityHub",
                    "securityhub:BatchDisableStandards",
                    "securityhub:DisassociateFromAdministratorAccount",
                ],
                "Resource": "*",
                "Condition": {"ArnNotLike": {"aws:PrincipalArn": fleet_roles}},
            },
        ],
    }


def enforce_region_restriction_scp(session, allowed_regions=None):
    """Create/attach FleetMarshal-Restrict-Regions SCP. Returns policy_id."""
    content = region_restriction_scp_document(allowed_regions)
    policy_id = ensure_scp_exists(
        session,
        'FleetMarshal-Restrict-Regions',
        content,
        'Denies actions outside approved AWS Regions (FleetMarshal)',
    )
    attach_scp_to_root(session, policy_id)
    return policy_id


def enforce_security_services_scp(session):
    """Create/attach FleetMarshal-Protect-Security-Services SCP. Returns policy_id."""
    content = security_services_scp_document()
    policy_id = ensure_scp_exists(
        session,
        'FleetMarshal-Protect-Security-Services',
        content,
        'Denies leaving the org and disabling core security services (FleetMarshal)',
    )
    attach_scp_to_root(session, policy_id)
    return policy_id


# ---------------------------------------------------------------------------
# Tier C / D remediations
# ---------------------------------------------------------------------------

def enforce_access_analyzer(session, regions=None):
    """Ensure an ACTIVE account Access Analyzer exists (us-east-1 by default)."""
    if regions is None:
        regions = ['us-east-1']
    created = 0
    active = 0
    for region in regions:
        try:
            aa = session.client('accessanalyzer', region_name=region)
            analyzers = aa.list_analyzers().get('analyzers', [])
            if any(a.get('status') == 'ACTIVE' for a in analyzers):
                active += 1
                continue
            aa.create_analyzer(
                analyzerName='FleetMarshalAccountAnalyzer',
                type='ACCOUNT',
                tags={'ManagedBy': 'FleetMarshal'},
            )
            created += 1
            active += 1
        except Exception as e:
            print(f"Access Analyzer enable failed in {region}: {e}")
    return {'regionsActive': active, 'analyzersCreated': created}


def enforce_ami_snapshot_public_block(session, regions=None):
    """Enable account-level AMI and snapshot block public access in all regions."""
    if regions is None:
        regions = get_all_regions(session)
    images_blocked = 0
    snapshots_blocked = 0
    for region in regions:
        ec2 = session.client('ec2', region_name=region)
        try:
            state = (ec2.get_image_block_public_access_state().get('ImageBlockPublicAccessState') or '').lower()
            if state not in ('block-new-sharing', 'block-all-sharing'):
                ec2.enable_image_block_public_access(ImageBlockPublicAccessState='block-new-sharing')
                images_blocked += 1
        except Exception as e:
            print(f"AMI block public access failed in {region}: {e}")
        try:
            snap = ec2.get_snapshot_block_public_access_state()
            snap_state = (snap.get('State') or '').lower()
            if snap_state not in ('block-all-sharing', 'block-new-sharing'):
                ec2.enable_snapshot_block_public_access(State='block-all-sharing')
                snapshots_blocked += 1
        except Exception as e:
            print(f"Snapshot block public access failed in {region}: {e}")
    return {'imagesBlocked': images_blocked, 'snapshotsBlocked': snapshots_blocked}


def enforce_imds_hop_limit(session, regions=None, hop_limit=1):
    """Set account IMDS hop default and instance hop limit for non-container hosts."""
    if regions is None:
        regions = get_all_regions(session)

    container_keys = {
        'eks:cluster-name', 'aws:eks:cluster-name', 'ecs:cluster', 'aws:ecs:clusterName',
        'kubernetes.io/cluster', 'k8s.io/cluster-name',
    }

    def _is_container(inst):
        tags = {t.get('Key', ''): t.get('Value', '') for t in inst.get('Tags', [])}
        for key in tags:
            lk = key.lower()
            if lk in {k.lower() for k in container_keys}:
                return True
            if lk.startswith('kubernetes.io/cluster/') or lk.startswith('aws:eks:'):
                return True
        return False

    regions_updated = 0
    instances_updated = 0
    for region in regions:
        ec2 = session.client('ec2', region_name=region)
        try:
            defaults = ec2.get_instance_metadata_defaults().get('AccountLevel', {})
            current = defaults.get('HttpPutResponseHopLimit')
            if current is None or int(current) > hop_limit:
                ec2.modify_instance_metadata_defaults(HttpPutResponseHopLimit=hop_limit)
                regions_updated += 1
        except Exception as e:
            print(f"IMDS hop default failed in {region}: {e}")

        try:
            paginator = ec2.get_paginator('describe_instances')
            for page in paginator.paginate(
                Filters=[{'Name': 'instance-state-name', 'Values': ['pending', 'running', 'stopping', 'stopped']}]
            ):
                for reservation in page.get('Reservations', []):
                    for inst in reservation.get('Instances', []):
                        if _is_container(inst):
                            continue
                        opts = inst.get('MetadataOptions') or {}
                        hop = opts.get('HttpPutResponseHopLimit')
                        if hop is not None and int(hop) <= hop_limit:
                            continue
                        try:
                            ec2.modify_instance_metadata_options(
                                InstanceId=inst['InstanceId'],
                                HttpPutResponseHopLimit=hop_limit,
                            )
                            instances_updated += 1
                        except Exception as e:
                            print(f"IMDS hop on {inst['InstanceId']} in {region}: {e}")
        except Exception as e:
            print(f"Describe instances for hop limit failed in {region}: {e}")

    return {'regionsUpdated': regions_updated, 'instancesUpdated': instances_updated}


def enforce_security_contact(session, name=None, email=None, title='Security', phone='+10000000000'):
    """Set the account SECURITY alternate contact."""
    import os
    name = name or os.environ.get('FLEETMARSHAL_SECURITY_CONTACT_NAME', 'FleetMarshal Security')
    email = email or os.environ.get('FLEETMARSHAL_SECURITY_CONTACT_EMAIL')
    if not email:
        raise ValueError('SECURITY contact email required (set FLEETMARSHAL_SECURITY_CONTACT_EMAIL)')
    acct = session.client('account')
    acct.put_alternate_contact(
        AlternateContactType='SECURITY',
        EmailAddress=email,
        Name=name,
        PhoneNumber=phone,
        Title=title,
    )
    return {'email': email, 'name': name}


def mandatory_tag_policy_document():
    return {
        "tags": {
            "Environment": {
                "tag_key": {"@@assign": "Environment"},
                "tag_value": {"@@assign": ["prod", "staging", "dev", "sandbox", "shared"]},
                "enforced_for": {"@@assign": ["ec2:instance", "s3:bucket"]},
            },
            "Owner": {
                "tag_key": {"@@assign": "Owner"},
                "tag_value": {"@@assign": ["*"]},
                "enforced_for": {"@@assign": ["ec2:instance", "s3:bucket"]},
            },
            "CostCenter": {
                "tag_key": {"@@assign": "CostCenter"},
                "tag_value": {"@@assign": ["*"]},
                "enforced_for": {"@@assign": ["ec2:instance", "s3:bucket"]},
            },
        }
    }


def enforce_mandatory_tag_policy(session):
    """Enable TAG_POLICY type and attach FleetMarshal mandatory cost tags policy to root."""
    org = session.client('organizations')
    roots = org.list_roots()['Roots']
    root_id = roots[0]['Id']
    try:
        org.enable_policy_type(RootId=root_id, PolicyType='TAG_POLICY')
    except Exception as e:
        if 'PolicyTypeAlreadyEnabledException' not in str(e) and 'already enabled' not in str(e).lower():
            print(f"Enable TAG_POLICY note: {e}")

    name = 'FleetMarshal-Mandatory-Cost-Tags'
    content = mandatory_tag_policy_document()
    policy_id = None
    paginator = org.get_paginator('list_policies')
    for page in paginator.paginate(Filter='TAG_POLICY'):
        for policy in page['Policies']:
            if policy['Name'] == name:
                policy_id = policy['Id']
                try:
                    org.update_policy(PolicyId=policy_id, Content=json.dumps(content))
                except Exception as e:
                    print(f"Update tag policy note: {e}")
                break
    if not policy_id:
        resp = org.create_policy(
            Content=json.dumps(content),
            Description='Mandatory cost-allocation tags (FleetMarshal)',
            Name=name,
            Type='TAG_POLICY',
        )
        policy_id = resp['Policy']['PolicySummary']['Id']

    try:
        org.attach_policy(PolicyId=policy_id, TargetId=root_id)
    except Exception as e:
        if 'DuplicatePolicyAttachmentException' not in str(e):
            raise
    return policy_id


def deny_iam_user_credentials_scp_document():
    fleet_roles = [
        "arn:aws:iam::*:role/FleetMarshal-*",
        "arn:aws:iam::*:role/aws-service-role/*",
        "arn:aws:iam::*:role/OrganizationAccountAccessRole",
    ]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "DenyCreateLoginProfile",
                "Effect": "Deny",
                "Action": [
                    "iam:CreateLoginProfile",
                    "iam:UpdateLoginProfile",
                ],
                "Resource": "*",
                "Condition": {"ArnNotLike": {"aws:PrincipalArn": fleet_roles}},
            },
            {
                "Sid": "DenyCreateAccessKey",
                "Effect": "Deny",
                "Action": [
                    "iam:CreateAccessKey",
                    "iam:CreateUser",
                ],
                "Resource": "*",
                "Condition": {"ArnNotLike": {"aws:PrincipalArn": fleet_roles}},
            },
        ],
    }


def enforce_deny_iam_user_scp(session):
    """Create/attach FleetMarshal-Deny-IAM-User-Credentials SCP to org root."""
    content = deny_iam_user_credentials_scp_document()
    policy_id = ensure_scp_exists(
        session,
        'FleetMarshal-Deny-IAM-User-Credentials',
        content,
        'Denies IAM user console passwords and access keys (FleetMarshal)',
    )
    attach_scp_to_root(session, policy_id)
    return policy_id

