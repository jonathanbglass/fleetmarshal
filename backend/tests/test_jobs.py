"""Tests for the async job store used by API Gateway 202 launchers."""
import json
from unittest.mock import patch

from moto import mock_aws

from tests.conftest import make_api_event, seed_user, queued_job


class TestJobs:
    @mock_aws
    def test_get_job_returns_own_tenant_job(self, aws_mock):
        import jobs

        seed_user(aws_mock)
        created = jobs.create_job('t-123', 'remediate', connection_id='conn-1')
        jobs.complete_job(created['jobId'], {'ok': True, 'executionLog': [{'message': 'done'}]})

        event = make_api_event(path_params={'jobId': created['jobId']})
        result = jobs.get_job_handler(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['status'] == 'complete'
        assert body['result']['ok'] is True
        assert 'ttl' not in body
        assert result['headers']['Cache-Control'] == 'no-store'
        assert 'ETag' not in result['headers']

    @mock_aws
    def test_get_job_hides_other_tenant(self, aws_mock):
        import jobs

        seed_user(aws_mock, tenant_id='t-attacker')
        created = jobs.create_job('t-victim', 'remediate')

        event = make_api_event(path_params={'jobId': created['jobId']})
        result = jobs.get_job_handler(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    def test_get_job_missing(self, aws_mock):
        import jobs

        seed_user(aws_mock)
        event = make_api_event(path_params={'jobId': 'no-such'})
        result = jobs.get_job_handler(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    @patch('jobs.launch_async')
    def test_maybe_accept_returns_202(self, mock_launch, aws_mock):
        import jobs

        event = make_api_event()
        result = jobs.maybe_accept(
            event,
            job_type='remediate',
            function_name='fn',
            payload={'userEmail': 'admin@test.com'},
            tenant_id='t-123',
            message='started',
        )
        assert result['statusCode'] == 202
        body = json.loads(result['body'])
        assert body['status'] == 'running'
        assert body['jobId']
        mock_launch.assert_called_once()
        queued_job(aws_mock, result)

    @mock_aws
    def test_maybe_accept_inline_when_sync(self, aws_mock):
        import jobs

        result = jobs.maybe_accept(
            {'_sync': True},
            job_type='remediate',
            function_name='fn',
            payload={},
            tenant_id='t-123',
        )
        assert result is None

    @mock_aws
    def test_trim_oversized_file_content(self, aws_mock):
        import jobs

        created = jobs.create_job('t-123', 'asset_report')
        jobs.complete_job(created['jobId'], {
            'downloadUrl': 'https://example.com/r.xlsx',
            'fileContent': 'A' * 400_000,
        })
        item = aws_mock.Table('fleetmarshal-async-jobs-test').get_item(
            Key={'jobId': created['jobId']}
        )['Item']
        assert 'fileContent' not in item['result']
        assert item['result']['downloadUrl'] == 'https://example.com/r.xlsx'
