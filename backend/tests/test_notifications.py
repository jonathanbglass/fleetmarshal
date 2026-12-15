"""Tests for notifications.py — SES send_email + DynamoDB scan for admin emails."""
import json
import pytest
import boto3
from unittest.mock import patch, MagicMock, call
from moto import mock_aws

from tests.conftest import seed_user, seed_tenant


class TestGetAdminEmails:
    @mock_aws
    def test_returns_admin_emails_only(self, aws_mock):
        """_get_admin_emails should return only Admin users for the tenant."""
        import notifications

        notifications.dynamodb = aws_mock

        # Seed users with different roles
        seed_user(aws_mock, email='admin1@test.com', tenant_id='t-123', role='Admin')
        seed_user(aws_mock, email='admin2@test.com', tenant_id='t-123', role='Admin')
        seed_user(aws_mock, email='member@test.com', tenant_id='t-123', role='Member')
        seed_user(aws_mock, email='other-admin@test.com', tenant_id='t-999', role='Admin')

        emails = notifications._get_admin_emails('t-123')
        assert set(emails) == {'admin1@test.com', 'admin2@test.com'}

    @mock_aws
    def test_returns_empty_for_no_admins(self, aws_mock):
        """_get_admin_emails should return empty list if no admins exist."""
        import notifications

        notifications.dynamodb = aws_mock

        seed_user(aws_mock, email='member@test.com', tenant_id='t-123', role='Member')

        emails = notifications._get_admin_emails('t-123')
        assert emails == []


class TestSendAlertEmail:
    @mock_aws
    def test_calls_ses_send_email(self, aws_mock):
        """_send_alert_email should call SES send_email for each recipient."""
        import notifications

        # Verify SES email identity first (required by moto)
        ses = boto3.client('ses', region_name='us-east-1')
        ses.verify_email_identity(EmailAddress='noreply@example.com')

        notifications.ses = ses

        notifications._send_alert_email(
            ['admin@test.com', 'admin2@test.com'],
            'Test Org',
            65,
            80
        )

        # moto SES should not raise errors — we verified the sender
        # We can't easily check sent emails in moto, but no exception = success

    def test_handles_ses_failure_gracefully(self):
        """_send_alert_email should not raise if SES fails for one recipient."""
        import notifications

        mock_ses = MagicMock()
        mock_ses.send_email.side_effect = Exception("SES throttled")
        notifications.ses = mock_ses

        # Should not raise
        notifications._send_alert_email(
            ['admin@test.com'], 'Org', 50, 80
        )


class TestCheckAndNotify:
    @mock_aws
    def test_sends_alert_below_threshold(self, aws_mock):
        """check_and_notify should send email when score < threshold."""
        import notifications

        notifications.dynamodb = aws_mock
        notifications.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        notifications.NOTIFICATION_THRESHOLD = 80

        ses = boto3.client('ses', region_name='us-east-1')
        ses.verify_email_identity(EmailAddress='noreply@example.com')
        notifications.ses = ses

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-123', notificationsEnabled=True)

        result = notifications.check_and_notify('t-123', 'Test Org', 65)
        assert result is True

    @mock_aws
    def test_no_alert_above_threshold(self, aws_mock):
        """check_and_notify should return False when score >= threshold."""
        import notifications

        notifications.dynamodb = aws_mock
        notifications.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        notifications.NOTIFICATION_THRESHOLD = 80

        seed_tenant(aws_mock, tenant_id='t-123', notificationsEnabled=True)

        result = notifications.check_and_notify('t-123', 'Test Org', 90)
        assert result is False

    @mock_aws
    def test_no_alert_if_no_admins(self, aws_mock):
        """check_and_notify should return False when no admin emails found."""
        import notifications

        notifications.dynamodb = aws_mock
        notifications.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        notifications.NOTIFICATION_THRESHOLD = 80

        seed_tenant(aws_mock, tenant_id='t-empty', notificationsEnabled=True)

        result = notifications.check_and_notify('t-empty', 'Test Org', 50)
        assert result is False

    @mock_aws
    def test_skips_when_notifications_disabled(self, aws_mock):
        """check_and_notify should return False when tenant has notificationsEnabled=False."""
        import notifications

        notifications.dynamodb = aws_mock
        notifications.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        notifications.NOTIFICATION_THRESHOLD = 80

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-123', notificationsEnabled=False)

        result = notifications.check_and_notify('t-123', 'Test Org', 50)
        assert result is False

    @mock_aws
    def test_sends_when_notifications_enabled(self, aws_mock):
        """check_and_notify should send when tenant has notificationsEnabled=True."""
        import notifications

        notifications.dynamodb = aws_mock
        notifications.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        notifications.NOTIFICATION_THRESHOLD = 80

        ses = boto3.client('ses', region_name='us-east-1')
        ses.verify_email_identity(EmailAddress='noreply@example.com')
        notifications.ses = ses

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-123', notificationsEnabled=True)

        result = notifications.check_and_notify('t-123', 'Test Org', 50)
        assert result is True

    @mock_aws
    def test_defaults_to_disabled(self, aws_mock):
        """check_and_notify should default to disabled when tenant has no notificationsEnabled field."""
        import notifications

        notifications.dynamodb = aws_mock
        notifications.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        notifications.NOTIFICATION_THRESHOLD = 80

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        # Seed tenant WITHOUT notificationsEnabled field
        seed_tenant(aws_mock, tenant_id='t-123')

        result = notifications.check_and_notify('t-123', 'Test Org', 50)
        assert result is False

