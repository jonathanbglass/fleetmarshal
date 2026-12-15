"""Tests for scan.py — trigger_scan and get_results DynamoDB + cross-account calls."""
import json
import pytest
from decimal import Decimal
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection
from boto3.dynamodb.conditions import Key


class TestGetResults:
    def _seed_scan(self, ddb, conn_id='conn-1', scan_id='scan-001', score=85):
        table = ddb.Table('fleetmarshal-scan-results-test')
        table.put_item(Item={
            'connectionId': conn_id,
            'scanId': scan_id,
            'score': Decimal(str(score)),
            'timestamp': Decimal('1700000000'),
            'results': [
                {'settingId': 'storage-1', 'status': 'PASS'},
                {'settingId': 'iam-1', 'status': 'FAIL'},
            ],
        })

    @mock_aws
    def test_returns_latest_scan(self, aws_mock):
        """get_results should return the latest scan for a connection."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)
        seed_connection(aws_mock)

        self._seed_scan(aws_mock)
        self._seed_scan(aws_mock, scan_id='scan-002', score=90)

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan.get_results(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        # get_results returns a single dict (the latest scan), not a list
        assert isinstance(body, dict)
        assert 'scanId' in body or 'connectionId' in body
        assert result['headers']['ETag']
        assert result['headers']['Cache-Control'].startswith('private')

        event['headers'] = {'If-None-Match': result['headers']['ETag']}
        again = scan.get_results(event, None)
        assert again['statusCode'] == 304
        assert again['body'] == ''

    @mock_aws
    def test_returns_empty_for_no_scans(self, aws_mock):
        """get_results should return empty dict when no scans exist."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)
        seed_connection(aws_mock)

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan.get_results(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert isinstance(body, dict)

    @mock_aws
    def test_returns_empty_for_wrong_tenant(self, aws_mock):
        """get_results should return empty dict for connections owned by another tenant."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock, tenant_id='t-attacker')
        seed_connection(aws_mock, tenant_id='t-victim')

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan.get_results(event, None)
        # The module returns 200 with empty dict to avoid leaking existence
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body == {}


class TestTriggerScan:
    @mock_aws
    @patch('scan.lambda_client')
    def test_trigger_scan_returns_202_and_invokes_worker(self, mock_lambda, aws_mock):
        """trigger_scan should return 202 and invoke scanWorker asynchronously."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)
        seed_connection(aws_mock, isControlTower=False)

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan.trigger_scan(event, None)
        assert result['statusCode'] == 202

        body = json.loads(result['body'])
        assert body['scanStatus'] == 'scanning'

        # Verify Lambda was invoked async
        mock_lambda.invoke.assert_called_once()
        call_args = mock_lambda.invoke.call_args
        assert call_args[1]['InvocationType'] == 'Event'
        payload = json.loads(call_args[1]['Payload'])
        assert payload['connectionId'] == 'conn-1'
        assert payload['tenantId'] == 't-123'
        assert payload['userEmail'] == 'admin@test.com'
        assert payload['scanType'] == 'manual'

        # Verify connection was marked as scanning
        conn_table = aws_mock.Table('fleetmarshal-connections-test')
        conn = conn_table.get_item(Key={'id': 'conn-1'})['Item']
        assert conn['scanStatus'] == 'scanning'

    @mock_aws
    @patch('scan.lambda_client')
    def test_trigger_scan_writes_started_audit(self, mock_lambda, aws_mock):
        """trigger_scan should write a scan_started audit entry with category='scan'."""
        import scan
        import common.audit as audit_mod

        scan.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)
        seed_connection(aws_mock, isControlTower=False)

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan.trigger_scan(event, None)
        assert result['statusCode'] == 202

        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-123'),
        )['Items']
        assert len(items) == 1
        assert items[0]['action'] == 'scan_started'
        assert items[0]['category'] == 'scan'
        assert items[0]['connectionId'] == 'conn-1'
        assert items[0]['userEmail'] == 'admin@test.com'

    @mock_aws
    def test_trigger_scan_rejects_non_admin(self, aws_mock):
        """trigger_scan should return 403 for non-Admin users."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock, role='ReadOnly')
        seed_connection(aws_mock)

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan.trigger_scan(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_trigger_scan_connection_not_found(self, aws_mock):
        """trigger_scan should return 404 for missing connections."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)

        event = make_api_event(path_params={'connectionId': 'no-such'})
        result = scan.trigger_scan(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    @patch('scan.scan_all_accounts')
    @patch('scan.assume_role')
    @patch('scan.get_all_accounts')
    def test_trigger_scan_backfills_org_id(self, mock_accounts, mock_assume, mock_scan_all, aws_mock):
        """trigger_scan should update the connection's orgId from describe_organization()."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-unknown', isControlTower=False)

        # Seed at least one approved setting so we have something to scan
        settings_table = aws_mock.Table('fleetmarshal-approved-settings-test')
        settings_table.put_item(Item={
            'id': 'storage-1', 'name': 'S3 BPA', 'category': 'Storage',
            'severity': 'Critical', 'description': 'Test', 'reference': 'link'
        })

        # Mock the assume_role to return a session that provides org ID
        mock_session = MagicMock()
        mock_assume.return_value = mock_session

        mock_org = MagicMock()
        mock_org.describe_organization.return_value = {
            'Organization': {'Id': 'o-abc123real'}
        }
        mock_sts = MagicMock()
        mock_sts.get_caller_identity.return_value = {'Account': '123456789012'}

        def mock_client(service_name, **kwargs):
            if service_name == 'organizations':
                return mock_org
            if service_name == 'sts':
                return mock_sts
            if service_name == 'iam':
                raise Exception("no IAM mock")
            return MagicMock()

        mock_session.client.side_effect = mock_client

        mock_accounts.return_value = [
            {'Id': '123456789012', 'Name': 'MgmtAccount', 'Status': 'ACTIVE'}
        ]
        mock_scan_all.return_value = (
            {'storage-1': {'compliant': True, 'findings': []}},
            1  # reachable accounts
        )

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan._run_scan('conn-1')
        assert result['statusCode'] == 200

        # Verify orgId was backfilled in the connection record
        conn_table = aws_mock.Table('fleetmarshal-connections-test')
        updated_conn = conn_table.get_item(Key={'id': 'conn-1'})['Item']
        assert updated_conn['orgId'] == 'o-abc123real'

    @mock_aws
    @patch('scan.scan_all_accounts')
    @patch('scan.assume_role')
    @patch('scan.get_all_accounts')
    def test_trigger_scan_skips_org_id_on_failure(self, mock_accounts, mock_assume, mock_scan_all, aws_mock):
        """trigger_scan should not overwrite orgId if describe_organization() fails."""
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-existing', isControlTower=False)

        settings_table = aws_mock.Table('fleetmarshal-approved-settings-test')
        settings_table.put_item(Item={
            'id': 'storage-1', 'name': 'S3 BPA', 'category': 'Storage',
            'severity': 'Critical', 'description': 'Test', 'reference': 'link'
        })

        mock_session = MagicMock()
        mock_assume.return_value = mock_session

        mock_org = MagicMock()
        mock_org.describe_organization.side_effect = Exception("Access Denied")
        mock_sts = MagicMock()
        mock_sts.get_caller_identity.return_value = {'Account': '123456789012'}

        def mock_client(service_name, **kwargs):
            if service_name == 'organizations':
                return mock_org
            if service_name == 'sts':
                return mock_sts
            if service_name == 'iam':
                raise Exception("no IAM mock")
            return MagicMock()

        mock_session.client.side_effect = mock_client

        mock_accounts.return_value = [
            {'Id': '123456789012', 'Name': 'MgmtAccount', 'Status': 'ACTIVE'}
        ]
        mock_scan_all.return_value = (
            {'storage-1': {'compliant': True, 'findings': []}},
            1
        )

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan._run_scan('conn-1')
        assert result['statusCode'] == 200

        # orgId should remain unchanged since describe_organization() failed
        conn_table = aws_mock.Table('fleetmarshal-connections-test')
        updated_conn = conn_table.get_item(Key={'id': 'conn-1'})['Item']
        assert updated_conn['orgId'] == 'o-existing'

    @mock_aws
    @patch('scan.scan_all_accounts')
    @patch('scan.assume_role')
    @patch('scan.get_all_accounts')
    def test_run_scan_writes_completed_audit(self, mock_accounts, mock_assume, mock_scan_all, aws_mock):
        """_run_scan should write scan_completed with category='scan'."""
        import scan
        import common.audit as audit_mod

        scan.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_user(aws_mock)
        seed_connection(aws_mock, isControlTower=False)

        aws_mock.Table('fleetmarshal-approved-settings-test').put_item(Item={
            'id': 'storage-1', 'name': 'S3 BPA', 'category': 'Storage',
            'severity': 'Critical', 'description': 'Test', 'reference': 'link'
        })

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_session.client.return_value = MagicMock(
            describe_organization=MagicMock(return_value={'Organization': {'Id': 'o-x'}}),
            get_caller_identity=MagicMock(return_value={'Account': '123456789012'}),
        )
        mock_accounts.return_value = [
            {'Id': '123456789012', 'Name': 'MgmtAccount', 'Status': 'ACTIVE'}
        ]
        mock_scan_all.return_value = (
            {'storage-1': {'compliant': True, 'findings': []}},
            1,
        )

        result = scan._run_scan(
            'conn-1', tenant_id='t-123', user_email='admin@test.com', scan_type='manual'
        )
        assert result['statusCode'] == 200

        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-123'),
        )['Items']
        assert len(items) == 1
        assert items[0]['action'] == 'scan_completed'
        assert items[0]['category'] == 'scan'
        assert items[0]['userEmail'] == 'admin@test.com'
        details = json.loads(items[0]['details'])
        assert details['scanType'] == 'manual'
        assert details['score'] == 100

    @mock_aws
    def test_scan_worker_logs_failure(self, aws_mock):
        """scan_worker should write scan_failed with category='scan' when _run_scan raises."""
        import scan
        import common.audit as audit_mod

        scan.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock
        seed_connection(aws_mock)

        with patch.object(scan, '_run_scan', side_effect=RuntimeError('boom')):
            with pytest.raises(RuntimeError, match='boom'):
                scan.scan_worker({
                    'connectionId': 'conn-1',
                    'tenantId': 't-123',
                    'userEmail': 'admin@test.com',
                    'scanType': 'manual',
                }, None)

        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-123'),
        )['Items']
        assert len(items) == 1
        assert items[0]['action'] == 'scan_failed'
        assert items[0]['category'] == 'scan'
        assert items[0]['result'] == 'failure'


class TestScanTimeoutWatchdog:
    def test_watchdog_delay_leaves_buffer_before_lambda_timeout(self):
        import scan

        assert scan._watchdog_delay_seconds(120_000) == 110.0
        assert scan._watchdog_delay_seconds(5_000) == 1.0
        assert scan._watchdog_delay_seconds(None) is None
        assert scan._watchdog_delay_seconds(0) is None

    @mock_aws
    def test_mark_scan_timed_out_sets_error_status(self, aws_mock):
        import scan

        scan.dynamodb = aws_mock
        scan.IS_OFFLINE = None
        seed_connection(aws_mock, scanStatus='scanning')

        scan._mark_scan_timed_out('conn-1')
        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']
        assert conn['scanStatus'] == 'error'
