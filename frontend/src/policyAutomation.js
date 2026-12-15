/** Keep in sync with backend/common/policy_automation.py (test_policy_automation.py). */

/** GitOps Policy Cart — only these IDs have Terraform modules in fleetmarshal-policies. */
export const PIPELINE_SETTING_LABELS = {
    'storage-1': 'S3 Block Public Access',
    'storage-2': 'S3 Bucket Encryption',
    'storage-3': 'EBS Encryption by Default',
    'storage-4': 'AMI / Snapshot Public Block',
    'iam-1': 'Root User Lockdown (SCP)',
    'iam-5': 'IAM Password Policy',
    'iam-6': 'STS Token Version v2',
    'compute-1': 'Require IMDSv2',
    'compute-2': 'IMDS Hop Limit',
    'db-1': 'DynamoDB Point-in-Time Recovery',
    'logging-1': 'Multi-Region CloudTrail',
    'logging-2': 'CloudTrail Log Validation',
    'logging-3': 'CloudTrail Bucket Logging',
    'logging-4': 'AWS Config Recorder',
    'monitor-1': 'Unauthorized API Alarm',
    'monitor-2': 'GuardDuty',
    'monitor-3': 'Security Hub + CIS',
    'monitor-4': 'IAM Access Analyzer',
    'account-1': 'Security Alternate Contact',
    'org-1': 'Region Restriction SCP',
    'org-2': 'Protect Security Services SCP',
    'org-3': 'Mandatory Cost Tags',
    'org-4': 'Deny IAM User Credentials SCP',
    'bedrock-4': 'AI Services Opt-Out',
};

/** Inventory-only: Fix Issue must not run (Lambda would no-op / warn). */
export const SCAN_ONLY_SETTING_IDS = new Set([
    'iam-2',
    'iam-3',
    'iam-4',
    'iam-7',
    'iam-8',
    'network-1',
    'network-2',
    'network-3',
    'db-2',
    'bedrock-1',
    'bedrock-2',
    'bedrock-3',
    'logging-5',
]);

export function isScanOnly(settingId) {
    return SCAN_ONLY_SETTING_IDS.has(settingId);
}

export function isPipelineSetting(settingId) {
    return Object.prototype.hasOwnProperty.call(PIPELINE_SETTING_LABELS, settingId);
}
