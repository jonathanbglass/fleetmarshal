"""
Preview / impact catalog for every approved setting.

_dry_run_preview keeps rich custom branches (EBS volume counts, SCP copy, etc.).
Anything not handled there dispatches here so Compliance Details never shows
"No preview available for {id}". Impact uses the same specs when a dedicated
ASSESSMENT_HANDLERS entry does not exist.
"""
from common import scanners as scanner_mod
from common.aws_lib import chained_assume_role, get_all_regions

# Org-scoped controls — run once on the management session.
ORG_PREVIEW_SPECS = {
    'iam-1': {
        'scanner': 'check_root_lockdown_scp',
        'action': "SCP 'FleetMarshal-Root-Lockdown' will be created/updated and attached to Organization Root",
        'impact': 'Root user sign-in will be effectively disabled for all member accounts',
    },
    'bedrock-3': {
        'scanner': 'check_bedrock_org_governance',
        'action': 'No organization BEDROCK_POLICY or guardrail SCP found',
        'scan_only': (
            'FleetMarshal does not auto-create organization Bedrock policies. '
            'Enable BEDROCK_POLICY or attach an SCP that requires GuardrailIdentifier.'
        ),
        'guidance': 'Configure this in AWS Organizations from the management account.',
        'awsDocUrl': 'https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html',
        'awsDocLabel': 'Bedrock Guardrails',
    },
    'bedrock-4': {
        'scanner': 'check_ai_opt_out_policy',
        'action': "AISERVICES_OPT_OUT_POLICY 'FleetMarshal-AI-Opt-Out' will be enabled and attached to Organization Root",
        'impact': 'AI model training opt-out will be enforced for all member accounts',
    },
    'org-1': {
        'scanner': 'check_region_restriction_scp',
        'action': "SCP 'FleetMarshal-Restrict-Regions' will be created/updated and attached to Organization Root",
    },
    'org-2': {
        'scanner': 'check_security_services_scp',
        'action': "SCP 'FleetMarshal-Protect-Security-Services' will be created/updated and attached to Organization Root",
    },
    'org-3': {
        'scanner': 'check_mandatory_tag_policy',
        'action': "TAG_POLICY 'FleetMarshal-Mandatory-Cost-Tags' will be created/updated and attached to Organization Root",
    },
    'org-4': {
        'scanner': 'check_deny_iam_user_scp',
        'action': "SCP 'FleetMarshal-Deny-IAM-User-Credentials' will be created/updated and attached to Organization Root",
    },
    'logging-5': {
        'scanner': 'check_log_archive_centralization',
        'action': 'Organization CloudTrail is not delivering to a Log Archive pattern',
        'scan_only': (
            'Creating an organization trail and Log Archive bucket is a multi-account design choice. '
            'FleetMarshal does not auto-create it.'
        ),
        'guidance': 'Use a dedicated Log Archive account and an organization trail, as in Control Tower.',
        'awsDocUrl': 'https://docs.aws.amazon.com/controltower/latest/userguide/how-control-tower-works.html',
        'awsDocLabel': 'Control Tower Log Archive',
    },
}

# Per-account scanners. needs_regions: pass get_all_regions() as the second arg.
# result_key: scanner returns {setting_id: result} (CloudTrail, SSH/RDP).
ACCOUNT_PREVIEW_SPECS = {
    'iam-2': {
        'scanner': 'check_root_mfa',
        'action': 'Root account does not have MFA enabled',
        'scan_only': (
            'FleetMarshal cannot enroll root MFA. Sign in as root and enable MFA, '
            'or delete root credentials on member accounts (then this check PASSes).'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/IAM/latest/UserGuide/id_root-user.html',
        'awsDocLabel': 'Root user MFA',
    },
    'iam-3': {
        'scanner': 'check_iam_user_mfa',
        'action': 'Console IAM users missing MFA',
        'scan_only': 'FleetMarshal cannot enroll MFA devices for IAM users.',
        'guidance': 'Each console user must add a virtual or hardware MFA device themselves.',
        'awsDocUrl': 'https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable.html',
        'awsDocLabel': 'Enable MFA for IAM users',
    },
    'iam-4': {
        'scanner': 'check_access_key_rotation',
        'action': 'IAM access keys older than 90 days',
        'scan_only': (
            'FleetMarshal does not rotate or delete access keys automatically — that can break workloads. '
            'Rotate keys in IAM, then deactivate the old key.'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_access-keys.html',
        'awsDocLabel': 'Rotate access keys',
    },
    'iam-5': {
        'scanner': 'check_password_policy',
        'action': 'Password policy will be updated to require uppercase characters',
    },
    'iam-6': {
        'scanner': 'check_sts_token_version',
        'action': 'STS global endpoint token version will be set to v2Token',
    },
    'iam-7': {
        'scanner': 'check_root_hardware_mfa',
        'action': 'Root MFA is missing or is a virtual device (hardware MFA required)',
        'scan_only': (
            'Hardware MFA for the root user must be enrolled in the AWS console. '
            'FleetMarshal cannot attach a hardware token on your behalf.'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable_virtual.html',
        'awsDocLabel': 'Root MFA',
    },
    'iam-8': {
        'scanner': 'check_no_long_lived_iam_users',
        'action': 'IAM users with console passwords or access keys',
        'scan_only': (
            'FleetMarshal does not delete IAM users. Move teams to IAM Identity Center, '
            'then remove long-lived credentials.'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/singlesignon/latest/userguide/what-is.html',
        'awsDocLabel': 'IAM Identity Center',
    },
    'logging-1': {
        'scanner': 'check_cloudtrail',
        'result_key': 'logging-1',
        'action': 'Multi-region trail will be created/updated',
    },
    'logging-2': {
        'scanner': 'check_cloudtrail',
        'result_key': 'logging-2',
        'action': 'Log file validation will be enabled',
    },
    'logging-3': {
        'scanner': 'check_cloudtrail_s3_logging',
        'action': 'S3 access logging will be enabled on CloudTrail buckets',
    },
    'logging-4': {
        'scanner': 'check_config_recorder',
        'action': 'AWS Config recorder will be created/started',
    },
    'storage-2': {
        'scanner': 'check_s3_encryption',
        'action': 'AES256 encryption will be applied',
    },
    'network-1': {
        'scanner': 'check_default_vpcs',
        'needs_regions': True,
        'action': 'Default VPCs present',
        'scan_only': (
            'Deleting default VPCs is destructive (subnets, IGW, DHCP options). '
            'FleetMarshal does not delete them. Remove unused default VPCs in the console after review.'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/vpc/latest/userguide/default-vpc.html',
        'awsDocLabel': 'Default VPC',
    },
    'network-2': {
        'scanner': 'check_open_security_groups',
        'needs_regions': True,
        'result_key': 'network-2',
        'action': 'Security groups allow SSH (22) from the public internet',
        'scan_only': (
            'FleetMarshal does not auto-revoke security group rules. '
            'Restrict 0.0.0.0/0 on port 22 after confirming admin access paths.'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/working-with-security-groups.html',
        'awsDocLabel': 'Security groups',
    },
    'network-3': {
        'scanner': 'check_open_security_groups',
        'needs_regions': True,
        'result_key': 'network-3',
        'action': 'Security groups allow RDP (3389) from the public internet',
        'scan_only': (
            'FleetMarshal does not auto-revoke security group rules. '
            'Restrict 0.0.0.0/0 on port 3389 after confirming admin access paths.'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/working-with-security-groups.html',
        'awsDocLabel': 'Security groups',
    },
    'db-1': {
        'scanner': 'check_dynamodb_pitr',
        'action': 'PITR will be enabled',
    },
    'db-2': {
        'scanner': 'check_rds_not_public',
        'action': 'RDS instances are publicly accessible',
        'scan_only': (
            'Setting PubliclyAccessible=false can break clients that reach RDS over the internet. '
            'FleetMarshal does not flip this automatically. Move access into the VPC, then disable public access.'
        ),
        'awsDocUrl': 'https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_VPC.WorkingWithRDSInstanceinaVPC.html',
        'awsDocLabel': 'RDS in a VPC',
    },
    'monitor-1': {
        'scanner': 'check_unauthorized_api_alarm',
        'action': 'Metric filter and CloudWatch alarm will be created',
    },
    'monitor-2': {
        'scanner': 'check_guardduty',
        'action': 'GuardDuty will be enabled in all regions',
    },
    'monitor-3': {
        'scanner': 'check_security_hub',
        'action': 'Security Hub and CIS Foundations standard will be enabled',
    },
    'monitor-4': {
        'scanner': 'check_access_analyzer',
        'action': 'IAM Access Analyzer (ACCOUNT) will be created in us-east-1',
    },
    'storage-4': {
        'scanner': 'check_ami_snapshot_public_block',
        'action': 'AMI and EBS snapshot block-public-access will be enabled in all regions',
    },
    'compute-1': {
        'scanner': 'check_imdsv2',
        'needs_regions': True,
        'action': 'Account IMDS defaults and non-compliant instances will require IMDSv2',
    },
    'compute-2': {
        'scanner': 'check_imds_hop_limit',
        'needs_regions': True,
        'action': 'IMDS hop limit will be set to 1 for non-container hosts',
    },
    'account-1': {
        'scanner': 'check_security_contact',
        'action': 'SECURITY alternate contact will be set',
    },
    'bedrock-1': {
        'scanner': 'check_bedrock_logging',
        'action': 'Bedrock model invocation logging is not configured',
        'scan_only': (
            'FleetMarshal cannot enable Bedrock logging automatically — you must choose a '
            'CloudWatch log group and/or S3 bucket destination in each account.'
        ),
        'guidance': 'Turn on model invocation logging in the Amazon Bedrock console (and replicate in regions you use).',
        'awsDocUrl': 'https://docs.aws.amazon.com/bedrock/latest/userguide/model-invocation-logging.html',
        'awsDocLabel': 'Bedrock model invocation logging',
    },
    'bedrock-2': {
        'scanner': 'check_bedrock_guardrails',
        'action': 'No Bedrock Guardrails configured',
        'scan_only': (
            'Guardrail content filters and denied topics are policy choices. '
            'FleetMarshal does not create a default Guardrail.'
        ),
        'guidance': 'Create at least one Guardrail in Amazon Bedrock, then attach it to model invocations.',
        'awsDocUrl': 'https://docs.aws.amazon.com/bedrock/latest/userguide/guardrails.html',
        'awsDocLabel': 'Bedrock Guardrails',
    },
}

# storage-1 uses aws_lib.check_s3_public_access (not scanners.check_*).
# storage-3 has a custom EBS volume inventory. Both stay custom in remediation.py.
CUSTOM_ONLY_PREVIEW_IDS = frozenset({'storage-1', 'storage-3'})


def all_preview_setting_ids():
    return CUSTOM_ONLY_PREVIEW_IDS | frozenset(ACCOUNT_PREVIEW_SPECS) | frozenset(ORG_PREVIEW_SPECS)


def _resolve_scanner(name):
    fn = getattr(scanner_mod, name, None)
    if not fn:
        raise ValueError(f'Unknown scanner {name}')
    return fn


def _account_session(mgmt_session, mgmt_account_id, acc_id):
    if acc_id == mgmt_account_id:
        return mgmt_session
    return chained_assume_role(
        mgmt_session,
        f'arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation',
        session_name='DryRunPreview',
    )


def _run_scanner(spec, session):
    fn = _resolve_scanner(spec['scanner'])
    if spec.get('needs_regions'):
        raw = fn(session, get_all_regions(session))
    else:
        raw = fn(session)
    key = spec.get('result_key')
    return raw[key] if key else raw


def _notice_row(spec):
    row = {}
    if spec.get('scan_only'):
        row['action'] = spec['scan_only']
    elif spec.get('action'):
        row['action'] = spec['action']
    if spec.get('impact'):
        row['impact'] = spec['impact']
    if spec.get('guidance'):
        row['guidance'] = spec['guidance']
    if spec.get('awsDocUrl'):
        row['awsDocUrl'] = spec['awsDocUrl']
        row['awsDocLabel'] = spec.get('awsDocLabel')
    return row


def build_preview(setting_id, mgmt_session, mgmt_account_id, accounts, log):
    """Return preview rows for a catalogued setting (never the generic fallback)."""
    preview = []
    if setting_id in ORG_PREVIEW_SPECS:
        spec = ORG_PREVIEW_SPECS[setting_id]
        notice = _notice_row(spec)
        if spec.get('scan_only') and notice:
            preview.append(notice)
        try:
            result = _run_scanner(spec, mgmt_session)
            if not result.get('compliant'):
                preview.append({
                    'action': spec['action'],
                    'findings': (result.get('findings') or [])[:50],
                    'impact': spec.get('impact'),
                })
            elif spec.get('scan_only'):
                preview.append({'action': 'No gaps found for this organization-level control.'})
            elif not preview and spec.get('impact'):
                preview.append({'action': spec['action'], 'impact': spec['impact']})
        except Exception as e:
            preview.append({'error': str(e)})
        log(f'Preview: catalog org control {setting_id}.', 'INFO')
        return preview

    spec = ACCOUNT_PREVIEW_SPECS[setting_id]
    notice = _notice_row(spec)
    if spec.get('scan_only') and notice:
        preview.append(notice)
        log(f'Preview: {setting_id} is scan-only (cannot be auto-remediated).', 'INFO')

    for acc in accounts:
        acc_id = acc['Id']
        try:
            session = _account_session(mgmt_session, mgmt_account_id, acc_id)
            result = _run_scanner(spec, session)
            if not result.get('compliant'):
                findings = (result.get('findings') or [])[:50]
                preview.append({
                    'accountId': acc_id,
                    'accountName': acc.get('Name', acc_id),
                    'action': spec['action'],
                    'findings': findings,
                    'affected': findings,
                })
        except Exception as e:
            preview.append({'accountId': acc_id, 'error': str(e)})
    return preview


def assess_impact(setting_id, mgmt_session, accounts):
    """Impact-style findings from the same catalog (no dedicated handler)."""
    mgmt_account_id = mgmt_session.client('sts').get_caller_identity()['Account']
    findings = []
    if setting_id in ORG_PREVIEW_SPECS:
        spec = ORG_PREVIEW_SPECS[setting_id]
        try:
            result = _run_scanner(spec, mgmt_session)
            row = {
                'action': spec.get('scan_only') or spec['action'],
                'guidance': spec.get('guidance'),
                'awsDocUrl': spec.get('awsDocUrl'),
                'awsDocLabel': spec.get('awsDocLabel'),
                'impact': spec.get('impact'),
            }
            if not result.get('compliant'):
                row['findings'] = (result.get('findings') or [])[:50]
                row['resources'] = row['findings']
                row['count'] = len(row['findings'])
                row['resourceType'] = 'Organization'
            else:
                row['action'] = spec.get('scan_only') or 'Control is currently compliant'
            findings.append({k: v for k, v in row.items() if v is not None})
        except Exception as e:
            findings.append({'error': str(e)})
        return findings

    spec = ACCOUNT_PREVIEW_SPECS[setting_id]
    if spec.get('scan_only'):
        notice = _notice_row(spec)
        if notice:
            findings.append(notice)
    for acc in accounts:
        acc_id = acc['Id']
        try:
            session = _account_session(mgmt_session, mgmt_account_id, acc_id)
            result = _run_scanner(spec, session)
            if not result.get('compliant'):
                items = result.get('findings') or []
                findings.append({
                    'accountId': acc_id,
                    'accountName': acc.get('Name', acc_id),
                    'resourceType': setting_id,
                    'resources': items[:50],
                    'findings': items[:50],
                    'count': len(items),
                    'action': spec['action'],
                    'guidance': spec.get('guidance'),
                    'awsDocUrl': spec.get('awsDocUrl'),
                    'awsDocLabel': spec.get('awsDocLabel'),
                })
        except Exception as e:
            findings.append({
                'accountId': acc_id,
                'accountName': acc.get('Name', acc_id),
                'error': f'Could not assess: {e}',
            })
    return findings
