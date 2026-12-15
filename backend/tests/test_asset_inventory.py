"""Tests for asset_inventory.py — CloudAuditor proxy Lambda."""
import json
import pytest
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection, inline_async, queued_job


# ── Summary Endpoint ────────────────────────────────────────

class TestGetSummary:
    @mock_aws
    @patch('asset_inventory.lambda_client')
    def test_returns_asset_summary(self, mock_lambda, aws_mock):
        """get_summary should return parsed CloudAuditor summary data."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        seed_user(aws_mock)

        # Mock CloudAuditor response
        mock_payload = MagicMock()
        mock_payload.read.return_value = json.dumps({
            'success': True,
            'report_type': 'summary',
            'results': {
                'total_resources': 549,
                'unique_resource_types': 39,
                'accounts_with_resources': 4,
                'monitored_accounts': 4,
                'latest_scan': '2026-02-02 16:57:13.000000+00:00',
            }
        }).encode()
        mock_lambda.invoke.return_value = {'Payload': mock_payload}

        event = make_api_event()
        result = asset_inventory.get_summary(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['available'] is True
        assert body['totalResources'] == 549
        assert body['uniqueTypes'] == 39
        assert body['accountsWithResources'] == 4
        assert result['headers']['ETag']

    @mock_aws
    @patch('asset_inventory.lambda_client')
    def test_connection_summary_uses_ddb_read_through(self, mock_lambda, aws_mock):
        """Second GET for the same connection should not invoke CloudAuditor."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        asset_inventory.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock, lastScan=50)

        mock_payload = MagicMock()
        mock_payload.read.return_value = json.dumps({
            'success': True,
            'results': {
                'total_resources': 10,
                'unique_resource_types': 2,
                'accounts_with_resources': 1,
                'monitored_accounts': 1,
                'latest_scan': None,
            },
        }).encode()
        mock_lambda.invoke.return_value = {'Payload': mock_payload}

        event = make_api_event(query_params={'connectionId': 'conn-1'})
        first = asset_inventory.get_summary(event, None)
        assert first['statusCode'] == 200
        assert json.loads(first['body'])['totalResources'] == 10
        assert mock_lambda.invoke.call_count == 1

        second = asset_inventory.get_summary(event, None)
        assert second['statusCode'] == 200
        assert mock_lambda.invoke.call_count == 1

        event['headers'] = {'If-None-Match': first['headers']['ETag']}
        third = asset_inventory.get_summary(event, None)
        assert third['statusCode'] == 304
        assert mock_lambda.invoke.call_count == 1

    @mock_aws
    @patch('asset_inventory.lambda_client')
    def test_handles_cloudauditor_unavailable(self, mock_lambda, aws_mock):
        """get_summary should return graceful empty response when CloudAuditor is down."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        seed_user(aws_mock)

        mock_lambda.invoke.side_effect = Exception("Function not found")

        event = make_api_event()
        result = asset_inventory.get_summary(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['available'] is False
        assert body['totalResources'] == 0

    @mock_aws
    def test_rejects_unauthenticated(self, aws_mock):
        """get_summary should return 401 for unauthenticated users."""
        import asset_inventory

        event = make_api_event(email='nobody@test.com')
        result = asset_inventory.get_summary(event, None)
        assert result['statusCode'] == 401


# ── By-Type Endpoint ────────────────────────────────────────

class TestGetByType:
    @mock_aws
    @patch('asset_inventory.lambda_client')
    def test_returns_type_breakdown(self, mock_lambda, aws_mock):
        """get_by_type should return resources grouped by type, sorted by count desc."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        seed_user(aws_mock)

        mock_payload = MagicMock()
        mock_payload.read.return_value = json.dumps({
            'success': True,
            'results': {
                'types': [
                    {'resource_type': 'AWS::IAM::Role', 'count': 42},
                    {'resource_type': 'AWS::S3::Bucket', 'count': 15},
                    {'resource_type': 'AWS::EC2::Instance', 'count': 100},
                ]
            }
        }).encode()
        mock_lambda.invoke.return_value = {'Payload': mock_payload}

        event = make_api_event()
        result = asset_inventory.get_by_type(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['available'] is True
        assert body['totalTypes'] == 3
        # Should be sorted by count descending
        assert body['types'][0]['type'] == 'AWS::EC2::Instance'
        assert body['types'][0]['count'] == 100

    @mock_aws
    @patch('asset_inventory.lambda_client')
    def test_handles_empty_response(self, mock_lambda, aws_mock):
        """get_by_type should return empty list when CloudAuditor returns no data."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        seed_user(aws_mock)

        mock_lambda.invoke.side_effect = Exception("Timeout")

        event = make_api_event()
        result = asset_inventory.get_by_type(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['available'] is False
        assert body['types'] == []


# ── Report Generation Endpoint ──────────────────────────────

class TestGenerateReport:
    @mock_aws
    @patch('jobs.launch_async')
    @patch('asset_inventory.lambda_client')
    def test_returns_download_url(self, mock_lambda, mock_launch, aws_mock):
        """generate_report should return a presigned URL for the Excel report."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        mock_launch.side_effect = inline_async(asset_inventory.generate_report_worker)
        seed_user(aws_mock)

        mock_payload = MagicMock()
        mock_payload.read.return_value = json.dumps({
            'success': True,
            'download_url': 'https://s3.amazonaws.com/cloudauditor-reports/report.xlsx?...',
            'resource_count': 549,
            'expires_in_seconds': 900,
        }).encode()
        mock_lambda.invoke.return_value = {'Payload': mock_payload}

        event = make_api_event()
        result = asset_inventory.generate_report(event, None)
        job = queued_job(aws_mock, result)
        assert job['status'] == 'complete'

        body = job['result']
        assert 'downloadUrl' in body
        assert body['resourceCount'] == 549

    @mock_aws
    @patch('asset_inventory.lambda_client')
    def test_rejects_readonly_user(self, mock_lambda, aws_mock):
        """generate_report should return 403 for ReadOnly users."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        seed_user(aws_mock, role='ReadOnly')

        event = make_api_event()
        result = asset_inventory.generate_report(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    @patch('jobs.launch_async')
    @patch('asset_inventory.lambda_client')
    def test_handles_generator_unavailable(self, mock_lambda, mock_launch, aws_mock):
        """generate_report should mark the job failed when report generator is down."""
        import asset_inventory
        asset_inventory.lambda_client = mock_lambda
        mock_launch.side_effect = inline_async(asset_inventory.generate_report_worker)
        seed_user(aws_mock)

        mock_lambda.invoke.side_effect = Exception("Service unavailable")

        event = make_api_event()
        result = asset_inventory.generate_report(event, None)
        job = queued_job(aws_mock, result)
        assert job['status'] == 'error'
