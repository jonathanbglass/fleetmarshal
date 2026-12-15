"""Tests for cost_tracker module."""
import json
import pytest
from decimal import Decimal
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_tenant, seed_connection


class TestCostSnapshot:
    """Test nightly cost snapshot handler."""

    @mock_aws
    def test_saves_daily_cost_snapshot(self, aws_mock):
        """Handler should query Cost Explorer and save a snapshot."""
        ddb = aws_mock

        mock_ce = MagicMock()
        mock_ce.get_cost_and_usage.return_value = {
            'ResultsByTime': [{
                'TimePeriod': {'Start': '2026-03-09', 'End': '2026-03-10'},
                'Groups': [
                    {
                        'Keys': ['AWS Lambda'],
                        'Metrics': {'UnblendedCost': {'Amount': '0.82', 'Unit': 'USD'}}
                    },
                    {
                        'Keys': ['Amazon DynamoDB'],
                        'Metrics': {'UnblendedCost': {'Amount': '1.15', 'Unit': 'USD'}}
                    },
                    {
                        'Keys': ['Amazon API Gateway'],
                        'Metrics': {'UnblendedCost': {'Amount': '0.0003', 'Unit': 'USD'}}
                    },
                ]
            }]
        }

        with patch('cost_tracker.ce_client', mock_ce):
            from cost_tracker import handler
            result = handler({}, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['services'] == 2  # API Gateway is sub-penny, filtered out

        # Verify snapshot saved in DynamoDB
        items = ddb.Table('fleetmarshal-cost-snapshots-test').scan().get('Items', [])
        assert len(items) == 1
        snapshot = items[0]
        assert float(snapshot['totalCost']) == pytest.approx(1.97, abs=0.01)
        assert 'AWS Lambda' in snapshot['byService']


class TestGetCostSummary:
    """Test admin cost summary API."""

    @mock_aws
    def test_returns_cost_summary(self, aws_mock):
        """Platform admin should get cost summary with tenant metrics and unit economics."""
        ddb = aws_mock
        seed_tenant(ddb, tier='pro')
        seed_tenant(ddb, tenant_id='t-456', name='Trial Org', tier='free_trial')
        seed_user(ddb, email='platform-admin@example.com')
        seed_connection(ddb, conn_id='conn-1', tenant_id='t-123', totalAccounts=4, lastScanDuration='12.5')
        seed_connection(ddb, conn_id='conn-2', tenant_id='t-456', totalAccounts=2, lastScanDuration='8.3')

        # Seed cost data
        from datetime import datetime, timezone
        today_str = str(datetime.now(timezone.utc).date())
        cost_table = ddb.Table('fleetmarshal-cost-snapshots-test')
        cost_table.put_item(Item={
            'date': today_str,
            'totalCost': Decimal('2.50'),
            'byService': {'AWS Lambda': Decimal('1.00'), 'Amazon DynamoDB': Decimal('1.50')},
        })

        event = make_api_event(email='platform-admin@example.com')

        from cost_tracker import get_cost_summary
        result = get_cost_summary(event, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])

        assert body['costs']['monthlyTotal'] == 2.5
        assert body['tenants']['total'] == 2
        assert body['tenants']['pro'] == 1
        assert body['tenants']['trial'] == 1
        assert body['usage']['totalAccounts'] == 6
        assert body['usage']['avgScanDurationSeconds'] == pytest.approx(10.4, abs=0.1)
        assert 'revenuePerAccount' not in body['unitEconomics']
        assert 'marginPerAccount' not in body['unitEconomics']
        assert body['unitEconomics']['costPerAccount'] == pytest.approx(0.42, abs=0.1)

    @mock_aws
    def test_non_platform_admin_rejected(self, aws_mock):
        """Non-platform-admin users cannot access cost summary."""
        ddb = aws_mock
        seed_tenant(ddb)
        # admin@test.com is not in PLATFORM_ADMIN_EMAILS
        seed_user(ddb, email='admin@test.com')

        event = make_api_event(email='admin@test.com')

        from cost_tracker import get_cost_summary
        result = get_cost_summary(event, {})

        assert result['statusCode'] == 403
