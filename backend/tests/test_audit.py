"""Tests for common/audit.py (log_action) and audit_handler.py (get_audit_trail)."""
import json
import pytest
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection


class TestLogAction:
    @mock_aws
    def test_writes_audit_entry(self, aws_mock):
        """log_action should put an item into the AuditTrailTable."""
        import common.audit as audit_mod

        audit_mod.dynamodb = aws_mock

        item = audit_mod.log_action(
            tenant_id='t-123',
            connection_id='conn-1',
            action='remediate_s3_bpa',
            details={'settingId': 'storage-1', 'accounts': 3},
            user_email='admin@test.com',
            result='success'
        )

        assert item['tenantId'] == 't-123'
        assert item['connectionId'] == 'conn-1'
        assert item['action'] == 'remediate_s3_bpa'
        assert item['result'] == 'success'
        assert 'timestamp' in item
        assert 'category' not in item

        # Verify it's in DynamoDB
        table = aws_mock.Table('fleetmarshal-audit-trail-test')
        resp = table.get_item(Key={
            'tenantId': item['tenantId'],
            'timestamp': item['timestamp']
        })
        assert 'Item' in resp

    @mock_aws
    def test_stores_category(self, aws_mock):
        """log_action should persist category when provided."""
        import common.audit as audit_mod

        audit_mod.dynamodb = aws_mock

        item = audit_mod.log_action(
            tenant_id='t-123',
            connection_id='conn-1',
            action='scan_completed',
            details={'scanType': 'manual', 'score': 80},
            user_email='admin@test.com',
            result='success',
            category='scan',
        )

        assert item['category'] == 'scan'
        table = aws_mock.Table('fleetmarshal-audit-trail-test')
        resp = table.get_item(Key={
            'tenantId': item['tenantId'],
            'timestamp': item['timestamp']
        })
        assert resp['Item']['category'] == 'scan'


class TestGetAuditTrail:
    @mock_aws
    def test_returns_audit_entries_for_tenant(self, aws_mock):
        """get_audit_trail should query by tenantId."""
        import audit_handler
        import common.audit as audit_mod

        audit_handler.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock
        seed_user(aws_mock)

        # Insert audit entries
        audit_mod.log_action('t-123', 'conn-1', 'action1', {}, 'admin@test.com', 'success')
        audit_mod.log_action('t-123', 'conn-1', 'action2', {}, 'admin@test.com', 'dry_run')
        audit_mod.log_action('t-other', 'conn-2', 'action3', {}, 'other@test.com', 'failure')

        event = make_api_event()
        result = audit_handler.get_audit_trail(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body) == 2  # Only t-123 entries

    @mock_aws
    def test_filters_by_connection_id(self, aws_mock):
        """get_audit_trail with connectionId filter should use GSI."""
        import audit_handler
        import common.audit as audit_mod

        audit_handler.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1', tenant_id='t-123')
        seed_connection(aws_mock, conn_id='conn-2', tenant_id='t-123')

        audit_mod.log_action('t-123', 'conn-1', 'fix1', {}, 'admin@test.com', 'success')
        audit_mod.log_action('t-123', 'conn-2', 'fix2', {}, 'admin@test.com', 'success')

        event = make_api_event(query_params={'connectionId': 'conn-1'})
        result = audit_handler.get_audit_trail(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body) == 1
        assert body[0]['connectionId'] == 'conn-1'

    @mock_aws
    def test_cross_tenant_connection_filter_returns_empty(self, aws_mock):
        """get_audit_trail should return empty list when connectionId belongs to another tenant."""
        import audit_handler
        import common.audit as audit_mod

        audit_handler.dynamodb = aws_mock
        audit_mod.dynamodb = aws_mock
        seed_user(aws_mock, tenant_id='t-attacker')
        seed_connection(aws_mock, conn_id='conn-victim', tenant_id='t-victim')

        audit_mod.log_action('t-victim', 'conn-victim', 'action1', {}, 'victim@test.com', 'success')

        event = make_api_event(query_params={'connectionId': 'conn-victim'})
        result = audit_handler.get_audit_trail(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body == []

