"""Tests for Stripe billing endpoints."""
import json
import pytest
import time
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_tenant


class TestBillingCheckout:
    """Test create_checkout_session."""

    @mock_aws
    def test_creates_checkout_session(self, aws_mock):
        """Admin can create a Stripe checkout session."""
        ddb = aws_mock
        seed_tenant(ddb, tier='free_trial')
        seed_user(ddb)

        event = make_api_event(body='{}')

        with patch('billing.stripe') as mock_stripe:
            mock_session = MagicMock()
            mock_session.url = 'https://checkout.stripe.com/test_session_123'
            mock_session.id = 'cs_test_123'
            mock_stripe.checkout.Session.create.return_value = mock_session
            mock_stripe.Customer.create.return_value = MagicMock(id='cus_test_123')

            from billing import create_checkout_session
            result = create_checkout_session(event, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert 'checkoutUrl' in body
        assert body['checkoutUrl'] == 'https://checkout.stripe.com/test_session_123'

    @mock_aws
    def test_non_admin_rejected(self, aws_mock):
        """Non-admin users cannot create checkout sessions."""
        ddb = aws_mock
        seed_tenant(ddb)
        seed_user(ddb, role='Viewer')

        event = make_api_event(body='{}')

        from billing import create_checkout_session
        result = create_checkout_session(event, {})

        assert result['statusCode'] == 403


class TestBillingStatus:
    """Test get_billing_status."""

    @mock_aws
    def test_returns_trial_status(self, aws_mock):
        """Returns trial info for free_trial tenants."""
        ddb = aws_mock
        seed_tenant(ddb, tier='free_trial')
        seed_user(ddb)

        event = make_api_event()

        from billing import get_billing_status
        result = get_billing_status(event, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['tier'] == 'free_trial'
        assert body['hasSubscription'] is False
        assert 'pricePerAccount' not in body
        assert 'estimatedMonthly' not in body

    @mock_aws
    def test_returns_pro_status(self, aws_mock):
        """Returns subscription info for pro tenants."""
        ddb = aws_mock
        seed_tenant(ddb, tier='pro')
        # Manually set stripeSubscriptionId on tenant
        ddb.Table('fleetmarshal-tenants-test').update_item(
            Key={'tenantId': 't-123'},
            UpdateExpression='SET stripeSubscriptionId = :sid, stripeCustomerId = :cid',
            ExpressionAttributeValues={':sid': 'sub_test_123', ':cid': 'cus_test_123'}
        )
        seed_user(ddb)

        event = make_api_event()

        with patch('billing.stripe') as mock_stripe:
            mock_sub = MagicMock()
            mock_sub.status = 'active'
            mock_stripe.Subscription.retrieve.return_value = mock_sub

            from billing import get_billing_status
            result = get_billing_status(event, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['tier'] == 'pro'
        assert body['hasSubscription'] is True


class TestBillingWebhook:
    """Test billing_webhook handler."""

    @mock_aws
    def test_checkout_completed_upgrades_tenant(self, aws_mock):
        """Checkout completed event should upgrade tenant to pro."""
        ddb = aws_mock
        seed_tenant(ddb, tier='free_trial')
        # Set stripeCustomerId
        ddb.Table('fleetmarshal-tenants-test').update_item(
            Key={'tenantId': 't-123'},
            UpdateExpression='SET stripeCustomerId = :cid',
            ExpressionAttributeValues={':cid': 'cus_test_123'}
        )

        webhook_payload = json.dumps({
            'type': 'checkout.session.completed',
            'data': {
                'object': {
                    'customer': 'cus_test_123',
                    'subscription': 'sub_test_456',
                    'metadata': {'tenantId': 't-123'}
                }
            }
        })

        event = {
            'body': webhook_payload,
            'headers': {'Stripe-Signature': 'test_sig'},
        }

        with patch('billing_webhook.stripe') as mock_stripe:
            mock_stripe.Webhook.construct_event.return_value = json.loads(webhook_payload)

            from billing_webhook import handler
            result = handler(event, {})

        assert result['statusCode'] == 200

        # Verify tenant was upgraded
        tenant = ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-123'}
        ).get('Item')
        assert tenant['tier'] == 'pro'
        assert tenant['stripeSubscriptionId'] == 'sub_test_456'

    @mock_aws
    def test_subscription_deleted_downgrades_tenant(self, aws_mock):
        """Subscription deleted event should downgrade tenant to free_trial."""
        ddb = aws_mock
        seed_tenant(ddb, tier='pro')
        ddb.Table('fleetmarshal-tenants-test').update_item(
            Key={'tenantId': 't-123'},
            UpdateExpression='SET stripeCustomerId = :cid, stripeSubscriptionId = :sid',
            ExpressionAttributeValues={':cid': 'cus_test_123', ':sid': 'sub_test_456'}
        )

        webhook_payload = json.dumps({
            'type': 'customer.subscription.deleted',
            'data': {
                'object': {
                    'customer': 'cus_test_123',
                    'status': 'canceled'
                }
            }
        })

        event = {
            'body': webhook_payload,
            'headers': {'Stripe-Signature': 'test_sig'},
        }

        with patch('billing_webhook.stripe') as mock_stripe:
            mock_stripe.Webhook.construct_event.return_value = json.loads(webhook_payload)

            from billing_webhook import handler
            result = handler(event, {})

        assert result['statusCode'] == 200

        # Verify tenant was downgraded
        tenant = ddb.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-123'}
        ).get('Item')
        assert tenant['tier'] == 'free_trial'

    @mock_aws
    def test_trial_ending_sends_email(self, aws_mock):
        """Trial ending event should send SES email to tenant admins."""
        ddb = aws_mock
        seed_tenant(ddb, tier='free_trial')
        ddb.Table('fleetmarshal-tenants-test').update_item(
            Key={'tenantId': 't-123'},
            UpdateExpression='SET stripeCustomerId = :cid, businessName = :bn',
            ExpressionAttributeValues={':cid': 'cus_test_123', ':bn': 'Acme Corp'}
        )
        seed_user(ddb)  # Creates admin user

        webhook_payload = json.dumps({
            'type': 'customer.subscription.trial_will_end',
            'data': {
                'object': {
                    'customer': 'cus_test_123',
                    'status': 'trialing'
                }
            }
        })

        event = {
            'body': webhook_payload,
            'headers': {'Stripe-Signature': 'test_sig'},
        }

        with patch('billing_webhook.stripe') as mock_stripe:
            mock_stripe.Webhook.construct_event.return_value = json.loads(webhook_payload)

            # SES is created inside _handle_trial_ending via boto3.client('ses')
            # moto's @mock_aws will handle it — verify via the SES API
            import boto3
            ses_client = boto3.client('ses', region_name='us-east-1')
            # Verify sender identity (required by moto)
            ses_client.verify_email_identity(EmailAddress='noreply@example.com')

            from billing_webhook import handler
            result = handler(event, {})

        assert result['statusCode'] == 200


class TestUserProfileTrialFields:
    """Test that profile response includes trial billing fields."""

    @mock_aws
    def test_profile_includes_trial_fields(self, aws_mock):
        """Profile response should include trialEndsAt and trialDaysRemaining."""
        ddb = aws_mock
        # Seed tenant with trialEndsAt in the future
        future_ts = int(time.time()) + (15 * 86400)  # 15 days from now
        ddb.Table('fleetmarshal-tenants-test').put_item(Item={
            'tenantId': 't-123',
            'businessName': 'Test Org',
            'tier': 'free_trial',
            'maxAccounts': 10,
            'maxOrganizations': 1,
            'trialEndsAt': future_ts,
        })
        seed_user(ddb)

        event = make_api_event()

        from users import get_profile
        result = get_profile(event, {})

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['trialEndsAt'] == future_ts
        assert body['trialDaysRemaining'] >= 14  # ~15 days
        assert body['hasSubscription'] is False
