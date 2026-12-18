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

    @mock_aws
    def test_unverified_domain_does_not_join(self, aws_mock):
        """A claim that has not passed DNS verification must not provision a user."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-acme', verified=False)

        event = {
            'userName': 'saml_SAML-acme-com_abc123',
            'request': {'userAttributes': {'email': 'alice@acme.com'}},
        }
        users.create_user_trigger(event, None)
        assert users.users_table.get_item(Key={'email': 'alice@acme.com'}).get('Item') is None

    @mock_aws
    def test_legacy_row_without_verification_status_does_not_join(self, aws_mock):
        """Rows from before verification stay inactive until an admin verifies them."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        aws_mock.Table('fleetmarshal-saml-config-test').put_item(Item={
            'emailDomain': 'acme.com',
            'tenantId': 't-acme',
            'idpName': 'SAML-acme-com',
            'displayName': 'Acme SSO',
        })

        event = {
            'userName': 'saml_SAML-acme-com_abc123',
            'request': {'userAttributes': {'email': 'alice@acme.com'}},
        }
        users.create_user_trigger(event, None)
        assert users.users_table.get_item(Key={'email': 'alice@acme.com'}).get('Item') is None

    @mock_aws
    def test_jit_requires_the_idp_on_that_domain(self, aws_mock):
        """A verified domain does not accept a login from a different provider."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-acme')

        event = {
            'userName': 'saml_SAML-other-com_abc123',
            'request': {'userAttributes': {'email': 'alice@acme.com'}},
        }
        users.create_user_trigger(event, None)
        assert users.users_table.get_item(Key={'email': 'alice@acme.com'}).get('Item') is None

    @mock_aws
    def test_jit_does_not_follow_idp_name_onto_another_domain(self, aws_mock):
        """Provider name alone must not attach a user whose email domain differs."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-acme')

        event = {
            'userName': 'saml_SAML-acme-com_abc123',
            'request': {'userAttributes': {'email': 'bob@other.example'}},
        }
        users.create_user_trigger(event, None)
        assert users.users_table.get_item(Key={'email': 'bob@other.example'}).get('Item') is None

    @mock_aws
    def test_cognito_username_form_joins_verified_domain(self, aws_mock):
        """Cognito's ProviderName_subject userName joins when the domain is verified."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        seed_tenant(aws_mock, tenant_id='t-acme', name='Acme Corp')
        seed_saml_config(aws_mock, email_domain='acme.com', tenant_id='t-acme')

        event = {
            'userName': 'SAML-acme-com_subject1',
            'request': {'userAttributes': {'email': 'alice@acme.com'}},
        }
        users.create_user_trigger(event, None)
        user = users.users_table.get_item(Key={'email': 'alice@acme.com'}).get('Item')
        assert user['tenantId'] == 't-acme'
        assert user['role'] == 'Viewer'
        assert user['authProvider'] == 'saml'


class _FakeCognito:
    """In-memory Cognito client for SAML provisioning tests.

    moto's cognitoidp backend imports joserfc, which the CI install of moto
    does not provide. These tests only need to see whether a provider was
    created and whether it was added to the app client.
    """

    def __init__(self):
        self.providers = {}
        self.supported = ['COGNITO']

    def create_identity_provider(self, **kwargs):
        name = kwargs['ProviderName']
        self.providers[name] = kwargs
        return {'IdentityProvider': {'ProviderName': name}}

    def list_identity_providers(self, UserPoolId):
        return {'Providers': [{'ProviderName': name} for name in self.providers]}

    def describe_user_pool_client(self, UserPoolId, ClientId):
        return {'UserPoolClient': {'SupportedIdentityProviders': list(self.supported)}}

    def update_user_pool_client(self, **kwargs):
        self.supported = list(kwargs['SupportedIdentityProviders'])
        return {'UserPoolClient': {'SupportedIdentityProviders': list(self.supported)}}

    def delete_identity_provider(self, **kwargs):
        self.providers.pop(kwargs['ProviderName'], None)


def _bind_pool(saml_module):
    import boto3

    client = _FakeCognito()
    saml_module.USER_POOL_ID = 'us-east-1_testpool'
    saml_module.USER_POOL_CLIENT_ID = 'test-client'
    saml_module.cognito = client
    saml_module.dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
    return client


def _txt_for_stored_token(table, domain):
    def _records(name):
        item = table.get_item(Key={'emailDomain': domain})['Item']
        assert name == f'_fleetmarshal-challenge.{domain}'
        return [f"fleetmarshal-domain-verification={item['verificationToken']}"]
    return _records


class TestDomainVerification:
    """A domain is not routable until the TXT challenge matches."""

    @mock_aws
    def test_claim_stays_pending_until_txt_matches(self, aws_mock, monkeypatch):
        import saml

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        seed_tenant(aws_mock, tenant_id='t-123')
        client = _bind_pool(saml)
        table = aws_mock.Table('fleetmarshal-saml-config-test')

        created = saml.create_idp(make_api_event(body={
            'displayName': 'Example SSO',
            'emailDomain': 'Example.COM',
            'metadataUrl': 'https://idp.example/metadata',
        }), None)
        assert created['statusCode'] == 201
        body = json.loads(created['body'])
        assert body['verificationStatus'] == 'pending'
        assert body['dnsName'] == '_fleetmarshal-challenge.example.com'
        assert body['dnsValue'].startswith('fleetmarshal-domain-verification=')
        assert 'metadataUrl' not in body
        assert 'metadataXml' not in body
        assert client.list_identity_providers(UserPoolId=saml.USER_POOL_ID).get('Providers', []) == []

        listed = json.loads(saml.list_idps(make_api_event(), None)['body'])
        assert listed['idps'][0]['verificationStatus'] == 'pending'
        assert 'metadataXml' not in listed['idps'][0]

        unresolved = json.loads(saml.resolve_idp(
            {'queryStringParameters': {'email': 'person@example.com'}}, None
        )['body'])
        assert unresolved == {'ssoEnabled': False}

        refreshed = saml.create_idp(make_api_event(body={
            'displayName': 'Example SSO',
            'emailDomain': 'example.com',
            'metadataXml': '<EntityDescriptor></EntityDescriptor>',
        }), None)
        assert refreshed['statusCode'] == 200
        refreshed_body = json.loads(refreshed['body'])
        assert refreshed_body['dnsValue'] == body['dnsValue']
        stored = table.get_item(Key={'emailDomain': 'example.com'})['Item']
        assert 'metadataUrl' not in stored
        assert stored['metadataXml'] == '<EntityDescriptor></EntityDescriptor>'

        monkeypatch.setattr(saml, 'lookup_txt_records', lambda _name: ['not-the-token'])
        rejected = saml.verify_domain(make_api_event(path_params={'name': body['idpName']}), None)
        assert rejected['statusCode'] == 400
        assert client.list_identity_providers(UserPoolId=saml.USER_POOL_ID).get('Providers', []) == []

        monkeypatch.setattr(saml, 'lookup_txt_records', _txt_for_stored_token(table, 'example.com'))
        verified = saml.verify_domain(make_api_event(path_params={'name': body['idpName']}), None)
        assert verified['statusCode'] == 200
        verified_body = json.loads(verified['body'])
        assert verified_body['verificationStatus'] == 'verified'
        providers = client.list_identity_providers(UserPoolId=saml.USER_POOL_ID)['Providers']
        assert providers[0]['ProviderName'] == 'SAML-example-com'

        resolved = json.loads(saml.resolve_idp(
            {'queryStringParameters': {'email': 'person@example.com'}}, None
        )['body'])
        assert resolved['ssoEnabled'] is True
        assert resolved['idpName'] == 'SAML-example-com'
        assert 'dnsValue' not in resolved

        again = saml.verify_domain(make_api_event(path_params={'name': body['idpName']}), None)
        assert again['statusCode'] == 200

        taken = saml.create_idp(make_api_event(body={
            'displayName': 'Example SSO again',
            'emailDomain': 'example.com',
            'metadataUrl': 'https://idp.example/metadata',
        }), None)
        assert taken['statusCode'] == 409

    @mock_aws
    def test_verified_domain_cannot_be_claimed_by_another_tenant(self, aws_mock):
        import saml

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        seed_user(aws_mock, email='other@test.com', tenant_id='t-other', role='Admin')
        seed_saml_config(aws_mock, email_domain='example.com', tenant_id='t-123', verified=True)
        saml.dynamodb = __import__('boto3').resource('dynamodb', region_name='us-east-1')

        result = saml.create_idp(make_api_event(
            body={
                'displayName': 'Takeover',
                'emailDomain': 'example.com',
                'metadataUrl': 'https://idp.example/metadata',
            },
            email='other@test.com',
        ), None)
        assert result['statusCode'] == 409
        item = aws_mock.Table('fleetmarshal-saml-config-test').get_item(
            Key={'emailDomain': 'example.com'}
        )['Item']
        assert item['tenantId'] == 't-123'

    @mock_aws
    def test_unverified_claim_can_be_replaced_and_invalid_input_is_rejected(self, aws_mock):
        import saml

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        seed_user(aws_mock, email='other@test.com', tenant_id='t-other', role='Admin')
        seed_user(aws_mock, email='viewer@test.com', tenant_id='t-123', role='Viewer')
        saml.dynamodb = __import__('boto3').resource('dynamodb', region_name='us-east-1')
        seed_saml_config(aws_mock, email_domain='example.com', tenant_id='t-123', verified=False)

        replaced = saml.create_idp(make_api_event(
            body={
                'displayName': 'Other SSO',
                'emailDomain': 'example.com',
                'metadataUrl': 'https://idp.example/metadata',
            },
            email='other@test.com',
        ), None)
        assert replaced['statusCode'] == 201
        item = aws_mock.Table('fleetmarshal-saml-config-test').get_item(
            Key={'emailDomain': 'example.com'}
        )['Item']
        assert item['tenantId'] == 't-other'
        assert item['idpProvisioned'] is False

        denied = saml.create_idp(make_api_event(
            body={'displayName': 'Nope', 'emailDomain': 'example.com', 'metadataUrl': 'https://idp.example/metadata'},
            email='viewer@test.com',
        ), None)
        assert denied['statusCode'] == 403

        invalid = saml.create_idp(make_api_event(body={
            'displayName': 'Bad',
            'emailDomain': 'not a domain',
            'metadataUrl': 'http://idp.example/metadata',
        }), None)
        assert invalid['statusCode'] == 400

    @mock_aws
    def test_legacy_provider_verifies_without_creating_another(self, aws_mock, monkeypatch):
        import saml

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
        client = _bind_pool(saml)
        aws_mock.Table('fleetmarshal-saml-config-test').put_item(Item={
            'emailDomain': 'example.com',
            'tenantId': 't-123',
            'idpName': 'SAML-example-com',
            'displayName': 'Legacy',
            'createdAt': 1700000000,
        })
        resubmit = saml.create_idp(make_api_event(body={
            'displayName': 'Legacy again',
            'emailDomain': 'example.com',
            'metadataUrl': 'https://idp.example/metadata',
        }), None)
        assert resubmit['statusCode'] == 409
        stored = aws_mock.Table('fleetmarshal-saml-config-test').get_item(
            Key={'emailDomain': 'example.com'}
        )['Item']
        assert 'verificationStatus' not in stored
        assert 'idpProvisioned' not in stored

        monkeypatch.setattr(
            saml, 'lookup_txt_records',
            _txt_for_stored_token(aws_mock.Table('fleetmarshal-saml-config-test'), 'example.com'),
        )
        result = saml.verify_domain(make_api_event(path_params={'name': 'SAML-example-com'}), None)
        assert result['statusCode'] == 200
        assert json.loads(result['body'])['verificationStatus'] == 'verified'
        assert client.list_identity_providers(UserPoolId=saml.USER_POOL_ID).get('Providers', []) == []

    def test_catalog_registers_domain_verification(self):
        catalog = json.loads((pytest_repo() / 'infra' / 'catalog.json').read_text())
        route = catalog['verifySamlDomain']
        assert route['handler'] == 'saml.verify_domain'
        assert route['routes'] == [{
            'method': 'POST',
            'path': 'admin/saml/idp/{name}/verify',
            'auth': True,
        }]


def pytest_repo():
    from pathlib import Path
    return Path(__file__).resolve().parents[2]
