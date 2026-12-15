"""Tests for saml.py — SAML IdP management endpoints and SAML JIT provisioning."""
import json
import time
import pytest
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_tenant, seed_saml_config


class TestResolveIdp:
    """Tests for the public resolve-idp endpoint."""

    @mock_aws
    def test_resolve_known_domain(self, aws_mock):
        """Should return ssoEnabled=True for a configured domain."""
        import saml

        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-123',
                         idp_name='SAML-acme-com', display_name='Acme SSO')

        event = {
            'queryStringParameters': {'email': 'user@acme.com'}
        }

        result = saml.resolve_idp(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['ssoEnabled'] is True
        assert body['idpName'] == 'SAML-acme-com'
        assert body['displayName'] == 'Acme SSO'

    @mock_aws
    def test_resolve_unknown_domain(self, aws_mock):
        """Should return ssoEnabled=False for an unconfigured domain."""
        import saml

        event = {
            'queryStringParameters': {'email': 'user@unknown.com'}
        }

        result = saml.resolve_idp(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['ssoEnabled'] is False

    @mock_aws
    def test_resolve_invalid_email(self, aws_mock):
        """Should return 400 for invalid email."""
        import saml

        event = {
            'queryStringParameters': {'email': 'not-an-email'}
        }

        result = saml.resolve_idp(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_resolve_no_email(self, aws_mock):
        """Should return 400 when no email provided."""
        import saml

        event = {'queryStringParameters': {}}
        result = saml.resolve_idp(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_resolve_null_params(self, aws_mock):
        """Should handle null queryStringParameters gracefully."""
        import saml

        event = {'queryStringParameters': None}
        result = saml.resolve_idp(event, None)
        assert result['statusCode'] == 400


class TestListIdps:
    """Tests for the admin list-idps endpoint."""

    @mock_aws
    def test_list_returns_tenant_idps(self, aws_mock):
        """Should return only IdPs belonging to the requesting tenant."""
        import saml

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-123')
        seed_saml_config(aws_mock, email_domain='other.com', tenant_id='t-other',
                         idp_name='SAML-other-com', display_name='Other SSO')

        event = make_api_event(email='admin@test.com')
        result = saml.list_idps(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body['idps']) == 1
        assert body['idps'][0]['emailDomain'] == 'acme.com'
        assert 'acsUrl' in body
        assert 'entityId' in body

    @mock_aws
    def test_list_non_admin_rejected(self, aws_mock):
        """Non-admin users should be rejected."""
        import saml

        seed_user(aws_mock, email='viewer@test.com', tenant_id='t-123', role='Viewer')

        event = make_api_event(email='viewer@test.com')
        result = saml.list_idps(event, None)
        assert result['statusCode'] == 403


class TestSamlJitProvisioning:
    """Tests for SAML JIT user provisioning in the PostConfirmation trigger."""

    @mock_aws
    def test_saml_user_auto_joins_tenant(self, aws_mock):
        """SAML user with matching domain config should auto-join the tenant."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        seed_tenant(aws_mock, tenant_id='t-acme', name='Acme Corp')
        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-acme')

        event = {
            'userName': 'saml_SAML-acme-com_abc123',
            'request': {
                'userAttributes': {'email': 'alice@acme.com'}
            }
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        # User should exist in the Acme tenant
        user = users.users_table.get_item(Key={'email': 'alice@acme.com'}).get('Item')
        assert user is not None
        assert user['tenantId'] == 't-acme'
        assert user['role'] == 'Viewer'
        assert user['authProvider'] == 'saml'

    @mock_aws
    def test_saml_user_no_config_skips(self, aws_mock):
        """SAML user with no matching domain config should be skipped."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        event = {
            'userName': 'saml_SomeIdp_xyz789',
            'request': {
                'userAttributes': {'email': 'bob@noconfigdomain.com'}
            }
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        # No user should be created
        user = users.users_table.get_item(Key={'email': 'bob@noconfigdomain.com'}).get('Item')
        assert user is None

    @mock_aws
    def test_saml_user_with_invitation_joins_invited_tenant(self, aws_mock):
        """SAML user with a pending invitation should join via invitation, not domain mapping."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        seed_tenant(aws_mock, tenant_id='t-invited', name='Invited Org')
        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-acme')

        from tests.conftest import seed_invitation
        seed_invitation(aws_mock, token='inv-saml-1', email='charlie@acme.com',
                        tenant_id='t-invited', role='Admin',
                        expires_at=int(time.time()) + 86400)

        event = {
            'userName': 'saml_SAML-acme-com_def456',
            'request': {
                'userAttributes': {'email': 'charlie@acme.com'}
            }
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        # Should be in the invited tenant, NOT the SAML-mapped one
        user = users.users_table.get_item(Key={'email': 'charlie@acme.com'}).get('Item')
        assert user is not None
        assert user['tenantId'] == 't-invited'
        assert user['role'] == 'Admin'
