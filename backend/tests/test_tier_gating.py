"""Tests for tier-based gating of remediation and revert endpoints."""
import json
import pytest
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_tenant, seed_connection


class TestRemediationTierGating:
    """POST /remediate should return 403 when tenant is on free_trial tier."""

    @mock_aws
    def test_free_trial_blocked(self, aws_mock):
        """Free-trial tenant Admin gets 403 with upgradeRequired."""
        import remediation
        import common.utils as utils

        utils.users_table = aws_mock.Table('fleetmarshal-users-test')
        utils.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-trial', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-trial', name='Trial Org', tier='free_trial')
        seed_connection(aws_mock, conn_id='conn-1', tenant_id='t-trial')

        event = make_api_event(
            body={'connectionId': 'conn-1', 'settingId': 'storage-1'},
            email='admin@test.com'
        )

        result = remediation.remediate(event, None)
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert body.get('upgradeRequired') is True
        assert 'Pro subscription' in body.get('message', '')

    @mock_aws
    def test_pro_tier_passes_gate(self, aws_mock):
        """Pro-tier tenant should pass the tier check (may fail later due to AWS mock, but NOT on tier)."""
        import remediation
        import common.utils as utils

        utils.users_table = aws_mock.Table('fleetmarshal-users-test')
        utils.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        remediation.dynamodb = aws_mock.meta.client

        # Re-bind the connections table for remediation module
        import boto3
        remediation.dynamodb = boto3.resource('dynamodb', region_name='us-east-1')

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-pro', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-pro', name='Pro Org', tier='pro')
        seed_connection(aws_mock, conn_id='conn-1', tenant_id='t-pro')

        event = make_api_event(
            body={'connectionId': 'conn-1', 'settingId': 'storage-1'},
            email='admin@test.com'
        )

        result = remediation.remediate(event, None)
        # Should NOT be the tier-gate 403
        body = json.loads(result['body'])
        assert body.get('upgradeRequired') is not True


class TestRevertTierGating:
    """POST /revert should return 403 when tenant is on free_trial tier."""

    @mock_aws
    def test_free_trial_blocked(self, aws_mock):
        """Free-trial tenant Admin gets 403 with upgradeRequired on revert."""
        import revert
        import common.utils as utils

        utils.users_table = aws_mock.Table('fleetmarshal-users-test')
        utils.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-trial', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-trial', name='Trial Org', tier='free_trial')
        seed_connection(aws_mock, conn_id='conn-1', tenant_id='t-trial')

        event = make_api_event(
            body={'connectionId': 'conn-1', 'settingId': 'storage-1'},
            email='admin@test.com'
        )

        result = revert.revert_handler(event, None)
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert body.get('upgradeRequired') is True

    @mock_aws
    def test_revert_all_free_trial_blocked(self, aws_mock):
        """Free-trial tenant Admin gets 403 on revert-all."""
        import revert
        import common.utils as utils

        utils.users_table = aws_mock.Table('fleetmarshal-users-test')
        utils.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-trial', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-trial', name='Trial Org', tier='free_trial')

        event = make_api_event(
            body={'connectionId': 'conn-1'},
            email='admin@test.com'
        )

        result = revert.revert_all_handler(event, None)
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert body.get('upgradeRequired') is True
