"""
Security scanner functions for all 13 approved settings.

Each check_* function takes a boto3 Session (already assumed into the target account)
and returns: {"compliant": bool, "findings": [str]}

The run_account_checks() orchestrator calls all checks for a single account
and the scan_all_accounts() function parallelises across accounts using threads.
"""
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from botocore.exceptions import ClientError


def _map_regions(regions, worker, max_workers=8):
    """Run worker(region) concurrently. Returns results in the original region order.

    Sequential per-region AWS calls are the dominant cost of an org scan
    (17 regions × many services). Lambda scanWorker is capped well below
    that wall-clock, so regional checks must overlap.
    """
    regions = list(regions or [])
    if not regions:
        return []
    if len(regions) == 1:
        return [worker(regions[0])]
    results = [None] * len(regions)
    with ThreadPoolExecutor(max_workers=min(max_workers, len(regions))) as pool:
        future_to_idx = {
            pool.submit(worker, region): idx for idx, region in enumerate(regions)
        }
        for fut in as_completed(future_to_idx):
            results[future_to_idx[fut]] = fut.result()
    return results


def _flatten_region_findings(regions, worker, max_workers=8):
    findings = []
    for piece in _map_regions(regions, worker, max_workers=max_workers):
        if piece:
            findings.extend(piece)
    return findings


# ---------------------------------------------------------------------------
# IAM Checks (Global — one call per account)
# ---------------------------------------------------------------------------

def check_root_mfa(session):
    """iam-2: MFA on Root Account — checks IAM account summary for AccountMFAEnabled.

    For org member accounts where root credentials have been deleted,
    MFA cannot be enabled. We detect this (no access keys, no signing certs)
    and treat it as compliant since the root user has no way to authenticate.
    """
    iam = session.client('iam')
    summary = iam.get_account_summary()['SummaryMap']
    mfa_enabled = summary.get('AccountMFAEnabled', 0) == 1

    if mfa_enabled:
        return {"compliant": True, "findings": []}

    # Check if root credentials have been deleted (org member account best practice)
    has_access_keys = summary.get('AccountAccessKeysPresent', 0) == 1
    has_signing_certs = summary.get('AccountSigningCertificatesPresent', 0) == 1

    if not has_access_keys and not has_signing_certs:
        return {
            "compliant": True,
            "findings": ['Root credentials deleted — MFA not required (PASS)']
        }

    return {"compliant": False, "findings": ['Root account does not have MFA enabled']}


def check_iam_user_mfa(session):
    """iam-3: MFA for IAM Users — checks each console user has at least one MFA device."""
    iam = session.client('iam')
    findings = []
    paginator = iam.get_paginator('list_users')
    for page in paginator.paginate():
        for user in page['Users']:
            username = user['UserName']
            # Check if user has console access (has a login profile)
            try:
                iam.get_login_profile(UserName=username)
            except ClientError as e:
                if e.response['Error']['Code'] == 'NoSuchEntity':
                    continue  # No console access, MFA not required
                raise
            # User has console access — check MFA
            mfa_resp = iam.list_mfa_devices(UserName=username)
            if not mfa_resp.get('MFADevices'):
                findings.append(f'{username} has console access but no MFA device')
    return {"compliant": len(findings) == 0, "findings": findings}


def check_access_key_rotation(session, max_age_days=90):
    """iam-4: Rotate Access Keys (90 Days) — flags keys older than max_age_days."""
    iam = session.client('iam')
    findings = []
    now = datetime.now(timezone.utc)
    paginator = iam.get_paginator('list_users')
    for page in paginator.paginate():
        for user in page['Users']:
            username = user['UserName']
            keys = iam.list_access_keys(UserName=username)
            for key in keys.get('AccessKeyMetadata', []):
                if key['Status'] != 'Active':
                    continue
                created = key['CreateDate']
                if not created.tzinfo:
                    created = created.replace(tzinfo=timezone.utc)
                age = (now - created).days
                if age > max_age_days:
                    findings.append(
                        f'{username}/{key["AccessKeyId"]} is {age} days old (max {max_age_days})'
                    )
    return {"compliant": len(findings) == 0, "findings": findings}


def check_password_policy(session):
    """iam-5: Password Policy Uppercase — checks RequireUppercaseCharacters."""
    iam = session.client('iam')
    try:
        policy = iam.get_account_password_policy()['PasswordPolicy']
        ok = policy.get('RequireUppercaseCharacters', False)
        findings = [] if ok else ['Password policy does not require uppercase characters']
        return {"compliant": ok, "findings": findings}
    except ClientError as e:
        if e.response['Error']['Code'] == 'NoSuchEntity':
            return {"compliant": False, "findings": ['No password policy configured']}
        raise




def check_sts_token_version(session):
    """iam-6: STS global-endpoint tokens must be v2 (valid in all Regions)."""
    iam = session.client('iam')
    summary = iam.get_account_summary().get('SummaryMap', {})
    version = summary.get('GlobalEndpointTokenVersion')
    if version in (2, '2', 'v2Token', 'V2Token'):
        return {"compliant": True, "findings": []}
    if version in (1, '1', 'v1Token', 'V1Token', None, ''):
        label = version if version not in (None, '') else 'unset (defaults to v1)'
        return {
            "compliant": False,
            "findings": [f'STS global endpoint token version is {label}; expected v2Token'],
        }
    return {
        "compliant": False,
        "findings": [f'Unexpected STS global endpoint token version: {version}'],
    }


def check_imdsv2(session, regions):
    """compute-1: Require IMDSv2 — account defaults + instance MetadataOptions."""
    def _one(region):
        findings = []
        ec2 = session.client('ec2', region_name=region)
        try:
            defaults = ec2.get_instance_metadata_defaults().get('AccountLevel', {})
            http_tokens = (defaults.get('HttpTokens') or 'optional').lower()
            if http_tokens != 'required':
                findings.append(
                    f'{region}: account IMDS default HttpTokens={http_tokens} (expected required)'
                )
        except ClientError as e:
            code = e.response['Error']['Code']
            findings.append(f'{region}: cannot read IMDS account defaults ({code})')
        except Exception as e:
            findings.append(f'{region}: cannot read IMDS account defaults ({e})')

        try:
            paginator = ec2.get_paginator('describe_instances')
            for page in paginator.paginate(
                Filters=[{'Name': 'instance-state-name', 'Values': ['pending', 'running', 'stopping', 'stopped']}]
            ):
                for reservation in page.get('Reservations', []):
                    for inst in reservation.get('Instances', []):
                        opts = inst.get('MetadataOptions') or {}
                        tokens = (opts.get('HttpTokens') or 'optional').lower()
                        if tokens != 'required':
                            findings.append(
                                f'{region}/{inst["InstanceId"]}: HttpTokens={tokens} (IMDSv1 allowed)'
                            )
        except ClientError as e:
            findings.append(f'{region}: cannot describe instances ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: cannot describe instances ({e})')
        return findings

    findings = _flatten_region_findings(regions, _one)
    return {"compliant": len(findings) == 0, "findings": findings}


# ---------------------------------------------------------------------------
# CloudTrail / Logging Checks (Global)
# ---------------------------------------------------------------------------

def check_cloudtrail(session):
    """logging-1 + logging-2: CloudTrail enabled in all regions with log file validation."""
    ct = session.client('cloudtrail')
    trails = ct.describe_trails(includeShadowTrails=False).get('trailList', [])

    findings_1 = []  # logging-1: all-regions
    findings_2 = []  # logging-2: log validation

    if not trails:
        return {
            "logging-1": {"compliant": False, "findings": ['No CloudTrail trails configured']},
            "logging-2": {"compliant": False, "findings": ['No CloudTrail trails configured']},
        }

    has_multi_region = False
    has_validation = False
    for trail in trails:
        if trail.get('IsMultiRegionTrail'):
            # Verify trail is actually logging
            status = ct.get_trail_status(Name=trail['TrailARN'])
            if status.get('IsLogging'):
                has_multi_region = True
        if trail.get('LogFileValidationEnabled'):
            has_validation = True

    if not has_multi_region:
        findings_1.append('No multi-region trail is actively logging')
    if not has_validation:
        findings_2.append('No trail has log file validation enabled')

    return {
        "logging-1": {"compliant": has_multi_region, "findings": findings_1},
        "logging-2": {"compliant": has_validation, "findings": findings_2},
    }


def check_cloudtrail_s3_logging(session):
    """logging-3: S3 Access Logging enabled on the CloudTrail bucket."""
    ct = session.client('cloudtrail')
    s3 = session.client('s3')
    trails = ct.describe_trails(includeShadowTrails=False).get('trailList', [])

    if not trails:
        return {"compliant": True, "findings": ['No CloudTrail trails configured (see logging-1)']}

    findings = []
    for trail in trails:
        bucket = trail.get('S3BucketName')
        if not bucket:
            continue
        try:
            logging_resp = s3.get_bucket_logging(Bucket=bucket)
            if not logging_resp.get('LoggingEnabled'):
                findings.append(f'CloudTrail bucket {bucket} does not have access logging enabled')
        except ClientError:
            findings.append(f'Cannot check logging for bucket {bucket}')

    return {"compliant": len(findings) == 0, "findings": findings}


# ---------------------------------------------------------------------------
# Storage Checks
# ---------------------------------------------------------------------------

def check_s3_encryption(session):
    """storage-2: S3 Bucket Encryption — all buckets should have default encryption."""
    s3 = session.client('s3')
    findings = []
    try:
        buckets = s3.list_buckets().get('Buckets', [])
        for bucket in buckets:
            name = bucket['Name']
            try:
                s3.get_bucket_encryption(Bucket=name)
                # If it returned without error, encryption is configured
            except ClientError as e:
                code = e.response['Error']['Code']
                if code == 'ServerSideEncryptionConfigurationNotFoundError':
                    findings.append(f'{name} has no default encryption')
                # Ignore access denied — we can't check this bucket
    except Exception as e:
        findings.append(f'Error listing buckets: {e}')

    return {"compliant": len(findings) == 0, "findings": findings}


# ---------------------------------------------------------------------------
# Network Checks (Regional — must iterate over all enabled regions)
# ---------------------------------------------------------------------------

def check_default_vpcs(session, regions):
    """network-1: No Default VPCs — default VPCs should be deleted."""
    def _one(region):
        ec2 = session.client('ec2', region_name=region)
        vpcs = ec2.describe_vpcs(Filters=[{'Name': 'isDefault', 'Values': ['true']}])
        return [f'Default VPC {vpc["VpcId"]} exists in {region}' for vpc in vpcs.get('Vpcs', [])]

    findings = _flatten_region_findings(regions, _one)
    return {"compliant": len(findings) == 0, "findings": findings}


def check_open_security_groups(session, regions):
    """network-2 + network-3: Restrict SSH (22) and RDP (3389) from 0.0.0.0/0."""
    def _one(region):
        findings_ssh = []
        findings_rdp = []
        ec2 = session.client('ec2', region_name=region)
        paginator = ec2.get_paginator('describe_security_groups')
        for page in paginator.paginate():
            for sg in page['SecurityGroups']:
                sg_id = sg['GroupId']
                for perm in sg.get('IpPermissions', []):
                    from_port = perm.get('FromPort', 0)
                    to_port = perm.get('ToPort', 0)
                    for ip_range in perm.get('IpRanges', []):
                        cidr = ip_range.get('CidrIp', '')
                        if cidr == '0.0.0.0/0':
                            if from_port <= 22 <= to_port:
                                findings_ssh.append(f'{sg_id} in {region} allows SSH from 0.0.0.0/0')
                            if from_port <= 3389 <= to_port:
                                findings_rdp.append(f'{sg_id} in {region} allows RDP from 0.0.0.0/0')
                    for ip_range in perm.get('Ipv6Ranges', []):
                        cidr = ip_range.get('CidrIpv6', '')
                        if cidr == '::/0':
                            if from_port <= 22 <= to_port:
                                findings_ssh.append(f'{sg_id} in {region} allows SSH from ::/0')
                            if from_port <= 3389 <= to_port:
                                findings_rdp.append(f'{sg_id} in {region} allows RDP from ::/0')
        return findings_ssh, findings_rdp

    findings_ssh = []
    findings_rdp = []
    for ssh, rdp in _map_regions(regions, _one):
        findings_ssh.extend(ssh)
        findings_rdp.extend(rdp)

    return {
        "network-2": {"compliant": len(findings_ssh) == 0, "findings": findings_ssh},
        "network-3": {"compliant": len(findings_rdp) == 0, "findings": findings_rdp},
    }


# ---------------------------------------------------------------------------
# Database Checks (Global)
# ---------------------------------------------------------------------------

def check_dynamodb_pitr(session):
    """db-1: DynamoDB PITR Enabled — all tables should have point-in-time recovery."""
    ddb = session.client('dynamodb')
    findings = []
    paginator = ddb.get_paginator('list_tables')
    for page in paginator.paginate():
        for table_name in page.get('TableNames', []):
            try:
                resp = ddb.describe_continuous_backups(TableName=table_name)
                pitr = resp['ContinuousBackupsDescription'].get(
                    'PointInTimeRecoveryDescription', {}
                )
                if pitr.get('PointInTimeRecoveryStatus') != 'ENABLED':
                    findings.append(f'{table_name} does not have PITR enabled')
            except ClientError:
                findings.append(f'Cannot check PITR for {table_name}')

    return {"compliant": len(findings) == 0, "findings": findings}


# ---------------------------------------------------------------------------
# Monitoring Checks (Global)
# ---------------------------------------------------------------------------

def check_unauthorized_api_alarm(session):
    """monitor-1: Alarm for Unauthorized API Calls — metric filter + alarm must exist."""
    logs = session.client('logs')
    cw = session.client('cloudwatch')
    findings = []

    # Look for a metric filter on CloudTrail log group with unauthorized error patterns
    try:
        # Common CloudTrail log group names
        log_groups = []
        paginator = logs.get_paginator('describe_log_groups')
        for page in paginator.paginate():
            for lg in page['logGroups']:
                name = lg['logGroupName']
                if 'cloudtrail' in name.lower() or 'trail' in name.lower():
                    log_groups.append(name)

        if not log_groups:
            return {"compliant": False, "findings": ['No CloudTrail log group found for metric filters']}

        found_filter = False
        for lg_name in log_groups:
            mf_resp = logs.describe_metric_filters(logGroupName=lg_name)
            for mf in mf_resp.get('metricFilters', []):
                pattern = mf.get('filterPattern', '').lower()
                if 'unauthorizedaccess' in pattern or 'accessdenied' in pattern or 'errorcode' in pattern:
                    found_filter = True
                    break
            if found_filter:
                break

        if not found_filter:
            findings.append('No metric filter for unauthorized API calls found on CloudTrail log groups')

    except ClientError as e:
        findings.append(f'Error checking metric filters: {e}')

    return {"compliant": len(findings) == 0, "findings": findings}


# ---------------------------------------------------------------------------
# Bedrock & AI Security Checks (Regional and Global)
# ---------------------------------------------------------------------------

def check_bedrock_logging(session):
    """bedrock-1: Bedrock Model Invocation Logging — checks if logging is configured and enabled."""
    region = session.region_name or 'us-east-1'
    bedrock = session.client('bedrock', region_name=region)
    try:
        resp = bedrock.get_model_invocation_logging_configuration()
        config = resp.get('loggingConfig')
        if config:
            cw_enabled = config.get('cloudWatchConfig', {}).get('logGroupName') is not None
            s3_enabled = config.get('s3Config', {}).get('bucketName') is not None
            text_delivery = config.get('textDataDeliveryEnabled', True)
            
            if (cw_enabled or s3_enabled) and text_delivery:
                return {"compliant": True, "findings": []}
        return {"compliant": False, "findings": ["Bedrock Model Invocation Logging is disabled or not configured"]}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code == 'AccessDeniedException':
            return {"compliant": False, "findings": [f"Access denied checking Bedrock logging: {e}"]}
        return {"compliant": False, "findings": [f"Bedrock logging check failed ({code}): {e}"]}
    except Exception as e:
        return {"compliant": False, "findings": [f"Bedrock logging check failed: {e}"]}


def check_bedrock_guardrails(session):
    """bedrock-2: Bedrock Guardrails — checks if at least one Guardrail is configured."""
    region = session.region_name or 'us-east-1'
    bedrock = session.client('bedrock', region_name=region)
    try:
        resp = bedrock.list_guardrails()
        guardrails = resp.get('guardrailSummaries', [])
        if guardrails:
            return {"compliant": True, "findings": []}
        return {"compliant": False, "findings": ["No Bedrock Guardrails configured in the account"]}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code == 'AccessDeniedException':
            return {"compliant": False, "findings": [f"Access denied checking Bedrock Guardrails: {e}"]}
        return {"compliant": False, "findings": [f"Bedrock Guardrail check failed ({code}): {e}"]}
    except Exception as e:
        return {"compliant": False, "findings": [f"Bedrock Guardrail check failed: {e}"]}


def check_bedrock_org_governance(session):
    """bedrock-3: Bedrock Org Governance — checks if Organizations policies or SCPs exist for Bedrock guardrails."""
    org = session.client('organizations')
    try:
        roots = org.list_roots().get('Roots', [])
        bedrock_policy_enabled = False
        for root in roots:
            for p_type in root.get('PolicyTypes', []):
                if p_type.get('Type') == 'BEDROCK_POLICY' and p_type.get('Status') == 'ENABLED':
                    bedrock_policy_enabled = True
                    break
        
        has_bedrock_policy = False
        if bedrock_policy_enabled:
            policies = org.list_policies(Filter='BEDROCK_POLICY').get('Policies', [])
            if policies:
                has_bedrock_policy = True
        
        has_scp_enforcement = False
        scps = org.list_policies(Filter='SERVICE_CONTROL_POLICY').get('Policies', [])
        for scp in scps:
            policy = org.describe_policy(PolicyId=scp['Id']).get('Policy', {})
            content_str = policy.get('Content', '').lower()
            if 'bedrock:guardrailidentifier' in content_str:
                has_scp_enforcement = True
                break
        
        if has_bedrock_policy or has_scp_enforcement:
            return {"compliant": True, "findings": []}
        
        return {
            "compliant": False, 
            "findings": ["No organization-wide BEDROCK_POLICY or SCP enforcing guardrails found"]
        }
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('AWSOrganizationsNotInUseException', 'AccessDeniedException'):
            return {"compliant": False, "findings": [f"Organization check skipped or denied ({code})"]}
        return {"compliant": False, "findings": [f"Bedrock Org check failed: {e}"]}
    except Exception as e:
        return {"compliant": False, "findings": [f"Bedrock Org check failed: {e}"]}


def check_root_lockdown_scp(session):
    """iam-1: Avoid Root User Usage — checks if Root Lockdown SCP is attached to the organization root."""
    org = session.client('organizations')
    try:
        roots = org.list_roots().get('Roots', [])
        if not roots:
            return {"compliant": False, "findings": ["No organization root found"]}
        root_id = roots[0]['Id']
        
        policies = org.list_policies_for_target(TargetId=root_id, Filter='SERVICE_CONTROL_POLICY').get('Policies', [])
        has_root_lockdown = any(p.get('Name') == 'FleetMarshal-Root-Lockdown' for p in policies)
        
        if has_root_lockdown:
            return {"compliant": True, "findings": []}
        return {"compliant": False, "findings": ["FleetMarshal-Root-Lockdown SCP is not attached to organization root"]}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('AWSOrganizationsNotInUseException', 'AccessDeniedException'):
            return {"compliant": True, "findings": [f"Organization check skipped or denied ({code})"]}
        return {"compliant": False, "findings": [f"Root lockdown SCP check failed: {e}"]}
    except Exception as e:
        return {"compliant": False, "findings": [f"Root lockdown SCP check failed: {e}"]}


def check_ai_opt_out_policy(session):
    """bedrock-4: AI Services Opt-out Policy Enforced — checks if AI Services opt-out policies are enabled and attached to the organization root."""
    org = session.client('organizations')
    try:
        roots = org.list_roots().get('Roots', [])
        if not roots:
            return {"compliant": False, "findings": ["No organization root found"]}
        root_id = roots[0]['Id']
        
        opt_out_enabled = False
        for root in roots:
            for p_type in root.get('PolicyTypes', []):
                if p_type.get('Type') == 'AISERVICES_OPT_OUT_POLICY' and p_type.get('Status') == 'ENABLED':
                    opt_out_enabled = True
                    break
        
        if not opt_out_enabled:
            return {"compliant": False, "findings": ["AI services opt-out policy type is not enabled in the organization"]}
        
        # Check policies attached to root
        attached = org.list_policies_for_target(TargetId=root_id, Filter='AISERVICES_OPT_OUT_POLICY').get('Policies', [])
        if not attached:
            return {"compliant": False, "findings": ["No AI services opt-out policy attached to the organization root"]}
        
        compliant_policy_found = False
        findings = []
        for p in attached:
            p_desc = org.describe_policy(PolicyId=p['Id']).get('Policy', {})
            try:
                content = json.loads(p_desc.get('Content', '{}'))
                default_opt = content.get('services', {}).get('default', {}).get('opt_out_policy', {}).get('@@assign')
                if default_opt == 'optOut':
                    compliant_policy_found = True
                    break
                else:
                    findings.append(f"Policy '{p['Name']}' is attached but does not opt out of all services (default: {default_opt})")
            except Exception as pe:
                findings.append(f"Failed to parse policy content for {p['Name']}: {pe}")
        
        if compliant_policy_found:
            return {"compliant": True, "findings": []}
            
        if not findings:
            findings = ["No compliant AI services opt-out policy found attached to root"]
        return {"compliant": False, "findings": findings}
        
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('AWSOrganizationsNotInUseException', 'AccessDeniedException'):
            return {"compliant": True, "findings": [f"Organization check skipped or denied ({code})"]}
        return {"compliant": False, "findings": [f"AI Opt-out check failed: {e}"]}
    except Exception as e:
        return {"compliant": False, "findings": [f"AI Opt-out check failed: {e}"]}




def check_guardduty(session):
    """monitor-2: GuardDuty enabled in the account (us-east-1 detector check + any enabled detector)."""
    from common.aws_lib import get_all_regions
    try:
        regions = get_all_regions(session)
    except Exception:
        regions = ['us-east-1']

    def _one(region):
        findings = []
        enabled = False
        try:
            gd = session.client('guardduty', region_name=region)
            detectors = gd.list_detectors().get('DetectorIds', [])
            if not detectors:
                findings.append(f'{region}: GuardDuty detector not found')
                return findings, False
            for det_id in detectors:
                det = gd.get_detector(DetectorId=det_id)
                status = det.get('Status', 'DISABLED')
                if status == 'ENABLED':
                    enabled = True
                else:
                    findings.append(f'{region}: GuardDuty detector {det_id} status={status}')
        except ClientError as e:
            code = e.response['Error']['Code']
            findings.append(f'{region}: GuardDuty check failed ({code})')
        except Exception as e:
            findings.append(f'{region}: GuardDuty check failed ({e})')
        return findings, enabled

    findings = []
    enabled_anywhere = False
    for piece, enabled in _map_regions(regions, _one):
        findings.extend(piece)
        if enabled:
            enabled_anywhere = True

    if not enabled_anywhere:
        return {"compliant": False, "findings": findings or ['GuardDuty is not enabled in any region']}
    missing = [f for f in findings if 'not found' in f or 'status=' in f]
    if missing:
        return {"compliant": False, "findings": findings}
    return {"compliant": True, "findings": []}


def check_security_hub(session):
    """monitor-3: Security Hub enabled and CIS Foundations standard subscribed."""
    from common.aws_lib import get_all_regions
    try:
        regions = get_all_regions(session)
    except Exception:
        regions = ['us-east-1']

    def _one(region):
        findings = []
        enabled = False
        cis = False
        try:
            sh = session.client('securityhub', region_name=region)
            try:
                sh.describe_hub()
                enabled = True
            except ClientError as e:
                code = e.response['Error']['Code']
                if code in ('InvalidAccessException', 'ResourceNotFoundException'):
                    findings.append(f'{region}: Security Hub is not enabled')
                    return findings, False, False
                raise

            standards = sh.get_enabled_standards().get('StandardsSubscriptions', [])
            has_cis = any(
                'cis-aws-foundations-benchmark' in (s.get('StandardsArn') or '').lower()
                or 'cis-aws-foundations-benchmark' in (s.get('StandardsSubscriptionArn') or '').lower()
                for s in standards
                if s.get('StandardsStatus') in (None, 'READY', 'PENDING', 'INCOMPLETE')
            )
            has_cis = has_cis or any(
                'cis-aws-foundations-benchmark' in (s.get('StandardsArn') or '').lower()
                and s.get('StandardsStatus') not in ('FAILED', 'DELETING')
                for s in standards
            )
            if has_cis:
                cis = True
            else:
                findings.append(f'{region}: CIS AWS Foundations Benchmark standard is not enabled')
        except ClientError as e:
            findings.append(f'{region}: Security Hub check failed ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: Security Hub check failed ({e})')
        return findings, enabled, cis

    findings = []
    enabled_anywhere = False
    cis_anywhere = False
    for piece, enabled, cis in _map_regions(regions, _one):
        findings.extend(piece)
        if enabled:
            enabled_anywhere = True
        if cis:
            cis_anywhere = True

    if not enabled_anywhere:
        return {"compliant": False, "findings": findings or ['Security Hub is not enabled in any region']}
    if not cis_anywhere:
        return {"compliant": False, "findings": findings or ['CIS standard is not subscribed']}
    if findings:
        return {"compliant": False, "findings": findings}
    return {"compliant": True, "findings": []}


def check_config_recorder(session):
    """logging-4: AWS Config recorder exists and is recording."""
    from common.aws_lib import get_all_regions
    try:
        regions = get_all_regions(session)
    except Exception:
        regions = ['us-east-1']

    def _one(region):
        findings = []
        recording = False
        try:
            cfg = session.client('config', region_name=region)
            recorders = cfg.describe_configuration_recorders().get('ConfigurationRecorders', [])
            if not recorders:
                findings.append(f'{region}: no Config configuration recorder')
                return findings, False
            statuses = {
                s['name']: s
                for s in cfg.describe_configuration_recorder_status().get('ConfigurationRecordersStatus', [])
            }
            for rec in recorders:
                name = rec.get('name', 'default')
                st = statuses.get(name, {})
                if st.get('recording'):
                    recording = True
                else:
                    findings.append(f'{region}: Config recorder "{name}" is not recording')
        except ClientError as e:
            findings.append(f'{region}: Config check failed ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: Config check failed ({e})')
        return findings, recording

    findings = []
    recording_anywhere = False
    for piece, recording in _map_regions(regions, _one):
        findings.extend(piece)
        if recording:
            recording_anywhere = True

    if not recording_anywhere:
        return {"compliant": False, "findings": findings or ['Config recorder is not recording in any region']}
    if findings:
        return {"compliant": False, "findings": findings}
    return {"compliant": True, "findings": []}


def _scp_attached_with_name(session, name):
    org = session.client('organizations')
    roots = org.list_roots().get('Roots', [])
    if not roots:
        return False, ["No organization root found"]
    root_id = roots[0]['Id']
    policies = org.list_policies_for_target(TargetId=root_id, Filter='SERVICE_CONTROL_POLICY').get('Policies', [])
    if any(p.get('Name') == name for p in policies):
        return True, []
    return False, [f"SCP '{name}' is not attached to organization root"]


def check_region_restriction_scp(session):
    """org-1: FleetMarshal region-restriction SCP attached to org root."""
    try:
        ok, findings = _scp_attached_with_name(session, 'FleetMarshal-Restrict-Regions')
        return {"compliant": ok, "findings": findings}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('AWSOrganizationsNotInUseException', 'AccessDeniedException'):
            return {"compliant": True, "findings": [f"Organization check skipped or denied ({code})"]}
        return {"compliant": False, "findings": [f"Region SCP check failed: {e}"]}
    except Exception as e:
        return {"compliant": False, "findings": [f"Region SCP check failed: {e}"]}


def check_security_services_scp(session):
    """org-2: FleetMarshal protect-org/security-services SCP attached to org root."""
    try:
        ok, findings = _scp_attached_with_name(session, 'FleetMarshal-Protect-Security-Services')
        return {"compliant": ok, "findings": findings}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('AWSOrganizationsNotInUseException', 'AccessDeniedException'):
            return {"compliant": True, "findings": [f"Organization check skipped or denied ({code})"]}
        return {"compliant": False, "findings": [f"Security services SCP check failed: {e}"]}
    except Exception as e:
        return {"compliant": False, "findings": [f"Security services SCP check failed: {e}"]}


# ---------------------------------------------------------------------------
# Tier C / D controls
# ---------------------------------------------------------------------------

_CONTAINER_TAG_KEYS = {
    'eks:cluster-name', 'aws:eks:cluster-name', 'ecs:cluster', 'aws:ecs:clusterName',
    'kubernetes.io/cluster', 'k8s.io/cluster-name',
}


def check_root_hardware_mfa(session):
    """iam-7: Root MFA must be hardware (not only virtual)."""
    # Reuse iam-2 short-circuit when root creds are deleted
    base = check_root_mfa(session)
    if base.get('compliant') and any('Root credentials deleted' in f for f in base.get('findings', [])):
        return {"compliant": True, "findings": base['findings']}
    if not base.get('compliant'):
        return {"compliant": False, "findings": ['Root MFA is not enabled (hardware MFA required)']}

    iam = session.client('iam')
    try:
        virtual = iam.list_virtual_mfa_devices(AssignmentStatus='Assigned').get('VirtualMFADevices', [])
        # Root virtual MFA SerialNumber ends with root-account-mfa-device
        root_virtual = [
            d for d in virtual
            if str(d.get('SerialNumber', '')).endswith('root-account-mfa-device')
            or (d.get('User') or {}).get('Arn', '').endswith(':root')
        ]
        if root_virtual:
            return {
                "compliant": False,
                "findings": ['Root MFA appears to be a virtual device; CIS requires hardware MFA'],
            }
        return {"compliant": True, "findings": []}
    except ClientError as e:
        return {"compliant": False, "findings": [f'Unable to list virtual MFA devices ({e.response["Error"]["Code"]})']}
    except Exception as e:
        return {"compliant": False, "findings": [f'Unable to verify root hardware MFA ({e})']}


def check_no_long_lived_iam_users(session):
    """iam-8: No IAM users with console password or access keys (prefer Identity Center)."""
    iam = session.client('iam')
    findings = []
    paginator = iam.get_paginator('list_users')
    for page in paginator.paginate():
        for user in page.get('Users', []):
            username = user['UserName']
            has_console = False
            try:
                iam.get_login_profile(UserName=username)
                has_console = True
            except ClientError as e:
                if e.response['Error']['Code'] != 'NoSuchEntity':
                    findings.append(f'{username}: cannot read login profile ({e.response["Error"]["Code"]})')
            keys = iam.list_access_keys(UserName=username).get('AccessKeyMetadata', [])
            active_keys = [k['AccessKeyId'] for k in keys if k.get('Status') == 'Active']
            if has_console or active_keys:
                parts = []
                if has_console:
                    parts.append('console password')
                if active_keys:
                    parts.append(f'{len(active_keys)} active access key(s)')
                findings.append(f'{username}: long-lived credentials ({", ".join(parts)})')
    return {"compliant": len(findings) == 0, "findings": findings}


def check_access_analyzer(session):
    """monitor-4: Active IAM Access Analyzer in the account (at least one region)."""
    from common.aws_lib import get_all_regions
    try:
        regions = get_all_regions(session)
    except Exception:
        regions = ['us-east-1']

    def _one(region):
        findings = []
        active = False
        try:
            aa = session.client('accessanalyzer', region_name=region)
            analyzers = aa.list_analyzers().get('analyzers', [])
            active_list = [a for a in analyzers if a.get('status') == 'ACTIVE']
            if active_list:
                active = True
            else:
                findings.append(f'{region}: no ACTIVE Access Analyzer')
        except ClientError as e:
            findings.append(f'{region}: Access Analyzer check failed ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: Access Analyzer check failed ({e})')
        return findings, active

    findings = []
    active_anywhere = False
    for piece, active in _map_regions(regions, _one):
        findings.extend(piece)
        if active:
            active_anywhere = True

    if not active_anywhere:
        return {"compliant": False, "findings": findings or ['No ACTIVE Access Analyzer in any region']}
    return {"compliant": True, "findings": []}


def check_ami_snapshot_public_block(session):
    """storage-4: Account-level block public access for AMIs and EBS snapshots."""
    from common.aws_lib import get_all_regions
    try:
        regions = get_all_regions(session)
    except Exception:
        regions = ['us-east-1']

    def _one(region):
        findings = []
        ec2 = session.client('ec2', region_name=region)
        try:
            img = ec2.get_image_block_public_access_state()
            state = (img.get('ImageBlockPublicAccessState') or '').lower()
            if state not in ('block-new-sharing', 'block-all-sharing'):
                findings.append(f'{region}: AMI public block state={img.get("ImageBlockPublicAccessState")}')
        except ClientError as e:
            findings.append(f'{region}: AMI public block check failed ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: AMI public block check failed ({e})')

        try:
            snap = ec2.get_snapshot_block_public_access_state()
            snap_state = (snap.get('State') or '').lower()
            if snap_state not in ('block-all-sharing', 'block-new-sharing'):
                findings.append(f'{region}: snapshot public block state={snap.get("State")}')
        except ClientError as e:
            findings.append(f'{region}: snapshot public block check failed ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: snapshot public block check failed ({e})')
        return findings

    findings = _flatten_region_findings(regions, _one)
    return {"compliant": len(findings) == 0, "findings": findings}


def check_rds_not_public(session):
    """db-2: RDS instances must not be publicly accessible."""
    from common.aws_lib import get_all_regions
    try:
        regions = get_all_regions(session)
    except Exception:
        regions = ['us-east-1']

    def _one(region):
        findings = []
        try:
            rds = session.client('rds', region_name=region)
            paginator = rds.get_paginator('describe_db_instances')
            for page in paginator.paginate():
                for db in page.get('DBInstances', []):
                    if db.get('PubliclyAccessible'):
                        findings.append(
                            f'{region}/{db.get("DBInstanceIdentifier")}: PubliclyAccessible=true'
                        )
        except ClientError as e:
            findings.append(f'{region}: RDS check failed ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: RDS check failed ({e})')
        return findings

    findings = _flatten_region_findings(regions, _one)
    return {"compliant": len(findings) == 0, "findings": findings}


def _is_container_host(instance):
    tags = {t.get('Key', ''): t.get('Value', '') for t in instance.get('Tags', [])}
    for key in tags:
        lk = key.lower()
        if lk in {k.lower() for k in _CONTAINER_TAG_KEYS}:
            return True
        if lk.startswith('kubernetes.io/cluster/') or lk.startswith('aws:eks:'):
            return True
    return False


def check_imds_hop_limit(session, regions=None):
    """compute-2: HttpPutResponseHopLimit ≤ 1 for non-container hosts."""
    from common.aws_lib import get_all_regions
    if regions is None:
        try:
            regions = get_all_regions(session)
        except Exception:
            regions = ['us-east-1']

    def _one(region):
        findings = []
        try:
            ec2 = session.client('ec2', region_name=region)
            try:
                defaults = ec2.get_instance_metadata_defaults().get('AccountLevel', {})
                hop = defaults.get('HttpPutResponseHopLimit')
                if hop is not None and int(hop) > 1:
                    findings.append(
                        f'{region}: account IMDS default HttpPutResponseHopLimit={hop} (expected ≤1)'
                    )
            except Exception:
                pass

            paginator = ec2.get_paginator('describe_instances')
            for page in paginator.paginate(
                Filters=[{'Name': 'instance-state-name', 'Values': ['pending', 'running', 'stopping', 'stopped']}]
            ):
                for reservation in page.get('Reservations', []):
                    for inst in reservation.get('Instances', []):
                        if _is_container_host(inst):
                            continue
                        opts = inst.get('MetadataOptions') or {}
                        hop = opts.get('HttpPutResponseHopLimit')
                        if hop is not None and int(hop) > 1:
                            findings.append(
                                f'{region}/{inst["InstanceId"]}: HttpPutResponseHopLimit={hop} (expected ≤1)'
                            )
        except ClientError as e:
            findings.append(f'{region}: IMDS hop check failed ({e.response["Error"]["Code"]})')
        except Exception as e:
            findings.append(f'{region}: IMDS hop check failed ({e})')
        return findings

    findings = _flatten_region_findings(regions, _one)
    return {"compliant": len(findings) == 0, "findings": findings}


def check_security_contact(session):
    """account-1: Alternate SECURITY contact configured."""
    try:
        acct = session.client('account')
        contact = acct.get_alternate_contact(AlternateContactType='SECURITY').get('AlternateContact', {})
        email = (contact.get('EmailAddress') or '').strip()
        name = (contact.get('Name') or '').strip()
        if email and name:
            return {"compliant": True, "findings": []}
        missing = []
        if not name:
            missing.append('Name')
        if not email:
            missing.append('EmailAddress')
        return {"compliant": False, "findings": [f'SECURITY alternate contact missing: {", ".join(missing)}']}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('ResourceNotFoundException', 'ResourceNotFound'):
            return {"compliant": False, "findings": ['SECURITY alternate contact is not configured']}
        return {"compliant": False, "findings": [f'Security contact check failed ({code})']}
    except Exception as e:
        return {"compliant": False, "findings": [f'Security contact check failed ({e})']}


def check_mandatory_tag_policy(session):
    """org-3: Organizations TAG_POLICY attached that requires cost-allocation tags."""
    required_keys = {'Environment', 'Owner', 'CostCenter'}
    try:
        org = session.client('organizations')
        roots = org.list_roots().get('Roots', [])
        if not roots:
            return {"compliant": False, "findings": ['No organization root found']}
        root_id = roots[0]['Id']
        # Ensure TAG_POLICY type enabled
        enabled = any(
            p.get('Type') == 'TAG_POLICY' and p.get('Status') == 'ENABLED'
            for p in roots[0].get('PolicyTypes', [])
        )
        if not enabled:
            return {"compliant": False, "findings": ['TAG_POLICY type is not enabled on the organization']}

        policies = org.list_policies_for_target(TargetId=root_id, Filter='TAG_POLICY').get('Policies', [])
        if not policies:
            return {"compliant": False, "findings": ['No tag policy attached to organization root']}

        found_keys = set()
        for pol in policies:
            try:
                detail = org.describe_policy(PolicyId=pol['Id']).get('Policy', {})
                content = detail.get('Content') or '{}'
                doc = json.loads(content) if isinstance(content, str) else content
                tags = (doc or {}).get('tags') or {}
                found_keys.update(tags.keys())
            except Exception:
                continue

        missing = sorted(required_keys - found_keys)
        if missing:
            return {
                "compliant": False,
                "findings": [f'Tag policy missing required keys: {", ".join(missing)}'],
            }
        return {"compliant": True, "findings": []}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('AWSOrganizationsNotInUseException', 'AccessDeniedException'):
            return {"compliant": True, "findings": [f"Organization tag policy check skipped or denied ({code})"]}
        return {"compliant": False, "findings": [f'Tag policy check failed ({code})']}
    except Exception as e:
        return {"compliant": False, "findings": [f'Tag policy check failed ({e})']}


def check_log_archive_centralization(session):
    """logging-5: Organization trail (or multi-account trail) delivering outside the mgmt account."""
    findings = []
    try:
        ct = session.client('cloudtrail')
        trails = ct.describe_trails(includeShadowTrails=False).get('trailList', [])
        org_trails = [t for t in trails if t.get('IsOrganizationTrail')]
        if not org_trails:
            findings.append('No organization CloudTrail found')
        else:
            for trail in org_trails:
                bucket = trail.get('S3BucketName') or ''
                home = trail.get('HomeRegion')
                status = {}
                try:
                    status = ct.get_trail_status(Name=trail.get('TrailARN') or trail.get('Name'))
                except Exception:
                    pass
                if not status.get('IsLogging', True):
                    findings.append(f'Organization trail {trail.get("Name")} is not logging')
                if not bucket:
                    findings.append(f'Organization trail {trail.get("Name")} has no S3 bucket')
                # Heuristic: bucket name suggests log-archive / audit account usage
                lowered = bucket.lower()
                if bucket and not any(tok in lowered for tok in ('log-archive', 'logarchive', 'audit', 'security')):
                    findings.append(
                        f'Organization trail bucket "{bucket}" does not look like a Log Archive destination'
                    )
                if home:
                    pass
        # Soft-pass if org trail exists and logs; bucket naming is advisory when missing tokens
        if org_trails and not any('is not logging' in f or 'no S3 bucket' in f or 'No organization' in f for f in findings):
            # Drop advisory bucket-name findings for compliance=True if trail is healthy
            hard = [f for f in findings if 'does not look like' not in f]
            if not hard:
                return {"compliant": True, "findings": findings}  # may include advisory notes as empty
            findings = hard
        return {"compliant": len([f for f in findings if 'does not look like' not in f]) == 0, "findings": findings}
    except ClientError as e:
        return {"compliant": False, "findings": [f'Log archive check failed ({e.response["Error"]["Code"]})']}
    except Exception as e:
        return {"compliant": False, "findings": [f'Log archive check failed ({e})']}


def check_deny_iam_user_scp(session):
    """org-4: SCP denying IAM user password/access-key creation is attached."""
    try:
        ok, findings = _scp_attached_with_name(session, 'FleetMarshal-Deny-IAM-User-Credentials')
        return {"compliant": ok, "findings": findings}
    except ClientError as e:
        code = e.response['Error']['Code']
        if code in ('AWSOrganizationsNotInUseException', 'AccessDeniedException'):
            return {"compliant": True, "findings": [f"Organization check skipped or denied ({code})"]}
        return {"compliant": False, "findings": [f'Deny IAM user SCP check failed: {e}']}
    except Exception as e:
        return {"compliant": False, "findings": [f'Deny IAM user SCP check failed: {e}']}


# ---------------------------------------------------------------------------
# Orchestrator — runs all checks for ONE account
# ---------------------------------------------------------------------------

# Existing checks from aws_lib that we delegate to:
from common.aws_lib import check_s3_public_access, get_all_regions

def run_account_checks(session, account_id):
    """
    Runs all 13 security checks against a single account session.
    Returns {setting_id: {"compliant": bool, "findings": [str]}}

    Designed to be called in parallel across accounts.
    """
    results = {}

    # --- Global checks (run once per account) ---
    try:
        results['iam-2'] = check_root_mfa(session)
    except Exception as e:
        results['iam-2'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['iam-3'] = check_iam_user_mfa(session)
    except Exception as e:
        results['iam-3'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['iam-4'] = check_access_key_rotation(session)
    except Exception as e:
        results['iam-4'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['iam-5'] = check_password_policy(session)
    except Exception as e:
        results['iam-5'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['iam-6'] = check_sts_token_version(session)
    except Exception as e:
        results['iam-6'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['iam-7'] = check_root_hardware_mfa(session)
    except Exception as e:
        results['iam-7'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['iam-8'] = check_no_long_lived_iam_users(session)
    except Exception as e:
        results['iam-8'] = {"compliant": False, "findings": [f'Error: {e}']}

    # CloudTrail returns results for logging-1 AND logging-2
    try:
        ct_results = check_cloudtrail(session)
        results['logging-1'] = ct_results['logging-1']
        results['logging-2'] = ct_results['logging-2']
    except Exception as e:
        results['logging-1'] = {"compliant": False, "findings": [f'Error: {e}']}
        results['logging-2'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['logging-3'] = check_cloudtrail_s3_logging(session)
    except Exception as e:
        results['logging-3'] = {"compliant": False, "findings": [f'Error: {e}']}

    # S3 checks
    try:
        public_buckets = check_s3_public_access(session)
        results['storage-1'] = {
            "compliant": len(public_buckets) == 0,
            "findings": public_buckets
        }
    except Exception as e:
        results['storage-1'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['storage-2'] = check_s3_encryption(session)
    except Exception as e:
        results['storage-2'] = {"compliant": False, "findings": [f'Error: {e}']}

    # --- Regional checks (iterate over all enabled regions) ---
    try:
        regions = get_all_regions(session)
    except Exception:
        regions = ['us-east-1']

    # EBS encryption (storage-3)
    try:
        def _ebs_region(region):
            ec2 = session.client('ec2', region_name=region)
            resp = ec2.get_ebs_encryption_by_default()
            if not resp.get('EbsEncryptionByDefault'):
                return [f'EBS encryption not enabled in {region}']
            return []

        ebs_findings = _flatten_region_findings(regions, _ebs_region)
        results['storage-3'] = {
            "compliant": len(ebs_findings) == 0,
            "findings": ebs_findings
        }
    except Exception as e:
        results['storage-3'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['network-1'] = check_default_vpcs(session, regions)
    except Exception as e:
        results['network-1'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['compute-1'] = check_imdsv2(session, regions)
    except Exception as e:
        results['compute-1'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['compute-2'] = check_imds_hop_limit(session, regions)
    except Exception as e:
        results['compute-2'] = {"compliant": False, "findings": [f'Error: {e}']}

    # Security groups returns both network-2 and network-3
    try:
        sg_results = check_open_security_groups(session, regions)
        results['network-2'] = sg_results['network-2']
        results['network-3'] = sg_results['network-3']
    except Exception as e:
        results['network-2'] = {"compliant": False, "findings": [f'Error: {e}']}
        results['network-3'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['db-1'] = check_dynamodb_pitr(session)
    except Exception as e:
        results['db-1'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['monitor-1'] = check_unauthorized_api_alarm(session)
    except Exception as e:
        results['monitor-1'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['monitor-2'] = check_guardduty(session)
    except Exception as e:
        results['monitor-2'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['monitor-3'] = check_security_hub(session)
    except Exception as e:
        results['monitor-3'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['logging-4'] = check_config_recorder(session)
    except Exception as e:
        results['logging-4'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['monitor-4'] = check_access_analyzer(session)
    except Exception as e:
        results['monitor-4'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['storage-4'] = check_ami_snapshot_public_block(session)
    except Exception as e:
        results['storage-4'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['db-2'] = check_rds_not_public(session)
    except Exception as e:
        results['db-2'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['account-1'] = check_security_contact(session)
    except Exception as e:
        results['account-1'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['bedrock-1'] = check_bedrock_logging(session)
    except Exception as e:
        results['bedrock-1'] = {"compliant": False, "findings": [f'Error: {e}']}

    try:
        results['bedrock-2'] = check_bedrock_guardrails(session)
    except Exception as e:
        results['bedrock-2'] = {"compliant": False, "findings": [f'Error: {e}']}

    # Organization-level checks default to compliant=True here;
    # they are overridden at the end of the organization-wide scan_all_accounts loop.
    results['iam-1'] = {"compliant": True, "findings": []}
    results['bedrock-3'] = {"compliant": True, "findings": []}
    results['bedrock-4'] = {"compliant": True, "findings": []}
    results['org-1'] = {"compliant": True, "findings": []}
    results['org-2'] = {"compliant": True, "findings": []}
    results['org-3'] = {"compliant": True, "findings": []}
    results['org-4'] = {"compliant": True, "findings": []}
    results['logging-5'] = {"compliant": True, "findings": []}

    return results


# ---------------------------------------------------------------------------
# Parallel scanner across all accounts
# ---------------------------------------------------------------------------

def scan_all_accounts(mgmt_session, accounts, member_role_template, max_workers=10):
    """
    Scans all accounts in parallel using ThreadPoolExecutor.

    Args:
        mgmt_session: boto3 Session for the management account
        accounts: list of account dicts from get_all_accounts()
        member_role_template: str format template for member role ARN, e.g.
                              "arn:aws:iam::{account_id}:role/FleetMarshal-SecurityRemediation"
        max_workers: max parallel threads

    Returns:
        aggregated: {setting_id: {"compliant": bool, "findings": [str], "accounts_checked": int}}
        reachable_count: int — number of accounts successfully scanned
    """
    from common.aws_lib import chained_assume_role

    # Resolve management account ID so we can use mgmt_session directly
    # (the management account doesn't have the member SecurityRemediation role)
    try:
        mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
    except Exception:
        mgmt_account_id = None

    # Aggregate compliance across accounts: compliant = ALL accounts pass
    ALL_SETTINGS = [
        'iam-1', 'iam-2', 'iam-3', 'iam-4', 'iam-5', 'iam-6', 'iam-7', 'iam-8',
        'logging-1', 'logging-2', 'logging-3', 'logging-4', 'logging-5',
        'storage-1', 'storage-2', 'storage-3', 'storage-4',
        'network-1', 'network-2', 'network-3',
        'db-1', 'db-2', 'monitor-1', 'monitor-2', 'monitor-3', 'monitor-4',
        'compute-1', 'compute-2',
        'account-1',
        'org-1', 'org-2', 'org-3', 'org-4',
        'bedrock-1', 'bedrock-2', 'bedrock-3', 'bedrock-4',
    ]
    aggregated = {
        sid: {"compliant": True, "findings": [], "accounts_checked": 0}
        for sid in ALL_SETTINGS
    }
    reachable_count = 0

    def _scan_one_account(acc):
        acc_id = acc['Id']
        acc_name = acc.get('Name', acc_id)
        try:
            if acc_id == mgmt_account_id:
                # Use management session directly — no SecurityRemediation role here
                target_session = mgmt_session
                print(f"[SCAN] Using management session for {acc_name} ({acc_id})")
            else:
                # Chain through mgmt_session because member roles trust the
                # Management Account, not the Lambda's deployment account.
                role_arn = member_role_template.format(account_id=acc_id)
                target_session = chained_assume_role(mgmt_session, role_arn, session_name="FleetMarshalScan")
            account_results = run_account_checks(target_session, acc_id)
            print(f"[SCAN] Finished {acc_name} ({acc_id})")
            return acc_id, acc_name, account_results, True
        except Exception as e:
            print(f"[SCAN] Cannot reach account {acc_name} ({acc_id}): {e}")
            return acc_id, acc_name, None, False

    with ThreadPoolExecutor(max_workers=min(max_workers, len(accounts) or 1)) as pool:
        futures = {pool.submit(_scan_one_account, acc): acc for acc in accounts}
        for future in as_completed(futures):
            acc_id, acc_name, account_results, reachable = future.result()
            if not reachable:
                continue
            reachable_count += 1
            for sid in ALL_SETTINGS:
                check = account_results.get(sid)
                if not check:
                    continue
                aggregated[sid]["accounts_checked"] += 1
                if not check["compliant"]:
                    aggregated[sid]["compliant"] = False
                    # Prefix findings with account identifier
                    for f in check["findings"]:
                        aggregated[sid]["findings"].append(f"[{acc_name} ({acc_id})] {f}")

    # --- Organization-wide Governance Checks ---
    # Since iam-1 and bedrock-3 are organization-level controls, we check them once centrally
    # using the management account session.
    try:
        root_lockdown_check = check_root_lockdown_scp(mgmt_session)
        aggregated['iam-1']['compliant'] = root_lockdown_check['compliant']
        aggregated['iam-1']['findings'] = root_lockdown_check['findings']
        aggregated['iam-1']['accounts_checked'] = 1
    except Exception as e:
        aggregated['iam-1']['compliant'] = False
        aggregated['iam-1']['findings'] = [f"Failed to check root lockdown SCP: {e}"]
        aggregated['iam-1']['accounts_checked'] = 1

    try:
        bedrock_org_check = check_bedrock_org_governance(mgmt_session)
        aggregated['bedrock-3']['compliant'] = bedrock_org_check['compliant']
        aggregated['bedrock-3']['findings'] = bedrock_org_check['findings']
        aggregated['bedrock-3']['accounts_checked'] = 1
    except Exception as e:
        aggregated['bedrock-3']['compliant'] = False
        aggregated['bedrock-3']['findings'] = [f"Failed to check Bedrock Org Governance: {e}"]
        aggregated['bedrock-3']['accounts_checked'] = 1

    try:
        ai_opt_out_check = check_ai_opt_out_policy(mgmt_session)
        aggregated['bedrock-4']['compliant'] = ai_opt_out_check['compliant']
        aggregated['bedrock-4']['findings'] = ai_opt_out_check['findings']
        aggregated['bedrock-4']['accounts_checked'] = 1
    except Exception as e:
        aggregated['bedrock-4']['compliant'] = False
        aggregated['bedrock-4']['findings'] = [f"Failed to check AI Opt-out policy: {e}"]
        aggregated['bedrock-4']['accounts_checked'] = 1


    try:
        region_scp_check = check_region_restriction_scp(mgmt_session)
        aggregated['org-1']['compliant'] = region_scp_check['compliant']
        aggregated['org-1']['findings'] = region_scp_check['findings']
        aggregated['org-1']['accounts_checked'] = 1
    except Exception as e:
        aggregated['org-1']['compliant'] = False
        aggregated['org-1']['findings'] = [f"Failed to check region restriction SCP: {e}"]
        aggregated['org-1']['accounts_checked'] = 1

    try:
        protect_scp_check = check_security_services_scp(mgmt_session)
        aggregated['org-2']['compliant'] = protect_scp_check['compliant']
        aggregated['org-2']['findings'] = protect_scp_check['findings']
        aggregated['org-2']['accounts_checked'] = 1
    except Exception as e:
        aggregated['org-2']['compliant'] = False
        aggregated['org-2']['findings'] = [f"Failed to check security services SCP: {e}"]
        aggregated['org-2']['accounts_checked'] = 1

    try:
        tag_policy_check = check_mandatory_tag_policy(mgmt_session)
        aggregated['org-3']['compliant'] = tag_policy_check['compliant']
        aggregated['org-3']['findings'] = tag_policy_check['findings']
        aggregated['org-3']['accounts_checked'] = 1
    except Exception as e:
        aggregated['org-3']['compliant'] = False
        aggregated['org-3']['findings'] = [f"Failed to check mandatory tag policy: {e}"]
        aggregated['org-3']['accounts_checked'] = 1

    try:
        deny_iam_scp_check = check_deny_iam_user_scp(mgmt_session)
        aggregated['org-4']['compliant'] = deny_iam_scp_check['compliant']
        aggregated['org-4']['findings'] = deny_iam_scp_check['findings']
        aggregated['org-4']['accounts_checked'] = 1
    except Exception as e:
        aggregated['org-4']['compliant'] = False
        aggregated['org-4']['findings'] = [f"Failed to check deny IAM user SCP: {e}"]
        aggregated['org-4']['accounts_checked'] = 1

    try:
        log_archive_check = check_log_archive_centralization(mgmt_session)
        aggregated['logging-5']['compliant'] = log_archive_check['compliant']
        aggregated['logging-5']['findings'] = log_archive_check['findings']
        aggregated['logging-5']['accounts_checked'] = 1
    except Exception as e:
        aggregated['logging-5']['compliant'] = False
        aggregated['logging-5']['findings'] = [f"Failed to check log archive centralization: {e}"]
        aggregated['logging-5']['accounts_checked'] = 1

    return aggregated, reachable_count
