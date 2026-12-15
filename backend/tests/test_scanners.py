"""Tests for common/scanners.py — all 10 security scanner functions."""
import json
import pytest
from unittest.mock import patch, MagicMock
from moto import mock_aws
import boto3
from datetime import datetime, timezone, timedelta

from common.scanners import (
    check_root_mfa,
    check_iam_user_mfa,
    check_access_key_rotation,
    check_password_policy,
    check_sts_token_version,
    check_imdsv2,
    check_cloudtrail,
    check_cloudtrail_s3_logging,
    check_s3_encryption,
    check_default_vpcs,
    check_open_security_groups,
    check_dynamodb_pitr,
    check_unauthorized_api_alarm,
    check_bedrock_logging,
    check_bedrock_guardrails,
    check_bedrock_org_governance,
    check_root_lockdown_scp,
    check_ai_opt_out_policy,
    check_guardduty,
    check_security_hub,
    check_config_recorder,
    check_region_restriction_scp,
    check_security_services_scp,
    check_root_hardware_mfa,
    check_no_long_lived_iam_users,
    check_access_analyzer,
    check_ami_snapshot_public_block,
    check_rds_not_public,
    check_imds_hop_limit,
    check_security_contact,
    check_mandatory_tag_policy,
    check_log_archive_centralization,
    check_deny_iam_user_scp,
    run_account_checks,
)


# ---------------------------------------------------------------------------
# iam-2: Root MFA
# ---------------------------------------------------------------------------
class TestCheckRootMFA:
    def test_compliant_when_mfa_enabled(self):
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {
                'AccountMFAEnabled': 1,
                'AccountAccessKeysPresent': 1,
                'AccountSigningCertificatesPresent': 0,
            }
        }
        result = check_root_mfa(session)
        assert result['compliant'] is True
        assert result['findings'] == []

    def test_non_compliant_when_mfa_disabled_with_access_keys(self):
        """Root has access keys but no MFA — should be non-compliant."""
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {
                'AccountMFAEnabled': 0,
                'AccountAccessKeysPresent': 1,
                'AccountSigningCertificatesPresent': 0,
            }
        }
        result = check_root_mfa(session)
        assert result['compliant'] is False
        assert 'MFA' in result['findings'][0]

    def test_compliant_when_root_credentials_deleted(self):
        """Org member account with deleted root credentials — no keys, no certs, no MFA.
        Should be compliant since root can't authenticate."""
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {
                'AccountMFAEnabled': 0,
                'AccountAccessKeysPresent': 0,
                'AccountSigningCertificatesPresent': 0,
            }
        }
        result = check_root_mfa(session)
        assert result['compliant'] is True
        assert len(result['findings']) == 1
        assert 'credentials deleted' in result['findings'][0].lower()

    def test_non_compliant_when_signing_certs_present(self):
        """Root has signing certs but no MFA — should be non-compliant."""
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {
                'AccountMFAEnabled': 0,
                'AccountAccessKeysPresent': 0,
                'AccountSigningCertificatesPresent': 1,
            }
        }
        result = check_root_mfa(session)
        assert result['compliant'] is False

    def test_handles_missing_summary_keys(self):
        """When SummaryMap doesn't include the keys, defaults should be safe (0)."""
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {}
        }
        result = check_root_mfa(session)
        # No MFA, no keys, no certs → treated as deleted credentials → compliant
        assert result['compliant'] is True


# ---------------------------------------------------------------------------
# iam-3: IAM User MFA
# ---------------------------------------------------------------------------
class TestCheckIAMUserMFA:
    def test_compliant_when_all_users_have_mfa(self):
        session = MagicMock()
        iam = session.client.return_value
        paginator = MagicMock()
        iam.get_paginator.return_value = paginator
        paginator.paginate.return_value = [
            {'Users': [{'UserName': 'alice'}, {'UserName': 'bob'}]}
        ]
        # Both have login profiles (console access)
        iam.get_login_profile.return_value = {}
        # Both have MFA
        iam.list_mfa_devices.return_value = {'MFADevices': [{'SerialNumber': 'mfa-1'}]}

        result = check_iam_user_mfa(session)
        assert result['compliant'] is True

    def test_non_compliant_when_user_missing_mfa(self):
        from botocore.exceptions import ClientError
        session = MagicMock()
        iam = session.client.return_value
        paginator = MagicMock()
        iam.get_paginator.return_value = paginator
        paginator.paginate.return_value = [
            {'Users': [{'UserName': 'alice'}, {'UserName': 'bob'}]}
        ]
        iam.get_login_profile.return_value = {}
        # alice has MFA, bob does not
        iam.list_mfa_devices.side_effect = [
            {'MFADevices': [{'SerialNumber': 'mfa-1'}]},
            {'MFADevices': []},
        ]

        result = check_iam_user_mfa(session)
        assert result['compliant'] is False
        assert 'bob' in result['findings'][0]

    def test_skips_users_without_console_access(self):
        from botocore.exceptions import ClientError
        session = MagicMock()
        iam = session.client.return_value
        paginator = MagicMock()
        iam.get_paginator.return_value = paginator
        paginator.paginate.return_value = [
            {'Users': [{'UserName': 'api-only-user'}]}
        ]
        # No login profile = no console access
        iam.get_login_profile.side_effect = ClientError(
            {'Error': {'Code': 'NoSuchEntity', 'Message': 'no profile'}},
            'GetLoginProfile'
        )

        result = check_iam_user_mfa(session)
        assert result['compliant'] is True


# ---------------------------------------------------------------------------
# iam-4: Access Key Rotation
# ---------------------------------------------------------------------------
class TestCheckAccessKeyRotation:
    def test_compliant_when_keys_fresh(self):
        session = MagicMock()
        iam = session.client.return_value
        paginator = MagicMock()
        iam.get_paginator.return_value = paginator
        paginator.paginate.return_value = [
            {'Users': [{'UserName': 'alice'}]}
        ]
        iam.list_access_keys.return_value = {
            'AccessKeyMetadata': [{
                'AccessKeyId': 'AKIA1234',
                'Status': 'Active',
                'CreateDate': datetime.now(timezone.utc) - timedelta(days=30)
            }]
        }

        result = check_access_key_rotation(session)
        assert result['compliant'] is True

    def test_non_compliant_when_key_old(self):
        session = MagicMock()
        iam = session.client.return_value
        paginator = MagicMock()
        iam.get_paginator.return_value = paginator
        paginator.paginate.return_value = [
            {'Users': [{'UserName': 'alice'}]}
        ]
        iam.list_access_keys.return_value = {
            'AccessKeyMetadata': [{
                'AccessKeyId': 'AKIA1234',
                'Status': 'Active',
                'CreateDate': datetime.now(timezone.utc) - timedelta(days=120)
            }]
        }

        result = check_access_key_rotation(session)
        assert result['compliant'] is False
        assert '120' in result['findings'][0]


# ---------------------------------------------------------------------------
# iam-5: Password Policy
# ---------------------------------------------------------------------------
class TestCheckPasswordPolicy:
    def test_compliant_when_uppercase_required(self):
        session = MagicMock()
        session.client.return_value.get_account_password_policy.return_value = {
            'PasswordPolicy': {'RequireUppercaseCharacters': True}
        }
        result = check_password_policy(session)
        assert result['compliant'] is True

    def test_non_compliant_when_no_policy(self):
        from botocore.exceptions import ClientError
        session = MagicMock()
        session.client.return_value.get_account_password_policy.side_effect = ClientError(
            {'Error': {'Code': 'NoSuchEntity', 'Message': 'no policy'}},
            'GetAccountPasswordPolicy'
        )
        result = check_password_policy(session)
        assert result['compliant'] is False




# ---------------------------------------------------------------------------
# iam-6: STS token version
# ---------------------------------------------------------------------------
class TestCheckStsTokenVersion:
    def test_compliant_when_v2(self):
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {'GlobalEndpointTokenVersion': 2}
        }
        result = check_sts_token_version(session)
        assert result['compliant'] is True
        assert result['findings'] == []

    def test_compliant_when_v2_token_string(self):
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {'GlobalEndpointTokenVersion': 'v2Token'}
        }
        result = check_sts_token_version(session)
        assert result['compliant'] is True

    def test_non_compliant_when_v1(self):
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {
            'SummaryMap': {'GlobalEndpointTokenVersion': 1}
        }
        result = check_sts_token_version(session)
        assert result['compliant'] is False
        assert 'v2Token' in result['findings'][0]

    def test_non_compliant_when_unset(self):
        session = MagicMock()
        session.client.return_value.get_account_summary.return_value = {'SummaryMap': {}}
        result = check_sts_token_version(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# compute-1: IMDSv2
# ---------------------------------------------------------------------------
class TestCheckImdsv2:
    def test_compliant_when_defaults_and_instances_required(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.get_instance_metadata_defaults.return_value = {
            'AccountLevel': {'HttpTokens': 'required'}
        }
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'Reservations': [{
                'Instances': [{
                    'InstanceId': 'i-abc',
                    'MetadataOptions': {'HttpTokens': 'required'},
                }]
            }]
        }]
        result = check_imdsv2(session, ['us-east-1'])
        assert result['compliant'] is True
        assert result['findings'] == []

    def test_non_compliant_when_account_default_optional(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.get_instance_metadata_defaults.return_value = {
            'AccountLevel': {'HttpTokens': 'optional'}
        }
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{'Reservations': []}]
        result = check_imdsv2(session, ['us-west-2'])
        assert result['compliant'] is False
        assert any('us-west-2' in f and 'optional' in f for f in result['findings'])

    def test_non_compliant_when_instance_allows_imdsv1(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.get_instance_metadata_defaults.return_value = {
            'AccountLevel': {'HttpTokens': 'required'}
        }
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'Reservations': [{
                'Instances': [{
                    'InstanceId': 'i-bad',
                    'MetadataOptions': {'HttpTokens': 'optional'},
                }]
            }]
        }]
        result = check_imdsv2(session, ['eu-west-1'])
        assert result['compliant'] is False
        assert any('i-bad' in f for f in result['findings'])

# ---------------------------------------------------------------------------
# logging-1 + logging-2: CloudTrail
# ---------------------------------------------------------------------------
class TestCheckCloudTrail:
    def test_compliant_when_multi_region_with_validation(self):
        session = MagicMock()
        ct = session.client.return_value
        ct.describe_trails.return_value = {
            'trailList': [{
                'TrailARN': 'arn:aws:cloudtrail:us-east-1:111:trail/main',
                'IsMultiRegionTrail': True,
                'LogFileValidationEnabled': True,
            }]
        }
        ct.get_trail_status.return_value = {'IsLogging': True}

        result = check_cloudtrail(session)
        assert result['logging-1']['compliant'] is True
        assert result['logging-2']['compliant'] is True

    def test_non_compliant_when_no_trails(self):
        session = MagicMock()
        ct = session.client.return_value
        ct.describe_trails.return_value = {'trailList': []}

        result = check_cloudtrail(session)
        assert result['logging-1']['compliant'] is False
        assert result['logging-2']['compliant'] is False

    def test_non_compliant_single_region(self):
        session = MagicMock()
        ct = session.client.return_value
        ct.describe_trails.return_value = {
            'trailList': [{
                'TrailARN': 'arn:aws:cloudtrail:us-east-1:111:trail/single',
                'IsMultiRegionTrail': False,
                'LogFileValidationEnabled': True,
            }]
        }

        result = check_cloudtrail(session)
        assert result['logging-1']['compliant'] is False
        assert result['logging-2']['compliant'] is True


# ---------------------------------------------------------------------------
# logging-3: CloudTrail S3 Logging
# ---------------------------------------------------------------------------
class TestCheckCloudTrailS3Logging:
    def test_compliant_when_logging_enabled(self):
        session = MagicMock()
        ct = session.client.return_value
        s3 = MagicMock()
        # First .client('cloudtrail') then .client('s3')
        session.client.side_effect = [ct, s3]
        ct.describe_trails.return_value = {
            'trailList': [{'S3BucketName': 'my-trail-bucket'}]
        }
        s3.get_bucket_logging.return_value = {
            'LoggingEnabled': {'TargetBucket': 'log-bucket'}
        }

        result = check_cloudtrail_s3_logging(session)
        assert result['compliant'] is True

    def test_non_compliant_when_no_logging(self):
        session = MagicMock()
        ct = session.client.return_value
        s3 = MagicMock()
        session.client.side_effect = [ct, s3]
        ct.describe_trails.return_value = {
            'trailList': [{'S3BucketName': 'my-trail-bucket'}]
        }
        s3.get_bucket_logging.return_value = {}

        result = check_cloudtrail_s3_logging(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# storage-2: S3 Bucket Encryption
# ---------------------------------------------------------------------------
class TestCheckS3Encryption:
    def test_compliant_when_all_encrypted(self):
        session = MagicMock()
        s3 = session.client.return_value
        s3.list_buckets.return_value = {
            'Buckets': [{'Name': 'bucket-a'}, {'Name': 'bucket-b'}]
        }
        s3.get_bucket_encryption.return_value = {
            'ServerSideEncryptionConfiguration': {}
        }

        result = check_s3_encryption(session)
        assert result['compliant'] is True

    def test_non_compliant_when_missing_encryption(self):
        from botocore.exceptions import ClientError
        session = MagicMock()
        s3 = session.client.return_value
        s3.list_buckets.return_value = {
            'Buckets': [{'Name': 'bucket-a'}]
        }
        s3.get_bucket_encryption.side_effect = ClientError(
            {'Error': {'Code': 'ServerSideEncryptionConfigurationNotFoundError', 'Message': ''}},
            'GetBucketEncryption'
        )

        result = check_s3_encryption(session)
        assert result['compliant'] is False
        assert 'bucket-a' in result['findings'][0]


# ---------------------------------------------------------------------------
# network-1: Default VPCs
# ---------------------------------------------------------------------------
class TestCheckDefaultVPCs:
    def test_compliant_when_no_default_vpcs(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.describe_vpcs.return_value = {'Vpcs': []}

        result = check_default_vpcs(session, ['us-east-1'])
        assert result['compliant'] is True

    def test_non_compliant_when_default_exists(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.describe_vpcs.return_value = {
            'Vpcs': [{'VpcId': 'vpc-default', 'IsDefault': True}]
        }

        result = check_default_vpcs(session, ['us-east-1'])
        assert result['compliant'] is False
        assert 'vpc-default' in result['findings'][0]


# ---------------------------------------------------------------------------
# network-2 + network-3: Open Security Groups
# ---------------------------------------------------------------------------
class TestCheckOpenSecurityGroups:
    def test_compliant_when_no_open_ports(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'SecurityGroups': [{
                'GroupId': 'sg-123',
                'IpPermissions': [{
                    'FromPort': 443, 'ToPort': 443,
                    'IpRanges': [{'CidrIp': '0.0.0.0/0'}],
                    'Ipv6Ranges': [],
                }]
            }]
        }]

        result = check_open_security_groups(session, ['us-east-1'])
        assert result['network-2']['compliant'] is True
        assert result['network-3']['compliant'] is True

    def test_non_compliant_with_open_ssh(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'SecurityGroups': [{
                'GroupId': 'sg-open',
                'IpPermissions': [{
                    'FromPort': 22, 'ToPort': 22,
                    'IpRanges': [{'CidrIp': '0.0.0.0/0'}],
                    'Ipv6Ranges': [],
                }]
            }]
        }]

        result = check_open_security_groups(session, ['us-east-1'])
        assert result['network-2']['compliant'] is False
        assert result['network-3']['compliant'] is True

    def test_non_compliant_with_open_rdp(self):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'SecurityGroups': [{
                'GroupId': 'sg-rdp',
                'IpPermissions': [{
                    'FromPort': 3389, 'ToPort': 3389,
                    'IpRanges': [{'CidrIp': '0.0.0.0/0'}],
                    'Ipv6Ranges': [],
                }]
            }]
        }]

        result = check_open_security_groups(session, ['us-east-1'])
        assert result['network-2']['compliant'] is True
        assert result['network-3']['compliant'] is False


# ---------------------------------------------------------------------------
# db-1: DynamoDB PITR
# ---------------------------------------------------------------------------
class TestCheckDynamoDBPITR:
    def test_compliant_when_pitr_enabled(self):
        session = MagicMock()
        ddb = session.client.return_value
        paginator = MagicMock()
        ddb.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{'TableNames': ['users', 'orders']}]
        ddb.describe_continuous_backups.return_value = {
            'ContinuousBackupsDescription': {
                'PointInTimeRecoveryDescription': {
                    'PointInTimeRecoveryStatus': 'ENABLED'
                }
            }
        }

        result = check_dynamodb_pitr(session)
        assert result['compliant'] is True

    def test_non_compliant_when_pitr_disabled(self):
        session = MagicMock()
        ddb = session.client.return_value
        paginator = MagicMock()
        ddb.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{'TableNames': ['users']}]
        ddb.describe_continuous_backups.return_value = {
            'ContinuousBackupsDescription': {
                'PointInTimeRecoveryDescription': {
                    'PointInTimeRecoveryStatus': 'DISABLED'
                }
            }
        }

        result = check_dynamodb_pitr(session)
        assert result['compliant'] is False
        assert 'users' in result['findings'][0]


# ---------------------------------------------------------------------------
# monitor-1: Unauthorized API Alarm
# ---------------------------------------------------------------------------
class TestCheckUnauthorizedAPIAlarm:
    def test_compliant_when_filter_exists(self):
        session = MagicMock()
        logs = MagicMock()
        cw = MagicMock()
        session.client.side_effect = [logs, cw]
        
        paginator = MagicMock()
        logs.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'logGroups': [{'logGroupName': 'aws-cloudtrail-logs'}]
        }]
        logs.describe_metric_filters.return_value = {
            'metricFilters': [{
                'filterPattern': '{ $.errorCode = "AccessDenied" }'
            }]
        }

        result = check_unauthorized_api_alarm(session)
        assert result['compliant'] is True

    def test_non_compliant_when_no_filter(self):
        session = MagicMock()
        logs = MagicMock()
        cw = MagicMock()
        session.client.side_effect = [logs, cw]
        
        paginator = MagicMock()
        logs.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'logGroups': [{'logGroupName': 'aws-cloudtrail-logs'}]
        }]
        logs.describe_metric_filters.return_value = {'metricFilters': []}

        result = check_unauthorized_api_alarm(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------
class TestRunAccountChecks:
    @patch('common.scanners.get_all_regions')
    @patch('common.scanners.check_s3_public_access')
    def test_returns_all_settings(self, mock_s3, mock_regions):
        """run_account_checks should return results for all 16 setting IDs."""
        mock_regions.return_value = ['us-east-1']
        mock_s3.return_value = []

        session = MagicMock()
        # Generic mock that returns reasonable defaults
        iam_client = MagicMock()
        iam_client.get_account_summary.return_value = {'SummaryMap': {'AccountMFAEnabled': 1, 'GlobalEndpointTokenVersion': 2}}
        paginator = MagicMock()
        paginator.paginate.return_value = [{'Users': [], 'TableNames': [], 'logGroups': []}]
        iam_client.get_paginator.return_value = paginator
        iam_client.get_account_password_policy.return_value = {
            'PasswordPolicy': {'RequireUppercaseCharacters': True}
        }

        ct_client = MagicMock()
        ct_client.describe_trails.return_value = {'trailList': []}

        ec2_client = MagicMock()
        ec2_client.describe_vpcs.return_value = {'Vpcs': []}
        ec2_paginator = MagicMock()
        ec2_paginator.paginate.return_value = [{'SecurityGroups': []}]
        ec2_client.get_paginator.return_value = ec2_paginator
        ec2_client.get_ebs_encryption_by_default.return_value = {'EbsEncryptionByDefault': True}

        s3_client = MagicMock()
        s3_client.list_buckets.return_value = {'Buckets': []}

        logs_client = MagicMock()
        logs_paginator = MagicMock()
        logs_paginator.paginate.return_value = [{'logGroups': []}]
        logs_client.get_paginator.return_value = logs_paginator

        bedrock_client = MagicMock()
        bedrock_client.get_model_invocation_logging_configuration.return_value = {
            'loggingConfig': {
                'textDataDeliveryEnabled': True,
                'cloudWatchConfig': {'logGroupName': 'some-group'}
            }
        }
        bedrock_client.list_guardrails.return_value = {
            'guardrailSummaries': [{'id': 'some-guardrail'}]
        }

        org_client = MagicMock()
        org_client.list_roots.return_value = {
            'Roots': [{
                'Id': 'r-1234',
                'PolicyTypes': [{'Type': 'BEDROCK_POLICY', 'Status': 'ENABLED'}]
            }]
        }
        org_client.list_policies.return_value = {'Policies': [{'Id': 'p-1234', 'Name': 'SomePolicy'}]}
        org_client.list_policies_for_target.return_value = {'Policies': [{'Id': 'p-scp', 'Name': 'FleetMarshal-Root-Lockdown'}]}

        def mock_client(service, **kwargs):
            if service == 'iam':
                return iam_client
            elif service == 'cloudtrail':
                return ct_client
            elif service == 'ec2':
                return ec2_client
            elif service == 's3':
                return s3_client
            elif service == 'logs':
                return logs_client
            elif service == 'cloudwatch':
                return MagicMock()
            elif service == 'dynamodb':
                return ddb_client
            elif service == 'bedrock':
                return bedrock_client
            elif service == 'organizations':
                return org_client
            return MagicMock()

        session.client.side_effect = mock_client

        results = run_account_checks(session, '111222333444')

        expected_ids = [
            'iam-1', 'iam-2', 'iam-3', 'iam-4', 'iam-5', 'iam-6', 'iam-7', 'iam-8',
            'logging-1', 'logging-2', 'logging-3', 'logging-4', 'logging-5',
            'storage-1', 'storage-2', 'storage-3', 'storage-4',
            'network-1', 'network-2', 'network-3',
            'db-1', 'db-2', 'monitor-1', 'monitor-2', 'monitor-3', 'monitor-4',
            'compute-1', 'compute-2',
            'account-1',
            'org-1', 'org-2', 'org-3', 'org-4',
            'bedrock-1', 'bedrock-2', 'bedrock-3',
        ]
        for sid in expected_ids:
            assert sid in results, f"Missing setting {sid} in results"
            assert 'compliant' in results[sid]
            assert 'findings' in results[sid]



# ---------------------------------------------------------------------------
# monitor-2: GuardDuty
# ---------------------------------------------------------------------------
class TestCheckGuardDuty:
    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_compliant_when_enabled(self, _regions):
        session = MagicMock()
        gd = MagicMock()
        session.client.return_value = gd
        gd.list_detectors.return_value = {'DetectorIds': ['det-1']}
        gd.get_detector.return_value = {'Status': 'ENABLED'}
        result = check_guardduty(session)
        assert result['compliant'] is True
        assert result['findings'] == []

    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_non_compliant_when_missing(self, _regions):
        session = MagicMock()
        gd = MagicMock()
        session.client.return_value = gd
        gd.list_detectors.return_value = {'DetectorIds': []}
        result = check_guardduty(session)
        assert result['compliant'] is False
        assert any('not found' in f for f in result['findings'])


# ---------------------------------------------------------------------------
# monitor-3: Security Hub + CIS
# ---------------------------------------------------------------------------
class TestCheckSecurityHub:
    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_compliant_when_hub_and_cis(self, _regions):
        session = MagicMock()
        sh = MagicMock()
        session.client.return_value = sh
        sh.describe_hub.return_value = {'HubArn': 'arn:aws:securityhub:us-east-1:111:hub/default'}
        sh.get_enabled_standards.return_value = {
            'StandardsSubscriptions': [{
                'StandardsArn': 'arn:aws:securityhub:us-east-1::standards/cis-aws-foundations-benchmark/v/1.4.0',
                'StandardsStatus': 'READY',
            }]
        }
        result = check_security_hub(session)
        assert result['compliant'] is True

    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_non_compliant_when_hub_disabled(self, _regions):
        from botocore.exceptions import ClientError
        session = MagicMock()
        sh = MagicMock()
        session.client.return_value = sh
        sh.describe_hub.side_effect = ClientError(
            {'Error': {'Code': 'InvalidAccessException', 'Message': 'not enabled'}},
            'DescribeHub'
        )
        result = check_security_hub(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# logging-4: Config recorder
# ---------------------------------------------------------------------------
class TestCheckConfigRecorder:
    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_compliant_when_recording(self, _regions):
        session = MagicMock()
        cfg = MagicMock()
        session.client.return_value = cfg
        cfg.describe_configuration_recorders.return_value = {
            'ConfigurationRecorders': [{'name': 'default'}]
        }
        cfg.describe_configuration_recorder_status.return_value = {
            'ConfigurationRecordersStatus': [{'name': 'default', 'recording': True}]
        }
        result = check_config_recorder(session)
        assert result['compliant'] is True

    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_non_compliant_when_missing(self, _regions):
        session = MagicMock()
        cfg = MagicMock()
        session.client.return_value = cfg
        cfg.describe_configuration_recorders.return_value = {'ConfigurationRecorders': []}
        cfg.describe_configuration_recorder_status.return_value = {'ConfigurationRecordersStatus': []}
        result = check_config_recorder(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# org-1 / org-2: SCPs
# ---------------------------------------------------------------------------
class TestCheckOrgScps:
    def test_region_scp_compliant_when_attached(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {
            'Policies': [{'Name': 'FleetMarshal-Restrict-Regions', 'Id': 'p-1'}]
        }
        result = check_region_restriction_scp(session)
        assert result['compliant'] is True

    def test_region_scp_non_compliant_when_missing(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {'Policies': []}
        result = check_region_restriction_scp(session)
        assert result['compliant'] is False

    def test_protect_scp_compliant_when_attached(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {
            'Policies': [{'Name': 'FleetMarshal-Protect-Security-Services', 'Id': 'p-2'}]
        }
        result = check_security_services_scp(session)
        assert result['compliant'] is True

    def test_protect_scp_non_compliant_when_missing(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {'Policies': []}
        result = check_security_services_scp(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# Tier C/D: iam-7/8, monitor-4, storage-4, db-2, compute-2, account-1, org-3/4, logging-5
# ---------------------------------------------------------------------------
class TestCheckRootHardwareMfa:
    def test_non_compliant_when_root_mfa_off(self):
        session = MagicMock()
        iam = MagicMock()
        session.client.return_value = iam
        iam.get_account_summary.return_value = {
            'SummaryMap': {'AccountMFAEnabled': 0, 'AccountAccessKeysPresent': 1}
        }
        result = check_root_hardware_mfa(session)
        assert result['compliant'] is False

    def test_non_compliant_when_virtual_root_mfa(self):
        session = MagicMock()
        iam = MagicMock()
        session.client.return_value = iam
        iam.get_account_summary.return_value = {
            'SummaryMap': {'AccountMFAEnabled': 1, 'AccountAccessKeysPresent': 1}
        }
        iam.list_virtual_mfa_devices.return_value = {
            'VirtualMFADevices': [{'SerialNumber': 'arn:aws:iam::111:mfa/root-account-mfa-device'}]
        }
        result = check_root_hardware_mfa(session)
        assert result['compliant'] is False
        assert any('virtual' in f.lower() for f in result['findings'])

    def test_compliant_when_hardware_mfa(self):
        session = MagicMock()
        iam = MagicMock()
        session.client.return_value = iam
        iam.get_account_summary.return_value = {
            'SummaryMap': {'AccountMFAEnabled': 1, 'AccountAccessKeysPresent': 1}
        }
        iam.list_virtual_mfa_devices.return_value = {'VirtualMFADevices': []}
        result = check_root_hardware_mfa(session)
        assert result['compliant'] is True


class TestCheckNoLongLivedIamUsers:
    def test_compliant_when_no_users(self):
        session = MagicMock()
        iam = MagicMock()
        session.client.return_value = iam
        paginator = MagicMock()
        iam.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{'Users': []}]
        result = check_no_long_lived_iam_users(session)
        assert result['compliant'] is True

    def test_non_compliant_with_console_user(self):
        session = MagicMock()
        iam = MagicMock()
        session.client.return_value = iam
        paginator = MagicMock()
        iam.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{'Users': [{'UserName': 'alice'}]}]
        iam.get_login_profile.return_value = {'LoginProfile': {'UserName': 'alice'}}
        iam.list_access_keys.return_value = {'AccessKeyMetadata': []}
        result = check_no_long_lived_iam_users(session)
        assert result['compliant'] is False
        assert any('alice' in f for f in result['findings'])


class TestCheckAccessAnalyzer:
    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_compliant_when_active(self, _regions):
        session = MagicMock()
        aa = MagicMock()
        session.client.return_value = aa
        aa.list_analyzers.return_value = {'analyzers': [{'name': 'a1', 'status': 'ACTIVE'}]}
        result = check_access_analyzer(session)
        assert result['compliant'] is True

    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_non_compliant_when_missing(self, _regions):
        session = MagicMock()
        aa = MagicMock()
        session.client.return_value = aa
        aa.list_analyzers.return_value = {'analyzers': []}
        result = check_access_analyzer(session)
        assert result['compliant'] is False


class TestCheckAmiSnapshotPublicBlock:
    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_compliant_when_blocked(self, _regions):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.get_image_block_public_access_state.return_value = {
            'ImageBlockPublicAccessState': 'block-new-sharing'
        }
        ec2.get_snapshot_block_public_access_state.return_value = {'State': 'block-all-sharing'}
        result = check_ami_snapshot_public_block(session)
        assert result['compliant'] is True

    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_non_compliant_when_unblocked(self, _regions):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.get_image_block_public_access_state.return_value = {
            'ImageBlockPublicAccessState': 'unblocked'
        }
        ec2.get_snapshot_block_public_access_state.return_value = {'State': 'unblocked'}
        result = check_ami_snapshot_public_block(session)
        assert result['compliant'] is False


class TestCheckRdsNotPublic:
    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_compliant_when_private(self, _regions):
        session = MagicMock()
        rds = MagicMock()
        session.client.return_value = rds
        paginator = MagicMock()
        rds.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'DBInstances': [{'DBInstanceIdentifier': 'db1', 'PubliclyAccessible': False}]
        }]
        result = check_rds_not_public(session)
        assert result['compliant'] is True

    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_non_compliant_when_public(self, _regions):
        session = MagicMock()
        rds = MagicMock()
        session.client.return_value = rds
        paginator = MagicMock()
        rds.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'DBInstances': [{'DBInstanceIdentifier': 'db1', 'PubliclyAccessible': True}]
        }]
        result = check_rds_not_public(session)
        assert result['compliant'] is False


class TestCheckImdsHopLimit:
    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_compliant_when_hop_one(self, _regions):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.get_instance_metadata_defaults.return_value = {
            'AccountLevel': {'HttpPutResponseHopLimit': 1}
        }
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'Reservations': [{
                'Instances': [{
                    'InstanceId': 'i-1',
                    'Tags': [],
                    'MetadataOptions': {'HttpPutResponseHopLimit': 1},
                }]
            }]
        }]
        result = check_imds_hop_limit(session)
        assert result['compliant'] is True

    @patch('common.aws_lib.get_all_regions', return_value=['us-east-1'])
    def test_skips_container_hosts(self, _regions):
        session = MagicMock()
        ec2 = MagicMock()
        session.client.return_value = ec2
        ec2.get_instance_metadata_defaults.return_value = {'AccountLevel': {}}
        paginator = MagicMock()
        ec2.get_paginator.return_value = paginator
        paginator.paginate.return_value = [{
            'Reservations': [{
                'Instances': [{
                    'InstanceId': 'i-eks',
                    'Tags': [{'Key': 'eks:cluster-name', 'Value': 'prod'}],
                    'MetadataOptions': {'HttpPutResponseHopLimit': 2},
                }]
            }]
        }]
        result = check_imds_hop_limit(session)
        assert result['compliant'] is True


class TestCheckSecurityContact:
    def test_compliant_when_set(self):
        session = MagicMock()
        acct = MagicMock()
        session.client.return_value = acct
        acct.get_alternate_contact.return_value = {
            'AlternateContact': {'Name': 'Sec', 'EmailAddress': 'sec@example.com'}
        }
        result = check_security_contact(session)
        assert result['compliant'] is True

    def test_non_compliant_when_missing(self):
        from botocore.exceptions import ClientError
        session = MagicMock()
        acct = MagicMock()
        session.client.return_value = acct
        acct.get_alternate_contact.side_effect = ClientError(
            {'Error': {'Code': 'ResourceNotFoundException', 'Message': 'missing'}},
            'GetAlternateContact'
        )
        result = check_security_contact(session)
        assert result['compliant'] is False


class TestCheckMandatoryTagPolicy:
    def test_compliant_when_required_tags_present(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {
            'Roots': [{'Id': 'r-1', 'PolicyTypes': [{'Type': 'TAG_POLICY', 'Status': 'ENABLED'}]}]
        }
        org.list_policies_for_target.return_value = {
            'Policies': [{'Id': 'p-1', 'Name': 'tags'}]
        }
        org.describe_policy.return_value = {
            'Policy': {'Content': json.dumps({
                'tags': {'Environment': {}, 'Owner': {}, 'CostCenter': {}}
            })}
        }
        result = check_mandatory_tag_policy(session)
        assert result['compliant'] is True

    def test_non_compliant_when_type_disabled(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {'Roots': [{'Id': 'r-1', 'PolicyTypes': []}]}
        result = check_mandatory_tag_policy(session)
        assert result['compliant'] is False


class TestCheckDenyIamUserScp:
    def test_compliant_when_attached(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {
            'Policies': [{'Name': 'FleetMarshal-Deny-IAM-User-Credentials', 'Id': 'p-4'}]
        }
        result = check_deny_iam_user_scp(session)
        assert result['compliant'] is True

    def test_non_compliant_when_missing(self):
        session = MagicMock()
        org = MagicMock()
        session.client.return_value = org
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {'Policies': []}
        result = check_deny_iam_user_scp(session)
        assert result['compliant'] is False


class TestCheckLogArchiveCentralization:
    def test_compliant_with_org_trail(self):
        session = MagicMock()
        ct = MagicMock()
        session.client.return_value = ct
        ct.describe_trails.return_value = {
            'trailList': [{
                'Name': 'org',
                'IsOrganizationTrail': True,
                'S3BucketName': 'my-log-archive-bucket',
                'TrailARN': 'arn:aws:cloudtrail:us-east-1:111:trail/org',
            }]
        }
        ct.get_trail_status.return_value = {'IsLogging': True}
        result = check_log_archive_centralization(session)
        assert result['compliant'] is True

    def test_non_compliant_without_org_trail(self):
        session = MagicMock()
        ct = MagicMock()
        session.client.return_value = ct
        ct.describe_trails.return_value = {'trailList': []}
        result = check_log_archive_centralization(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# bedrock-1: Bedrock Logging
# ---------------------------------------------------------------------------
class TestCheckBedrockLogging:
    def test_compliant_when_logging_enabled(self):
        session = MagicMock()
        bedrock = session.client.return_value
        bedrock.get_model_invocation_logging_configuration.return_value = {
            'loggingConfig': {
                'textDataDeliveryEnabled': True,
                'cloudWatchConfig': {'logGroupName': 'my-log-group'}
            }
        }
        result = check_bedrock_logging(session)
        assert result['compliant'] is True
        assert result['findings'] == []

    def test_non_compliant_when_logging_disabled(self):
        session = MagicMock()
        bedrock = session.client.return_value
        bedrock.get_model_invocation_logging_configuration.return_value = {}
        result = check_bedrock_logging(session)
        assert result['compliant'] is False
        assert len(result['findings']) == 1
        assert "disabled or not configured" in result['findings'][0]

    def test_handles_access_denied(self):
        from botocore.exceptions import ClientError
        session = MagicMock()
        bedrock = session.client.return_value
        bedrock.get_model_invocation_logging_configuration.side_effect = ClientError(
            {'Error': {'Code': 'AccessDeniedException', 'Message': 'Access Denied'}},
            'GetModelInvocationLoggingConfiguration'
        )
        result = check_bedrock_logging(session)
        assert result['compliant'] is False
        assert "Access denied" in result['findings'][0]


# ---------------------------------------------------------------------------
# bedrock-2: Bedrock Guardrails
# ---------------------------------------------------------------------------
class TestCheckBedrockGuardrails:
    def test_compliant_when_guardrails_exist(self):
        session = MagicMock()
        bedrock = session.client.return_value
        bedrock.list_guardrails.return_value = {
            'guardrailSummaries': [{'id': 'g-1', 'name': 'Baseline'}]
        }
        result = check_bedrock_guardrails(session)
        assert result['compliant'] is True

    def test_non_compliant_when_no_guardrails(self):
        session = MagicMock()
        bedrock = session.client.return_value
        bedrock.list_guardrails.return_value = {'guardrailSummaries': []}
        result = check_bedrock_guardrails(session)
        assert result['compliant'] is False
        assert "No Bedrock Guardrails" in result['findings'][0]


# ---------------------------------------------------------------------------
# bedrock-3: Bedrock Org Governance
# ---------------------------------------------------------------------------
class TestCheckBedrockOrgGovernance:
    def test_compliant_with_org_bedrock_policy(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {
            'Roots': [{'PolicyTypes': [{'Type': 'BEDROCK_POLICY', 'Status': 'ENABLED'}]}]
        }
        org.list_policies.return_value = {
            'Policies': [{'Id': 'p-1', 'Name': 'EnforceGuardrails'}]
        }
        result = check_bedrock_org_governance(session)
        assert result['compliant'] is True

    def test_compliant_with_scp_enforcement(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {'Roots': []}
        org.list_policies.return_value = {'Policies': []}
        org.describe_policy.return_value = {
            'Policy': {'Content': '{"Condition": {"StringEquals": {"bedrock:GuardrailIdentifier": "arn..."}}}'}
        }
        org.list_policies.return_value = {'Policies': [{'Id': 'p-scp'}]}
        
        result = check_bedrock_org_governance(session)
        assert result['compliant'] is True

    def test_non_compliant_when_no_policies(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {'Roots': []}
        org.list_policies.return_value = {'Policies': []}
        result = check_bedrock_org_governance(session)
        assert result['compliant'] is False


# ---------------------------------------------------------------------------
# iam-1: Root Lockdown SCP check
# ---------------------------------------------------------------------------
class TestCheckRootLockdownSCP:
    def test_compliant_when_scp_attached(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {
            'Policies': [{'Name': 'FleetMarshal-Root-Lockdown'}]
        }
        result = check_root_lockdown_scp(session)
        assert result['compliant'] is True

    def test_non_compliant_when_scp_missing(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {'Roots': [{'Id': 'r-root'}]}
        org.list_policies_for_target.return_value = {'Policies': []}
        result = check_root_lockdown_scp(session)
        assert result['compliant'] is False
        assert "not attached to organization root" in result['findings'][0]


class TestCheckAIOptOutPolicy:
    def test_compliant_when_policy_attached_and_valid(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {
            'Roots': [{'Id': 'r-root', 'PolicyTypes': [{'Type': 'AISERVICES_OPT_OUT_POLICY', 'Status': 'ENABLED'}]}]
        }
        org.list_policies_for_target.return_value = {
            'Policies': [{'Id': 'p-optout', 'Name': 'FleetMarshal-AI-Opt-Out'}]
        }
        org.describe_policy.return_value = {
            'Policy': {
                'Content': '{"services": {"default": {"opt_out_policy": {"@@assign": "optOut"}}}}'
            }
        }
        result = check_ai_opt_out_policy(session)
        assert result['compliant'] is True

    def test_non_compliant_when_type_disabled(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {
            'Roots': [{'Id': 'r-root', 'PolicyTypes': []}]
        }
        result = check_ai_opt_out_policy(session)
        assert result['compliant'] is False
        assert "policy type is not enabled" in result['findings'][0]

    def test_non_compliant_when_policy_missing(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {
            'Roots': [{'Id': 'r-root', 'PolicyTypes': [{'Type': 'AISERVICES_OPT_OUT_POLICY', 'Status': 'ENABLED'}]}]
        }
        org.list_policies_for_target.return_value = {'Policies': []}
        result = check_ai_opt_out_policy(session)
        assert result['compliant'] is False
        assert "No AI services opt-out policy attached" in result['findings'][0]

    def test_non_compliant_when_policy_invalid(self):
        session = MagicMock()
        org = session.client.return_value
        org.list_roots.return_value = {
            'Roots': [{'Id': 'r-root', 'PolicyTypes': [{'Type': 'AISERVICES_OPT_OUT_POLICY', 'Status': 'ENABLED'}]}]
        }
        org.list_policies_for_target.return_value = {
            'Policies': [{'Id': 'p-optout', 'Name': 'FleetMarshal-AI-Opt-Out'}]
        }
        org.describe_policy.return_value = {
            'Policy': {
                'Content': '{"services": {"default": {"opt_out_policy": {"@@assign": "optIn"}}}}'
            }
        }
        result = check_ai_opt_out_policy(session)
        assert result['compliant'] is False
        assert "does not opt out of all services" in result['findings'][0]


class TestMapRegions:
    def test_map_regions_preserves_order(self):
        from common.scanners import _map_regions, _flatten_region_findings

        def worker(region):
            return [f'hit-{region}']

        results = _map_regions(['us-west-2', 'us-east-1', 'eu-west-1'], worker)
        assert results == [['hit-us-west-2'], ['hit-us-east-1'], ['hit-eu-west-1']]
        assert _flatten_region_findings(['b', 'a'], worker) == ['hit-b', 'hit-a']

    def test_map_regions_single_region_skips_pool(self):
        from common.scanners import _map_regions

        calls = []

        def worker(region):
            calls.append(region)
            return region.upper()

        assert _map_regions(['us-east-1'], worker) == ['US-EAST-1']
        assert calls == ['us-east-1']





