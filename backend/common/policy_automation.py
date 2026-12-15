"""
How each approved compliance setting is (or is not) auto-remediated.

This is the machine-checked matrix of:
  - settings.json (what we scan)
  - POST /remediate (Lambda Fix)
  - GitOps Terraform cart (fleetmarshal-policies)
  - CloudFormation / extra TF sitting under infrastructure/

Keep SETTING_TO_TFVAR, PolicyCart labels, and preview scan_only flags in sync
via tests/test_policy_automation.py.
"""

# fix:
#   lambda     — POST /remediate implements the change
#   scan_only  — inventory only; Fix must not claim to change AWS
#
# pipeline: Terraform variable name in fleetmarshal-policies, or None
# pipeline_label: cart / commit-message label when pipeline is set
# direct_after_pipeline: applyPolicyWorker also runs per-account Lambda
# revert: revert.py has a branch
# templates: supporting CFN/TF paths (wired or not)

CONTROLS = {
    # --- GitOps cart (also have Lambda Fix) ---
    'storage-1': {
        'fix': 'lambda',
        'pipeline': 'enable_s3_bpa',
        'pipeline_label': 'S3 Block Public Access',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['infrastructure/security-baseline.yaml', 'fleetmarshal-policies/modules/s3-bpa'],
        'notes': (
            'TF applies account BPA + SCP on the assumed MBA only (S3 Control cannot '
            'target other account IDs). Existing FleetMarshal-Enforce-S3-BPA SCPs are '
            'imported. Worker/Lambda cover member account BPA and bucket BPA.'
        ),
    },
    'storage-2': {
        'fix': 'lambda',
        'pipeline': 'enable_s3_encryption',
        'pipeline_label': 'S3 Bucket Encryption',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/s3-encryption'],
        'notes': (
            'TF module is a terraform_data marker only. Legacy bucket SSE is Lambda-only.'
        ),
    },
    'storage-3': {
        'fix': 'lambda',
        'pipeline': 'enable_ebs_encryption',
        'pipeline_label': 'EBS Encryption by Default',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['infrastructure/security-baseline.yaml', 'fleetmarshal-policies/modules/ebs-encryption'],
        'notes': (
            'TF aws_ebs_encryption_by_default uses the MBA provider (one account). '
            'CFN custom resource is the stack region only. Worker/Lambda cover members × regions.'
        ),
    },
    'iam-1': {
        'fix': 'lambda',
        'pipeline': 'enable_root_lockdown',
        'pipeline_label': 'Root User Lockdown (SCP)',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/root-lockdown'],
        'notes': (
            'security-baseline.yaml Control 6 is detective Config (root MFA / root keys), '
            'not this SCP. Do not treat that template as iam-1 enforcement.'
        ),
    },
    'iam-5': {
        'fix': 'lambda',
        'pipeline': 'enable_password_policy',
        'pipeline_label': 'IAM Password Policy',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['infrastructure/security-baseline.yaml', 'fleetmarshal-policies/modules/password-policy'],
        'notes': 'TF password policy applies to the assumed MBA only; worker fills members.',
    },
    'db-1': {
        'fix': 'lambda',
        'pipeline': 'enable_dynamodb_pitr',
        'pipeline_label': 'DynamoDB Point-in-Time Recovery',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/dynamodb-pitr'],
        'notes': 'TF local-exec runs in the MBA; worker/Lambda enable PITR in members.',
    },
    'logging-1': {
        'fix': 'lambda',
        'pipeline': 'enable_cloudtrail',
        'pipeline_label': 'Multi-Region CloudTrail',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['infrastructure/security-baseline.yaml', 'fleetmarshal-policies/modules/cloudtrail'],
        'notes': 'TF/CFN skip when control_tower_managed. Lambda still creates/updates account trails.',
    },
    'logging-2': {
        'fix': 'lambda',
        'pipeline': 'enable_trail_validation',
        'pipeline_label': 'CloudTrail Log Validation',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['infrastructure/security-baseline.yaml', 'fleetmarshal-policies/modules/cloudtrail'],
        'notes': 'Bundled into the CloudTrail module with logging-1/3.',
    },
    'logging-3': {
        'fix': 'lambda',
        'pipeline': 'enable_trail_logging',
        'pipeline_label': 'CloudTrail Bucket Logging',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['infrastructure/security-baseline.yaml', 'fleetmarshal-policies/modules/cloudtrail'],
        'notes': (
            'TF CloudTrail module deploys only when logging-1 is on and not Control Tower. '
            'logging-3 alone does not create a trail; worker/Lambda enable access logging '
            'on existing trail buckets.'
        ),
    },
    'monitor-1': {
        'fix': 'lambda',
        'pipeline': 'enable_unauth_alarm',
        'pipeline_label': 'Unauthorized API Alarm',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['infrastructure/security-baseline.yaml', 'fleetmarshal-policies/modules/unauthorized-api-alarm'],
        'notes': 'TF/CFN skip metric filter for Control Tower. SNS topic in CFN is unused by the GitOps path.',
    },

    # --- GitOps cart + Lambda Fix (per-account fanout via applyPolicyWorker) ---
    'iam-6': {
        'fix': 'lambda',
        'pipeline': 'enable_sts_token_v2',
        'pipeline_label': 'STS Token Version v2',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/sts-token-v2'],
        'notes': 'TF sets account STS preference; worker fans out to all member accounts.',
    },
    'compute-1': {
        'fix': 'lambda',
        'pipeline': 'enable_imdsv2',
        'pipeline_label': 'Require IMDSv2',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/imds-defaults'],
        'notes': 'TF sets account IMDS defaults; worker also patches running instances per-account.',
    },
    'compute-2': {
        'fix': 'lambda',
        'pipeline': 'enable_imds_hop_limit',
        'pipeline_label': 'IMDS Hop Limit',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/imds-defaults'],
        'notes': 'Bundled with compute-1 in the imds-defaults module.',
    },
    'monitor-2': {
        'fix': 'lambda',
        'pipeline': 'enable_guardduty',
        'pipeline_label': 'GuardDuty',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/guardduty'],
        'notes': 'TF enables GuardDuty in MBA; worker fans out to all member accounts × regions.',
    },
    'monitor-3': {
        'fix': 'lambda',
        'pipeline': 'enable_security_hub',
        'pipeline_label': 'Security Hub + CIS',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/security-hub'],
        'notes': 'TF enables Security Hub in MBA; worker fans out to member accounts.',
    },
    'monitor-4': {
        'fix': 'lambda',
        'pipeline': 'enable_access_analyzer',
        'pipeline_label': 'IAM Access Analyzer',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/access-analyzer'],
        'notes': 'TF creates analyzer in MBA; worker fans out to member accounts.',
    },
    'logging-4': {
        'fix': 'lambda',
        'pipeline': 'enable_config_recorder',
        'pipeline_label': 'AWS Config Recorder',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/config-recorder'],
        'notes': 'TF creates recorder in MBA; worker fans out to member accounts × regions.',
    },
    'storage-4': {
        'fix': 'lambda',
        'pipeline': 'enable_ami_snapshot_bpa',
        'pipeline_label': 'AMI / Snapshot Public Block',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/ami-snapshot-bpa'],
        'notes': 'TF sets BPA in MBA; worker fans out to member accounts.',
    },
    'account-1': {
        'fix': 'lambda',
        'pipeline': 'enable_security_contact',
        'pipeline_label': 'Security Alternate Contact',
        'direct_after_pipeline': True,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/security-contact'],
        'notes': 'Requires FLEETMARSHAL_SECURITY_CONTACT_EMAIL. Worker fans out to member accounts.',
    },
    'org-1': {
        'fix': 'lambda',
        'pipeline': 'enable_region_restriction',
        'pipeline_label': 'Region Restriction SCP',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/region-restriction'],
        'notes': 'Org-level SCP; applies to all accounts via Organizations (no per-account fanout needed).',
    },
    'org-2': {
        'fix': 'lambda',
        'pipeline': 'enable_protect_security_services',
        'pipeline_label': 'Protect Security Services SCP',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/protect-security-services'],
        'notes': 'Org-level SCP; applies via Organizations.',
    },
    'org-3': {
        'fix': 'lambda',
        'pipeline': 'enable_mandatory_tags',
        'pipeline_label': 'Mandatory Cost Tags',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/mandatory-tags'],
        'notes': 'Organizations TAG_POLICY. Needs policy type enabled on the org root.',
    },
    'org-4': {
        'fix': 'lambda',
        'pipeline': 'enable_deny_iam_users',
        'pipeline_label': 'Deny IAM User Credentials SCP',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': ['fleetmarshal-policies/modules/deny-iam-users'],
        'notes': 'Org-level SCP; applies via Organizations.',
    },
    'bedrock-4': {
        'fix': 'lambda',
        'pipeline': 'enable_ai_opt_out',
        'pipeline_label': 'AI Services Opt-Out',
        'direct_after_pipeline': False,
        'revert': True,
        'templates': [
            'infrastructure/ai-opt-out/cfn-ai-opt-out.yaml',
            'infrastructure/ai-opt-out/terraform/main.tf',
            'fleetmarshal-policies/modules/ai-opt-out',
        ],
        'notes': (
            'Lambda Fix works. Standalone TF/CFN in infrastructure/ are not in fleetmarshal-policies. '
            'GitOps module applies org-level opt-out SCP.'
        ),
    },

    # --- Scan / inventory only ---
    'iam-2': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'FleetMarshal cannot enroll root MFA. Sign in as root and enable MFA, '
            'or delete root credentials on member accounts (then this check PASSes).'
        ),
        'templates': ['infrastructure/security-baseline.yaml'],
        'notes': 'CFN ROOT_ACCOUNT_MFA_ENABLED is detective only (mislabeled as iam-1).',
    },
    'iam-3': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': 'FleetMarshal cannot enroll MFA devices for IAM users.',
        'templates': [],
        'notes': '',
    },
    'iam-4': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'FleetMarshal does not rotate or delete access keys automatically — that can break workloads. '
            'Rotate keys in IAM, then deactivate the old key.'
        ),
        'templates': ['infrastructure/security-baseline.yaml'],
        'notes': 'CFN ACCESS_KEYS_ROTATED is detective only (mislabeled as iam-3).',
    },
    'iam-7': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'Hardware MFA for the root user must be enrolled in the AWS console. '
            'FleetMarshal cannot attach a hardware token on your behalf.'
        ),
        'templates': [],
        'notes': '',
    },
    'iam-8': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'FleetMarshal does not delete IAM users. Move teams to IAM Identity Center, '
            'then remove long-lived credentials.'
        ),
        'templates': [],
        'notes': '',
    },
    'network-1': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'Deleting default VPCs is destructive (subnets, IGW, DHCP options). '
            'FleetMarshal does not delete them. Remove unused default VPCs in the console after review.'
        ),
        'templates': [],
        'notes': '',
    },
    'network-2': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'FleetMarshal does not auto-revoke security group rules. '
            'Restrict 0.0.0.0/0 on port 22 after confirming admin access paths.'
        ),
        'templates': [],
        'notes': '',
    },
    'network-3': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'FleetMarshal does not auto-revoke security group rules. '
            'Restrict 0.0.0.0/0 on port 3389 after confirming admin access paths.'
        ),
        'templates': [],
        'notes': '',
    },
    'db-2': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'Setting PubliclyAccessible=false can break clients that reach RDS over the internet. '
            'FleetMarshal does not flip this automatically. Move access into the VPC, then disable public access.'
        ),
        'templates': [],
        'notes': '',
    },
    'bedrock-1': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'FleetMarshal cannot enable Bedrock logging automatically — you must choose a '
            'CloudWatch log group and/or S3 bucket destination in each account.'
        ),
        'templates': [],
        'notes': '',
    },
    'bedrock-2': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'Guardrail content filters and denied topics are policy choices. '
            'FleetMarshal does not create a default Guardrail.'
        ),
        'templates': [
            'infrastructure/bedrock-guardrails/account-guardrail.yaml',
            'infrastructure/bedrock-guardrails/terraform/account-guardrails/main.tf',
        ],
        'notes': 'Account Guardrail TF/CFN exist but are not wired to Fix or GitOps.',
    },
    'bedrock-3': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'FleetMarshal does not auto-create organization Bedrock policies. '
            'Enable BEDROCK_POLICY or attach an SCP that requires GuardrailIdentifier.'
        ),
        'templates': [
            'infrastructure/bedrock-guardrails/org-guardrail-stackset.yaml',
            'infrastructure/bedrock-guardrails/terraform/org-guardrails/main.tf',
        ],
        'notes': 'Org StackSet + guardrail SCP exist under infrastructure/ but are not in the cart or Lambda Fix.',
    },
    'logging-5': {
        'fix': 'scan_only',
        'pipeline': None,
        'direct_after_pipeline': False,
        'revert': False,
        'reason': (
            'Creating an organization trail and Log Archive bucket is a multi-account design choice. '
            'FleetMarshal does not auto-create it.'
        ),
        'templates': [],
        'notes': 'logging-1 TF creates an account trail, not a Control Tower Log Archive pattern.',
    },
}


def all_control_ids():
    return set(CONTROLS)


def pipeline_tfvars():
    return {sid: spec['pipeline'] for sid, spec in CONTROLS.items() if spec.get('pipeline')}


def pipeline_labels():
    return {
        sid: spec['pipeline_label']
        for sid, spec in CONTROLS.items()
        if spec.get('pipeline')
    }


def lambda_fix_ids():
    return {sid for sid, spec in CONTROLS.items() if spec['fix'] == 'lambda'}


def scan_only_ids():
    return {sid for sid, spec in CONTROLS.items() if spec['fix'] == 'scan_only'}


def scan_only_reason(setting_id):
    spec = CONTROLS.get(setting_id) or {}
    if spec.get('fix') == 'scan_only':
        return spec.get('reason')
    return None


def direct_after_pipeline_ids():
    return {sid for sid, spec in CONTROLS.items() if spec.get('direct_after_pipeline')}


def revert_ids():
    return {sid for sid, spec in CONTROLS.items() if spec.get('revert')}
