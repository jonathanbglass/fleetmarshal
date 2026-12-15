"""Tests for impact.py — DynamoDB get_item + cross-account S3/EC2 assessment."""
import json
import pytest
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection, inline_async, queued_job


class TestGetImpact:
    @mock_aws
    @patch('jobs.launch_async')
    @patch('impact.assume_role')
    @patch('impact.get_all_accounts')
    @patch('impact.check_s3_public_access')
    def test_s3_bpa_assessment(self, mock_s3_check, mock_accounts, mock_assume, mock_launch, aws_mock):
        """get_impact for storage-1 should inventory public S3 buckets."""
        import impact

        impact.dynamodb = aws_mock
        mock_launch.side_effect = inline_async(impact.impact_worker)
        seed_user(aws_mock)
        seed_connection(aws_mock)

        # Mock management role session
        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_accounts.return_value = [
            {'Id': '111', 'Name': 'Account1'},
            {'Id': '222', 'Name': 'Account2'},
        ]
        mock_s3_check.return_value = ['bucket-public-1']

        event = make_api_event(
            path_params={'connectionId': 'conn-1', 'settingId': 'storage-1'}
        )
        result = impact.get_impact(event, None)
        job = queued_job(aws_mock, result)
        assert job['status'] == 'complete'

        body = job['result']
        assert body['settingId'] == 'storage-1'
        assert body['totalAccounts'] == 2
        assert len(body['findings']) > 0

    @mock_aws
    def test_unsupported_setting(self, aws_mock):
        """get_impact should return 400 for unsupported setting IDs."""
        import impact

        impact.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)

        event = make_api_event(
            path_params={'connectionId': 'conn-1', 'settingId': 'unknown-99'}
        )
        result = impact.get_impact(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_connection_not_found(self, aws_mock):
        """get_impact should return 404 if connection doesn't exist."""
        import impact

        impact.dynamodb = aws_mock
        seed_user(aws_mock)

        event = make_api_event(
            path_params={'connectionId': 'no-such', 'settingId': 'storage-1'}
        )
        result = impact.get_impact(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    def test_unauthorized_tenant(self, aws_mock):
        """get_impact should return 403 for wrong tenant."""
        import impact

        impact.dynamodb = aws_mock
        seed_user(aws_mock, tenant_id='t-attacker')
        seed_connection(aws_mock, tenant_id='t-victim')

        event = make_api_event(
            path_params={'connectionId': 'conn-1', 'settingId': 'storage-1'}
        )
        result = impact.get_impact(event, None)
        assert result['statusCode'] == 403


class TestAssessIamUserMfa:
    @patch('impact.chained_assume_role')
    @patch('impact.check_iam_user_mfa')
    def test_lists_console_users_without_mfa(self, mock_mfa, mock_chain):
        from impact import _assess_iam_user_mfa

        mock_chain.return_value = MagicMock()
        mock_mfa.return_value = {
            'compliant': False,
            'findings': ['bob has console access but no MFA device'],
        }
        findings = _assess_iam_user_mfa(MagicMock(), [{'Id': '111', 'Name': 'Acc1'}])
        assert len(findings) == 1
        assert findings[0]['accountId'] == '111'
        assert findings[0]['count'] == 1
        assert 'bob' in findings[0]['findings'][0]
        assert 'cannot be automated' in findings[0]['action']

    @patch('impact.chained_assume_role')
    @patch('impact.check_iam_user_mfa')
    def test_skips_compliant_accounts(self, mock_mfa, mock_chain):
        from impact import _assess_iam_user_mfa

        mock_chain.return_value = MagicMock()
        mock_mfa.return_value = {'compliant': True, 'findings': []}
        findings = _assess_iam_user_mfa(MagicMock(), [{'Id': '111', 'Name': 'Acc1'}])
        assert findings == []


class TestAssessEbsEncryption:
    @patch('impact.chained_assume_role')
    @patch('impact.get_all_regions')
    def test_detects_unencrypted_regions(self, mock_regions, mock_chain):
        """_assess_ebs_encryption should detect regions without EBS encryption and count volumes."""
        from impact import _assess_ebs_encryption

        mock_session = MagicMock()
        mock_chain.return_value = mock_session
        mock_regions.return_value = ['us-east-1', 'us-west-2']

        mock_ec2 = MagicMock()
        mock_ec2.get_ebs_encryption_by_default.return_value = {
            'EbsEncryptionByDefault': False
        }
        # Mock describe_volumes paginator
        mock_paginator = MagicMock()
        mock_paginator.paginate.return_value = [
            {'Volumes': [
                {'VolumeId': 'vol-1', 'Encrypted': False},
                {'VolumeId': 'vol-2', 'Encrypted': True},
                {'VolumeId': 'vol-3', 'Encrypted': False},
            ]}
        ]
        mock_ec2.get_paginator.return_value = mock_paginator
        mock_session.client.return_value = mock_ec2

        mgmt_session = MagicMock()
        accounts = [{'Id': '111', 'Name': 'Acc1'}]
        findings = _assess_ebs_encryption(mgmt_session, accounts)

        assert len(findings) == 1
        assert findings[0]['accountId'] == '111'
        assert findings[0]['count'] == 2  # Both regions unencrypted
        # New volume count fields
        assert findings[0]['totalVolumes'] == 6  # 3 per region x 2 regions
        assert findings[0]['unencryptedVolumes'] == 4  # 2 per region x 2 regions
        assert 'volumeDetails' in findings[0]
        assert len(findings[0]['volumeDetails']) == 2
        assert findings[0]['awsDocUrl'] == 'https://docs.aws.amazon.com/ebs/latest/userguide/ebs-encryption.html'
        assert 'guidance' in findings[0]
        assert 'NEW volumes' in findings[0]['guidance']

