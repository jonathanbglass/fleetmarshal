"""Tests for remediation.py — DynamoDB lookup, cross-account S3/EC2 remediation, dry-run, audit."""
import json
import pytest
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection, seed_tenant, inline_async, queued_job
from boto3.dynamodb.conditions import Key


class TestRemediate:
    @mock_aws
    @patch('jobs.launch_async')
    def test_dry_run_returns_preview(self, mock_launch, aws_mock):
        """remediate with dryRun=true should return preview without applying changes."""
        import remediation

        remediation.dynamodb = aws_mock
        remediation.IS_OFFLINE = None
        mock_launch.side_effect = inline_async(remediation.remediate_worker)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock)

        # Patch _dry_run_preview at runtime after import
        original = remediation._dry_run_preview
        remediation._dry_run_preview = lambda conn, sid, log: {
            'accounts': [{'accountId': '111', 'impact': 'Would block public access'}]
        }

        try:
            event = make_api_event(body={
                'connectionId': 'conn-1',
                'settingId': 'storage-1',
                'dryRun': True,
            })

            result = remediation.remediate(event, None)
            job = queued_job(aws_mock, result)
            assert job['status'] == 'complete'
            body = job['result']
            assert body.get('dryRun') is True
            assert 'executionLog' in body
        finally:
            remediation._dry_run_preview = original

    @mock_aws
    def test_rejects_non_admin(self, aws_mock):
        """remediate should return 403 for non-Admin users."""
        import remediation

        remediation.dynamodb = aws_mock
        seed_user(aws_mock, role='Member')
        seed_connection(aws_mock)

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'settingId': 'storage-1',
        })
        result = remediation.remediate(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_connection_not_found(self, aws_mock):
        """remediate should return 404 for missing connection."""
        import remediation

        remediation.dynamodb = aws_mock
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)

        event = make_api_event(body={
            'connectionId': 'no-such',
            'settingId': 'storage-1',
        })
        result = remediation.remediate(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    def test_unauthorized_connection(self, aws_mock):
        """remediate should return 404 for connections owned by another tenant."""
        import remediation

        remediation.dynamodb = aws_mock
        remediation.IS_OFFLINE = None
        seed_tenant(aws_mock, tenant_id='t-attacker', tier='pro')
        seed_tenant(aws_mock, tenant_id='t-victim', tier='pro')
        seed_user(aws_mock, tenant_id='t-attacker')
        seed_connection(aws_mock, tenant_id='t-victim')

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'settingId': 'storage-1',
        })
        result = remediation.remediate(event, None)
        # Module returns 404 to avoid leaking connection existence
        assert result['statusCode'] == 404

    @mock_aws
    def test_missing_required_fields(self, aws_mock):
        """remediate should return 400 if connectionId or settingId is missing."""
        import remediation

        remediation.dynamodb = aws_mock
        seed_user(aws_mock)

        event = make_api_event(body={'connectionId': 'conn-1'})
        result = remediation.remediate(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_dry_run_preview_bedrock4(self, aws_mock):
        """_dry_run_preview for bedrock-4 should return correct action descriptions."""
        import remediation

        remediation.dynamodb = aws_mock
        conn = {'id': 'conn-1'}
        
        with patch('common.aws_lib.assume_role') as mock_assume, \
             patch('common.aws_lib.get_all_accounts', return_value=[]):
            preview = remediation._dry_run_preview(conn, 'bedrock-4', lambda m, t: None)
            
        assert len(preview) == 1
        assert "AISERVICES_OPT_OUT_POLICY type will be enabled" in preview[0]['action']
        assert "AI model training opt-out will be enforced" in preview[0]['impact']

    @mock_aws
    def test_dry_run_preview_iam3_lists_users_without_mfa(self, aws_mock):
        """iam-3 preview inventories console users missing MFA and does not claim a fix."""
        import remediation

        remediation.dynamodb = aws_mock
        conn = {'id': 'conn-1', 'roleArn': 'arn:aws:iam::111:role/FleetMarshalRole'}
        mock_session = MagicMock()
        mock_session.client.return_value.get_caller_identity.return_value = {'Account': '111'}

        with patch('common.aws_lib.assume_role', return_value=mock_session), \
             patch('common.aws_lib.get_all_accounts', return_value=[
                 {'Id': '111', 'Name': 'Mgmt'},
                 {'Id': '222', 'Name': 'Member'},
             ]), \
             patch('common.aws_lib.chained_assume_role', return_value=MagicMock()), \
             patch('common.scanners.check_iam_user_mfa', return_value={
                 'compliant': False,
                 'findings': ['alice has console access but no MFA device'],
             }):
            preview = remediation._dry_run_preview(conn, 'iam-3', lambda m, t: None)

        assert preview
        assert any('cannot enroll MFA' in (p.get('action') or '') for p in preview)
        account_rows = [p for p in preview if p.get('accountId')]
        assert len(account_rows) == 2
        assert 'alice has console access but no MFA device' in account_rows[0]['findings']
        assert 'No preview available' not in str(preview)

    @mock_aws
    def test_log_audit_uses_remediation_category(self, aws_mock):
        """Remediation audit entries must use category='remediation' so they filter in the Audit Log."""
        import remediation
        import common.audit as audit_mod

        remediation.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock

        remediation._log_audit(
            {'tenantId': 't-123', 'email': 'admin@test.com'},
            'conn-1',
            'storage-1',
            'Fixed 2 accounts',
            result='success',
        )

        table = aws_mock.Table('fleetmarshal-audit-trail-test')
        items = table.query(
            KeyConditionExpression=Key('tenantId').eq('t-123'),
        )['Items']
        assert len(items) == 1
        assert items[0]['action'] == 'remediate_storage-1'
        assert items[0]['category'] == 'remediation'
        assert items[0]['result'] == 'success'
        assert items[0]['connectionId'] == 'conn-1'

    @mock_aws
    @patch('jobs.launch_async')
    def test_scan_only_iam3_warns_instead_of_fixing(self, mock_launch, aws_mock):
        """iam-3 has no Lambda Fix; worker should log the scan-only reason."""
        import remediation

        remediation.dynamodb = aws_mock
        remediation.IS_OFFLINE = None
        mock_launch.side_effect = inline_async(remediation.remediate_worker)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock)

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'settingId': 'iam-3',
        })
        result = remediation.remediate(event, None)
        job = queued_job(aws_mock, result)
        assert job['status'] == 'complete'
        log = (job.get('result') or {}).get('executionLog') or []
        messages = ' '.join(e.get('message', '') for e in log)
        assert 'cannot enroll MFA' in messages
        assert 'No auto-remediation implemented' not in messages

