"""Tests for scan_history.py — DynamoDB query for historical scan data."""
import json
import pytest
from decimal import Decimal
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection


class TestScanHistoryHandler:
    def _seed_scans(self, ddb, conn_id='conn-1', count=5):
        table = ddb.Table('fleetmarshal-scan-results-test')
        for i in range(count):
            table.put_item(Item={
                'connectionId': conn_id,
                'scanId': f'scan-{i:03d}',
                'score': Decimal(str(60 + i * 5)),
                'timestamp': Decimal(str(1700000000 + i * 86400)),
                'scanType': 'manual' if i % 2 == 0 else 'scheduled',
            })

    @mock_aws
    def test_returns_scan_history(self, aws_mock):
        """handler should return historical scans for a connection."""
        import scan_history

        scan_history.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)
        self._seed_scans(aws_mock)

        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            query_params={'limit': '10'}
        )
        result = scan_history.handler(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['connectionId'] == 'conn-1'
        assert body['count'] == 5
        assert len(body['history']) == 5

        # Should include scanType
        types = {h['scanType'] for h in body['history']}
        assert 'manual' in types or 'scheduled' in types

    @mock_aws
    def test_respects_limit(self, aws_mock):
        """handler should cap results at the requested limit."""
        import scan_history

        scan_history.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)
        self._seed_scans(aws_mock, count=10)

        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            query_params={'limit': '3'}
        )
        result = scan_history.handler(event, None)
        body = json.loads(result['body'])
        assert body['count'] == 3

    @mock_aws
    def test_rejects_wrong_tenant(self, aws_mock):
        """handler should return 404 for connections owned by a different tenant."""
        import scan_history

        scan_history.dynamodb = aws_mock
        seed_user(aws_mock, tenant_id='t-attacker')
        seed_connection(aws_mock, tenant_id='t-victim')

        event = make_api_event(
            path_params={'connectionId': 'conn-1'}
        )
        result = scan_history.handler(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    def test_empty_history(self, aws_mock):
        """handler should return empty list when no scans exist."""
        import scan_history

        scan_history.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = scan_history.handler(event, None)
        body = json.loads(result['body'])
        assert body['count'] == 0
        assert body['history'] == []
