"""Tests for scheduled_scan.py — verifies scheduled scans use the real scanner engine."""
import json
import pytest
from decimal import Decimal
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import seed_connection
from boto3.dynamodb.conditions import Key


class TestScheduledScanUsesRealScanners:
    """Verify that scheduled scans call scan_all_accounts() instead of hardcoded logic."""

    def _seed_approved_settings(self, ddb, settings=None):
        """Seed approved settings table with realistic entries."""
        table = ddb.Table('fleetmarshal-approved-settings-test')
        if settings is None:
            settings = [
                {'id': 'iam-1', 'name': 'Root User SCP', 'category': 'IAM'},
                {'id': 'iam-2', 'name': 'MFA on Root', 'category': 'IAM'},
                {'id': 'iam-3', 'name': 'MFA for IAM Users', 'category': 'IAM'},
                {'id': 'iam-4', 'name': 'Access Key Rotation', 'category': 'IAM'},
                {'id': 'iam-5', 'name': 'Password Policy', 'category': 'IAM'},
                {'id': 'logging-1', 'name': 'CloudTrail Enabled', 'category': 'Logging'},
                {'id': 'logging-2', 'name': 'Log Validation', 'category': 'Logging'},
                {'id': 'logging-3', 'name': 'S3 Logging on CT Bucket', 'category': 'Logging'},
                {'id': 'storage-1', 'name': 'S3 BPA', 'category': 'Storage'},
                {'id': 'storage-2', 'name': 'S3 Encryption', 'category': 'Storage'},
                {'id': 'storage-3', 'name': 'EBS Encryption', 'category': 'Storage'},
                {'id': 'network-1', 'name': 'No Default VPCs', 'category': 'Network'},
                {'id': 'network-2', 'name': 'Restrict SSH', 'category': 'Network'},
                {'id': 'network-3', 'name': 'Restrict RDP', 'category': 'Network'},
                {'id': 'db-1', 'name': 'DynamoDB PITR', 'category': 'Database'},
                {'id': 'monitor-1', 'name': 'Unauthorized API Alarm', 'category': 'Monitoring'},
            ]
        for s in settings:
            table.put_item(Item=s)
        return settings

    @mock_aws
    @patch('scheduled_scan.check_and_notify')
    @patch('scheduled_scan.scan_all_accounts')
    @patch('scheduled_scan.get_all_accounts')
    @patch('scheduled_scan.assume_role')
    def test_calls_scan_all_accounts(self, mock_assume, mock_get_accounts,
                                      mock_scan_all, mock_notify, aws_mock):
        """Scheduled scan must call scan_all_accounts() for each connection."""
        import scheduled_scan
        import common.audit as audit_mod

        scheduled_scan.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock

        seed_connection(aws_mock, conn_id='conn-1', tenant_id='t-1',
                        name='Forensics as a Service',
                        roleArn='arn:aws:iam::111111111111:role/FM',
                        externalId='ext-1')
        self._seed_approved_settings(aws_mock)

        mock_session = MagicMock()
        mock_assume.return_value = mock_session

        mock_org = MagicMock()
        mock_org.describe_organization.return_value = {
            'Organization': {'Id': 'o-abc123'}
        }
        mock_session.client.return_value = mock_org

        mock_get_accounts.return_value = [
            {'Id': '111111111111', 'Name': 'MgmtAccount', 'Status': 'ACTIVE'},
            {'Id': '222222222222', 'Name': 'Member1', 'Status': 'ACTIVE'},
        ]

        # Simulate scan_all_accounts returning 13/16 compliant (81%)
        mock_scan_all.return_value = (
            {
                'iam-1': {'compliant': True, 'findings': []},
                'iam-2': {'compliant': True, 'findings': []},
                'iam-3': {'compliant': True, 'findings': []},
                'iam-4': {'compliant': False, 'findings': ['Key too old']},
                'iam-5': {'compliant': True, 'findings': []},
                'logging-1': {'compliant': True, 'findings': []},
                'logging-2': {'compliant': True, 'findings': []},
                'logging-3': {'compliant': False, 'findings': ['No logging']},
                'storage-1': {'compliant': True, 'findings': []},
                'storage-2': {'compliant': True, 'findings': []},
                'storage-3': {'compliant': True, 'findings': []},
                'network-1': {'compliant': False, 'findings': ['Default VPC']},
                'network-2': {'compliant': True, 'findings': []},
                'network-3': {'compliant': True, 'findings': []},
                'db-1': {'compliant': True, 'findings': []},
                'monitor-1': {'compliant': True, 'findings': []},
            },
            2  # reachable accounts
        )

        result = scheduled_scan.handler({}, None)
        assert result['statusCode'] == 200

        # Verify scan_all_accounts was called (not hardcoded logic)
        mock_scan_all.assert_called_once()
        call_args = mock_scan_all.call_args
        assert call_args[0][0] == mock_session  # mgmt_session
        assert len(call_args[0][1]) == 2  # 2 accounts

        # Verify score is 81% (13/16) — same as manual scan would produce
        body = json.loads(result['body'])
        assert body['results'][0]['score'] == 81

        # Verify DynamoDB was updated with correct fields
        conn_table = aws_mock.Table('fleetmarshal-connections-test')
        updated = conn_table.get_item(Key={'id': 'conn-1'})['Item']
        assert int(updated['complianceScore']) == 81
        assert int(updated['totalAccounts']) == 2
        assert int(updated['reachableAccounts']) == 2
        assert updated['scanStatus'] == 'complete'
        assert updated['orgId'] == 'o-abc123'

        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-1'),
        )['Items']
        assert len(items) == 1
        assert items[0]['action'] == 'scan_completed'
        assert items[0]['category'] == 'scan'
        assert items[0]['userEmail'] == 'system'
        details = json.loads(items[0]['details'])
        assert details['scanType'] == 'scheduled'
        assert details['score'] == 81

    @mock_aws
    @patch('scheduled_scan.check_and_notify')
    @patch('scheduled_scan.scan_all_accounts')
    @patch('scheduled_scan.get_all_accounts')
    @patch('scheduled_scan.assume_role')
    def test_score_matches_manual_scan(self, mock_assume, mock_get_accounts,
                                       mock_scan_all, mock_notify, aws_mock):
        """Given the same scanner results, scheduled and manual scan must produce identical scores."""
        import scheduled_scan
        import scan

        scheduled_scan.dynamodb = aws_mock
        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None

        seed_connection(aws_mock, conn_id='conn-1', tenant_id='t-1',
                        name='Test Org',
                        roleArn='arn:aws:iam::111111111111:role/FM',
                        externalId='ext-1')

        # Seed a minimal set of settings
        settings = [
            {'id': 'storage-1', 'name': 'S3 BPA', 'category': 'Storage',
             'severity': 'Critical', 'description': 'Test', 'reference': 'link'},
            {'id': 'iam-2', 'name': 'MFA on Root', 'category': 'IAM',
             'severity': 'Critical', 'description': 'Test', 'reference': 'link'},
            {'id': 'network-1', 'name': 'No Default VPCs', 'category': 'Network',
             'severity': 'High', 'description': 'Test', 'reference': 'link'},
        ]
        self._seed_approved_settings(aws_mock, settings=settings)

        # Shared scanner output: 2/3 compliant = 66%
        shared_findings = (
            {
                'storage-1': {'compliant': True, 'findings': []},
                'iam-2': {'compliant': True, 'findings': []},
                'network-1': {'compliant': False, 'findings': ['Default VPC exists']},
            },
            1  # reachable
        )

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_org = MagicMock()
        mock_org.describe_organization.return_value = {
            'Organization': {'Id': 'o-test'}
        }
        mock_sts = MagicMock()
        mock_sts.get_caller_identity.return_value = {'Account': '111111111111'}

        def mock_client(service_name, **kwargs):
            if service_name == 'organizations':
                return mock_org
            if service_name == 'sts':
                return mock_sts
            return MagicMock()

        mock_session.client.side_effect = mock_client

        mock_get_accounts.return_value = [
            {'Id': '111111111111', 'Name': 'MgmtAccount', 'Status': 'ACTIVE'}
        ]
        mock_scan_all.return_value = shared_findings

        # Run scheduled scan
        scheduled_result = scheduled_scan.handler({}, None)
        scheduled_body = json.loads(scheduled_result['body'])
        scheduled_score = scheduled_body['results'][0]['score']

        # Reset mocks for manual scan
        mock_scan_all.reset_mock()
        mock_assume.reset_mock()
        mock_get_accounts.reset_mock()
        mock_assume.return_value = mock_session
        mock_get_accounts.return_value = [
            {'Id': '111111111111', 'Name': 'MgmtAccount', 'Status': 'ACTIVE'}
        ]
        mock_scan_all.return_value = shared_findings

        # Seed user for manual scan (requires auth)
        from tests.conftest import seed_user
        seed_user(aws_mock)

        # Run manual scan via _run_scan
        with patch('scan.scan_all_accounts', mock_scan_all), \
             patch('scan.assume_role', mock_assume), \
             patch('scan.get_all_accounts', mock_get_accounts):
            manual_result = scan._run_scan('conn-1')

        manual_body = json.loads(manual_result['body'])
        manual_score = manual_body['score']

        # Scores must match
        assert scheduled_score == manual_score == 66

    @mock_aws
    @patch('scheduled_scan.check_and_notify')
    @patch('scheduled_scan.assume_role')
    def test_handles_connection_failure_gracefully(self, mock_assume, mock_notify, aws_mock):
        """A single connection failure should not crash the entire batch."""
        import scheduled_scan
        import common.audit as audit_mod

        scheduled_scan.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock

        seed_connection(aws_mock, conn_id='conn-ok', tenant_id='t-1',
                        name='Good Org',
                        roleArn='arn:aws:iam::111111111111:role/FM')
        seed_connection(aws_mock, conn_id='conn-fail', tenant_id='t-1',
                        name='Bad Org',
                        roleArn='arn:aws:iam::999999999999:role/FM')
        self._seed_approved_settings(aws_mock, settings=[
            {'id': 'storage-1', 'name': 'S3 BPA', 'category': 'Storage'},
        ])

        call_count = 0

        def side_effect(role_arn, external_id=None):
            nonlocal call_count
            call_count += 1
            if '999999999999' in role_arn:
                raise Exception("AccessDenied: cannot assume role")
            mock_session = MagicMock()
            mock_session.client.return_value = MagicMock(
                describe_organization=MagicMock(
                    return_value={'Organization': {'Id': 'o-ok'}}
                )
            )
            return mock_session

        mock_assume.side_effect = side_effect

        with patch('scheduled_scan.get_all_accounts', return_value=[
            {'Id': '111111111111', 'Name': 'Acct1', 'Status': 'ACTIVE'}
        ]), patch('scheduled_scan.scan_all_accounts', return_value=(
            {'storage-1': {'compliant': True, 'findings': []}}, 1
        )):
            result = scheduled_scan.handler({}, None)

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        results = body['results']

        # Both connections should be in results
        assert len(results) == 2

        statuses = {r['name']: r['status'] for r in results}
        assert statuses['Good Org'] == 'success'
        assert statuses['Bad Org'] == 'error'

        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-1'),
        )['Items']
        actions = {i['action'] for i in items}
        assert 'scan_completed' in actions
        assert 'scan_failed' in actions
        failed = next(i for i in items if i['action'] == 'scan_failed')
        assert failed['category'] == 'scan'
        assert failed['result'] == 'failure'
