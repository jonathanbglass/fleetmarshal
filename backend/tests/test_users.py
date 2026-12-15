"""Tests for users.py — create_user_trigger and get_profile DynamoDB calls."""
import json
import pytest
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_tenant, seed_invitation


class TestCreateUserTrigger:
    @mock_aws
    def test_creates_user_and_tenant(self, aws_mock):
        """Should create a user record and tenant in DynamoDB."""
        import users

        # Re-bind module-level table refs to mocked tables
        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        event = {
            'request': {
                'userAttributes': {'email': 'new@test.com'}
            }
        }

        result = users.create_user_trigger(event, None)

        # Should return the event unchanged
        assert result == event

        # User should exist in DynamoDB
        user = users.users_table.get_item(Key={'email': 'new@test.com'}).get('Item')
        assert user is not None
        assert user['role'] == 'Admin'
        assert 'tenantId' in user

        # Tenant should exist
        tenant = users.tenants_table.get_item(
            Key={'tenantId': user['tenantId']}
        ).get('Item')
        assert tenant is not None
        assert tenant['businessName'] == 'My Organization'
        assert tenant.get('tier') == 'free_trial'
        assert tenant.get('maxAccounts') == 10

    @mock_aws
    def test_idempotent_skips_existing_user(self, aws_mock):
        """Should not create duplicate if user already exists."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='existing@test.com')

        event = {
            'request': {
                'userAttributes': {'email': 'existing@test.com'}
            }
        }

        result = users.create_user_trigger(event, None)
        assert result == event

    @mock_aws
    def test_no_email_returns_event(self, aws_mock):
        """Should return event without error if no email in attributes."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        event = {'request': {'userAttributes': {}}}
        result = users.create_user_trigger(event, None)
        assert result == event

    @mock_aws
    def test_federated_user_without_invitation_gets_no_tenant(self, aws_mock):
        """Google OAuth user with no pending invitation should NOT get a tenant."""
        import users
        import time

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        event = {
            'userName': 'Google_12345',
            'request': {
                'userAttributes': {'email': 'googler@test.com'}
            }
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        # No user record should exist
        user = users.users_table.get_item(Key={'email': 'googler@test.com'}).get('Item')
        assert user is None

    @mock_aws
    def test_federated_user_with_invitation_joins_tenant(self, aws_mock):
        """Google OAuth user with a pending invite should auto-join that tenant."""
        import users
        import time

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        seed_tenant(aws_mock, tenant_id='t-invited', name='Invited Org')
        seed_invitation(aws_mock, token='inv-google-1', email='googler@test.com',
                        tenant_id='t-invited', role='Viewer',
                        expires_at=int(time.time()) + 86400)

        event = {
            'userName': 'Google_12345',
            'request': {
                'userAttributes': {'email': 'googler@test.com'}
            }
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        # User should be linked to the invited tenant
        user = users.users_table.get_item(Key={'email': 'googler@test.com'}).get('Item')
        assert user is not None
        assert user['tenantId'] == 't-invited'
        assert user['role'] == 'Viewer'

    @mock_aws
    def test_email_user_without_invitation_creates_tenant(self, aws_mock):
        """Email/password sign-up with no invitation should still create a new tenant."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        event = {
            'userName': 'abc123-def456',
            'request': {
                'userAttributes': {'email': 'newuser@test.com'}
            }
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        # User should exist with a new tenant
        user = users.users_table.get_item(Key={'email': 'newuser@test.com'}).get('Item')
        assert user is not None
        assert user['role'] == 'Admin'
        assert 'tenantId' in user

        # Tenant should exist
        tenant = users.tenants_table.get_item(
            Key={'tenantId': user['tenantId']}
        ).get('Item')
        assert tenant is not None


class TestGetProfile:
    @mock_aws
    def test_returns_profile(self, aws_mock):
        """Should return user profile with tenant business name."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = {
            'requestContext': {
                'authorizer': {
                    'claims': {'email': 'admin@test.com'}
                }
            }
        }

        result = users.get_profile(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['email'] == 'admin@test.com'
        assert body['role'] == 'Admin'
        assert body['businessName'] == 'Test Org'
        assert body['tier'] == 'free_trial'
        assert body['maxAccounts'] == 10
        assert body['mbaAccountId'] == ''
        assert body['onboardingCompleted'] is False
        assert 'ssoStatus' in body
        assert 'loggingStatus' in body
        assert body['loggingRoleArn'] == ''
        assert result['headers']['ETag']
        assert result['headers']['Cache-Control'] == 'private, no-store'

        event['headers'] = {'If-None-Match': result['headers']['ETag']}
        again = users.get_profile(event, None)
        assert again['statusCode'] == 304
        assert again['body'] == ''

    @mock_aws
    def test_user_not_found(self, aws_mock):
        """Should return 404 if user not in DynamoDB."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        event = {
            'requestContext': {
                'authorizer': {
                    'claims': {'email': 'nobody@test.com'}
                }
            }
        }

        result = users.get_profile(event, None)
        assert result['statusCode'] == 404


class TestLogAuthSession:
    @mock_aws
    def test_login_writes_audit_entry(self, aws_mock):
        """POST /auth/session login should write category=auth login action."""
        import users
        import common.audit as audit_mod
        from boto3.dynamodb.conditions import Key

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        audit_mod.dynamodb = aws_mock

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(body={'action': 'login', 'details': {'source': 'web'}})
        result = users.log_auth_session(event, None)
        assert result['statusCode'] == 200

        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-123'),
        )['Items']
        assert len(items) == 1
        assert items[0]['action'] == 'login'
        assert items[0]['category'] == 'auth'
        assert items[0]['userEmail'] == 'admin@test.com'
        assert items[0]['result'] == 'success'
        details = json.loads(items[0]['details'])
        assert details['source'] == 'web'

    @mock_aws
    def test_logout_writes_audit_entry(self, aws_mock):
        """POST /auth/session logout should write category=auth logout action."""
        import users
        import common.audit as audit_mod
        from boto3.dynamodb.conditions import Key

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        audit_mod.dynamodb = aws_mock

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(body={'action': 'logout'})
        result = users.log_auth_session(event, None)
        assert result['statusCode'] == 200

        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-123'),
        )['Items']
        assert len(items) == 1
        assert items[0]['action'] == 'logout'
        assert items[0]['category'] == 'auth'

    @mock_aws
    def test_rejects_invalid_action(self, aws_mock):
        """Invalid action should return 400."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        seed_user(aws_mock)

        event = make_api_event(body={'action': 'refresh'})
        result = users.log_auth_session(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_skips_users_without_profile(self, aws_mock):
        """Federated users without a tenant profile should not fail login audit."""
        import users
        import common.audit as audit_mod

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        audit_mod.dynamodb = aws_mock

        event = make_api_event(body={'action': 'login'}, email='pending@test.com')
        result = users.log_auth_session(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['message'] == 'skipped'

        # No audit rows for unknown tenants
        table = aws_mock.Table('fleetmarshal-audit-trail-test')
        assert table.scan().get('Count', 0) == 0


class TestProfileHttp:
    @mock_aws
    def test_routes_auth_session_post(self, aws_mock):
        """profile_http should dispatch POST /auth/session to log_auth_session."""
        import users
        import common.audit as audit_mod
        from boto3.dynamodb.conditions import Key

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        audit_mod.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(body={'action': 'login'})
        event['httpMethod'] = 'POST'
        event['path'] = '/auth/session'
        event['resource'] = '/auth/session'

        result = users.profile_http(event, None)
        assert result['statusCode'] == 200
        items = aws_mock.Table('fleetmarshal-audit-trail-test').query(
            KeyConditionExpression=Key('tenantId').eq('t-123'),
        )['Items']
        assert items[0]['action'] == 'login'

    @mock_aws
    def test_routes_profile_get(self, aws_mock):
        """profile_http should dispatch GET /profile to get_profile."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event()
        event['httpMethod'] = 'GET'
        event['path'] = '/profile'
        event['resource'] = '/profile'

        result = users.profile_http(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['email'] == 'admin@test.com'

