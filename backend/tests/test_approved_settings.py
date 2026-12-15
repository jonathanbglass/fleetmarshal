"""Tests for approved_settings.py — DynamoDB scan and batch_writer."""
import json
import pytest
from moto import mock_aws

from tests.conftest import make_api_event, seed_user


class TestGetAll:
    @mock_aws
    def test_returns_settings_from_dynamodb(self, aws_mock):
        """get_all should scan the ApprovedSettingsTable and return items."""
        import approved_settings

        approved_settings.dynamodb = aws_mock
        approved_settings.IS_OFFLINE = None

        # Seed settings
        table = aws_mock.Table('fleetmarshal-approved-settings-test')
        table.put_item(Item={'id': 'storage-1', 'name': 'S3 BPA', 'category': 'Storage', 'severity': 'Critical'})
        table.put_item(Item={'id': 'iam-1', 'name': 'Root MFA', 'category': 'IAM', 'severity': 'High'})

        result = approved_settings.get_all({}, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body) == 2

    @mock_aws
    def test_returns_empty_when_no_settings(self, aws_mock):
        """get_all should return empty list when table is empty."""
        import approved_settings

        approved_settings.dynamodb = aws_mock
        approved_settings.IS_OFFLINE = None

        result = approved_settings.get_all({}, None)
        body = json.loads(result['body'])
        assert body == []


class TestSeedSettings:
    @mock_aws
    def test_seeds_settings_from_json(self, aws_mock):
        """seed_settings should batch-write settings from the JSON file."""
        import approved_settings

        approved_settings.dynamodb = aws_mock
        seed_user(aws_mock)

        event = make_api_event()
        result = approved_settings.seed_settings(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert 'Successfully seeded' in body['message']

        # Verify items in table
        table = aws_mock.Table('fleetmarshal-approved-settings-test')
        response = table.scan()
        assert len(response['Items']) > 0

    @mock_aws
    def test_seed_rejects_non_admin(self, aws_mock):
        """seed_settings should return 403 for non-Admin users."""
        import approved_settings

        approved_settings.dynamodb = aws_mock
        seed_user(aws_mock, role='Member')

        event = make_api_event()
        result = approved_settings.seed_settings(event, None)
        assert result['statusCode'] == 403

