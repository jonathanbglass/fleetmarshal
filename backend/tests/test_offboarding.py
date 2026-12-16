"""Tests for tenant offboarding module."""
import json
import time
import pytest
from unittest.mock import patch, MagicMock
from moto import mock_aws
from boto3.dynamodb.conditions import Key

from tests.conftest import make_api_event, seed_user, seed_tenant, seed_connection


class TestTrialExpiration:
    """Test nightly trial expiration check."""

    @mock_aws
    def test_expires_trial_past_due(self, aws_mock):
        """Tenant with expired trial should be set to disabled."""
        ddb = aws_mock
        # Seed tenant with trial that expired yesterday
        expired_ts = int(time.time()) - 86400
        ddb.Table('fleetmarshal-tenants-test').put_item(Item={
            'tenantId': 't-expired',
            'businessName': 'Expired Org',
            'tier': 'free_trial',
            'trialEndsAt': expired_ts,
            'maxAccounts': 10,
            'maxOrganizations': 1,
        })
        # Seed admin user for email
        ddb.Table('fleetmarshal-users-test').put_item(Item={
            'email': 'admin@expired.com',
            'tenantId': 't-expired',
            'role': 'Admin',
        })

        # Also seed an active tenant that should NOT be expired
        seed_tenant(ddb, tenant_id='t-active', tier='free_trial')
        ddb.Table('fleetmarshal-tenants-test').update_item(
            Key={'tenantId': 't-active'},
            UpdateExpression='SET trialEndsAt = :t',
            ExpressionAttributeValues={':t': int(time.time()) + 86400 * 15}  # 15 days from now
        )

        import boto3
        ses_client = boto3.client('ses', region_name='us-east-1')
        ses_client.verify_email_identity(EmailAddress='noreply@example.com')

        from offboarding import check_trial_expirations
        result = check_trial_expirations({}, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['expired'] == 1
        assert body['purged'] == 0

        # Verify tenant was disabled
        tenant = ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-expired'}
        ).get('Item')
        assert tenant['tier'] == 'disabled'
        assert 'disabledAt' in tenant

        # Verify active tenant is still active
        active = ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-active'}
        ).get('Item')
        assert active['tier'] == 'free_trial'

    @mock_aws
    def test_skips_tenant_with_subscription(self, aws_mock):
        """Tenant with expired trial but active subscription should NOT be disabled."""
        ddb = aws_mock
        expired_ts = int(time.time()) - 86400
        ddb.Table('fleetmarshal-tenants-test').put_item(Item={
            'tenantId': 't-paying',
            'businessName': 'Paying Org',
            'tier': 'free_trial',
            'trialEndsAt': expired_ts,
            'stripeSubscriptionId': 'sub_123',
            'maxAccounts': 10,
            'maxOrganizations': 1,
        })

        from offboarding import check_trial_expirations
        result = check_trial_expirations({}, {})

        body = json.loads(result['body'])
        assert body['expired'] == 0

        tenant = ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-paying'}
        ).get('Item')
        assert tenant['tier'] == 'free_trial'

    @mock_aws
    def test_billing_off_does_not_expire_or_purge(self, aws_mock, monkeypatch):
        """A self-hosted install with billing off never disables or deletes tenants."""
        monkeypatch.setenv('BILLING_ENABLED', 'false')
        ddb = aws_mock
        expired_ts = int(time.time()) - 86400
        grace_start = int(time.time()) - (8 * 86400)
        ddb.Table('fleetmarshal-tenants-test').put_item(Item={
            'tenantId': 't-selfhost',
            'businessName': 'Self Host',
            'tier': 'free_trial',
            'trialEndsAt': expired_ts,
            'maxAccounts': 10,
            'maxOrganizations': 1,
        })
        ddb.Table('fleetmarshal-tenants-test').put_item(Item={
            'tenantId': 't-disabled',
            'businessName': 'Keep Me',
            'tier': 'disabled',
            'disabledAt': grace_start,
            'maxAccounts': 10,
            'maxOrganizations': 1,
        })
        ddb.Table('fleetmarshal-users-test').put_item(Item={
            'email': 'owner@example.com',
            'tenantId': 't-disabled',
            'role': 'Admin',
        })

        from offboarding import check_trial_expirations
        result = check_trial_expirations({}, {})
        body = json.loads(result['body'])
        assert body['expired'] == 0
        assert body['purged'] == 0
        assert body['reason'] == 'billing_disabled'

        still_trial = ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-selfhost'}
        ).get('Item')
        assert still_trial['tier'] == 'free_trial'
        still_disabled = ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-disabled'}
        ).get('Item')
        assert still_disabled['tier'] == 'disabled'
        assert ddb.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'owner@example.com'}
        ).get('Item') is not None


class TestDataPurge:
    """Test full tenant data purge."""

    @mock_aws
    def test_purges_all_tenant_data(self, aws_mock):
        """Purge should delete data across all tables."""
        ddb = aws_mock
        tenant_id = 't-purge'

        # Seed tenant + user
        ddb.Table('fleetmarshal-tenants-test').put_item(Item={
            'tenantId': tenant_id, 'tier': 'disabled', 'businessName': 'Gone Org',
            'maxAccounts': 10, 'maxOrganizations': 1,
        })
        ddb.Table('fleetmarshal-users-test').put_item(Item={
            'email': 'user@gone.com', 'tenantId': tenant_id, 'role': 'Admin',
        })

        # Seed connection + scan result
        ddb.Table('fleetmarshal-connections-test').put_item(Item={
            'id': 'conn-purge', 'tenantId': tenant_id, 'name': 'Test',
        })
        ddb.Table('fleetmarshal-scan-results-test').put_item(Item={
            'connectionId': 'conn-purge', 'scanId': 'scan-1',
            'timestamp': 123, 'score': 80,
        })

        # Seed audit log
        ddb.Table('fleetmarshal-audit-trail-test').put_item(Item={
            'tenantId': tenant_id, 'timestamp': '2026-03-10T00:00:00Z',
            'action': 'test',
        })

        # Seed invitation
        ddb.Table('fleetmarshal-invitations-test').put_item(Item={
            'token': 'inv-purge', 'tenantId': tenant_id, 'email': 'invitee@gone.com',
            'status': 'pending', 'createdAt': 123, 'expiresAt': 999,
        })

        from offboarding import purge_tenant_data
        purge_tenant_data(tenant_id)

        # Verify all data deleted
        assert ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': tenant_id}).get('Item') is None
        assert ddb.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'user@gone.com'}).get('Item') is None
        assert ddb.Table('fleetmarshal-connections-test').get_item(
            Key={'id': 'conn-purge'}).get('Item') is None

        scans = ddb.Table('fleetmarshal-scan-results-test').query(
            KeyConditionExpression=Key('connectionId').eq('conn-purge')
        ).get('Items', [])
        assert len(scans) == 0

        audits = ddb.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq(tenant_id)
        ).get('Items', [])
        assert len(audits) == 0


class TestDisabledTierGating:
    """Test that disabled tenants are rejected from API."""

    @mock_aws
    def test_disabled_tenant_raises_exception(self, aws_mock):
        """get_user_tenant should raise TenantDisabledException for disabled tenants."""
        ddb = aws_mock
        seed_user(ddb)
        ddb.Table('fleetmarshal-tenants-test').put_item(Item={
            'tenantId': 't-123',
            'tier': 'disabled',
            'businessName': 'Disabled Org',
            'maxAccounts': 10,
            'maxOrganizations': 1,
        })

        event = make_api_event()

        from common.utils import TenantDisabledException, get_user_tenant
        with pytest.raises(TenantDisabledException):
            get_user_tenant(event)

    @mock_aws
    def test_active_tenant_passes(self, aws_mock):
        """Active tenant should pass through get_user_tenant normally."""
        ddb = aws_mock
        seed_tenant(ddb, tier='pro')
        seed_user(ddb)

        event = make_api_event()

        from common.utils import get_user_tenant
        user = get_user_tenant(event)
        assert user['tier'] == 'pro'


class TestDataExport:
    """Test data export endpoint."""

    @mock_aws
    def test_exports_scans_and_audit_logs(self, aws_mock):
        """Export should return scan results and audit logs as JSON."""
        ddb = aws_mock
        seed_tenant(ddb)
        seed_user(ddb)
        seed_connection(ddb)

        # Seed scan result
        ddb.Table('fleetmarshal-scan-results-test').put_item(Item={
            'connectionId': 'conn-1', 'scanId': 'scan-export-1',
            'timestamp': 1710000000, 'score': 85,
            'details': [{'id': 'iam-1', 'status': 'Compliant'}],
        })

        # Seed audit log
        ddb.Table('fleetmarshal-audit-trail-test').put_item(Item={
            'tenantId': 't-123', 'timestamp': '2026-03-10T00:00:00Z',
            'action': 'scan_triggered', 'connectionId': 'conn-1',
        })

        event = make_api_event()

        from offboarding import export_tenant_data
        result = export_tenant_data(event, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert 'exportedAt' in body
        assert len(body['scanResults']) == 1
        assert body['scanResults'][0]['score'] == 85
        assert len(body['auditLogs']) == 1

    @mock_aws
    def test_export_non_admin_rejected(self, aws_mock):
        """Non-admin users cannot export data."""
        ddb = aws_mock
        seed_tenant(ddb)
        seed_user(ddb, role='Viewer')

        event = make_api_event()

        from offboarding import export_tenant_data
        result = export_tenant_data(event, {})

        assert result['statusCode'] == 403
