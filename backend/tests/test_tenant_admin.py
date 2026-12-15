"""Tests for users.py — update_tenant, list_tenant_members, update_member_role,
remove_member, and PostConfirmation invitation-check flow."""
import json
import time
import pytest
from moto import mock_aws

from tests.conftest import (make_api_event, seed_user, seed_tenant,
                             seed_invitation)


class TestUpdateTenant:
    @mock_aws
    def test_admin_can_rename_org(self, aws_mock):
        """Admin should be able to update the organization name."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(
            body={'businessName': 'Acme Corp'},
            email='admin@test.com'
        )

        result = users.update_tenant(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['businessName'] == 'Acme Corp'

        # Verify in DB
        tenant = aws_mock.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-123'}
        ).get('Item')
        assert tenant['businessName'] == 'Acme Corp'

    @mock_aws
    def test_non_admin_denied(self, aws_mock):
        """Viewer should not be able to update tenant settings."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='viewer@test.com', role='Viewer')

        event = make_api_event(
            body={'businessName': 'Hacked Name'},
            email='viewer@test.com'
        )

        result = users.update_tenant(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_empty_name_rejected(self, aws_mock):
        """Should reject empty business name."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(body={'businessName': '  '}, email='admin@test.com')

        result = users.update_tenant(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_admin_can_save_onboarding_fields(self, aws_mock):
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(body={
            'mbaAccountId': '123456789012',
            'ssoStatus': 'skipped',
            'loggingStatus': 'pending',
            'loggingRoleArn': 'arn:aws:iam::123456789012:role/FleetMarshal-LogExport',
            'onboardingCompleted': True,
        }, email='admin@test.com')
        result = users.update_tenant(event, None)
        assert result['statusCode'] == 200, result['body']
        tenant = aws_mock.Table('fleetmarshal-tenants-test').get_item(
            Key={'tenantId': 't-123'}
        ).get('Item')
        assert tenant['mbaAccountId'] == '123456789012'
        assert tenant['ssoStatus'] == 'skipped'
        assert tenant['loggingStatus'] == 'pending'
        assert tenant['onboardingCompleted'] is True

    @mock_aws
    def test_rejects_invalid_mba_account_id(self, aws_mock):
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        seed_user(aws_mock)
        seed_tenant(aws_mock)
        event = make_api_event(body={'mbaAccountId': '123'}, email='admin@test.com')
        result = users.update_tenant(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_rejects_invalid_sso_status(self, aws_mock):
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        seed_user(aws_mock)
        seed_tenant(aws_mock)
        event = make_api_event(body={'ssoStatus': 'enabled'}, email='admin@test.com')
        result = users.update_tenant(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_long_name_rejected(self, aws_mock):
        """Should reject names over 100 chars."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(
            body={'businessName': 'A' * 101},
            email='admin@test.com'
        )

        result = users.update_tenant(event, None)
        assert result['statusCode'] == 400


class TestListTenantMembers:
    @mock_aws
    def test_returns_members(self, aws_mock):
        """Should return all members in the tenant."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', role='Admin')
        seed_user(aws_mock, email='viewer@test.com', role='Viewer')

        event = make_api_event(email='admin@test.com')

        result = users.list_tenant_members(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body) == 2
        emails = [m['email'] for m in body]
        assert 'admin@test.com' in emails
        assert 'viewer@test.com' in emails

    @mock_aws
    def test_excludes_other_tenants(self, aws_mock):
        """Should not return members from other tenants."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com')
        seed_user(aws_mock, email='other@test.com', tenant_id='t-other')

        event = make_api_event(email='admin@test.com')

        result = users.list_tenant_members(event, None)
        body = json.loads(result['body'])
        assert len(body) == 1
        assert body[0]['email'] == 'admin@test.com'

    @mock_aws
    def test_viewer_denied(self, aws_mock):
        """Viewer should not be able to list tenant members."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='viewer@test.com', role='Viewer')

        event = make_api_event(email='viewer@test.com')

        result = users.list_tenant_members(event, None)
        assert result['statusCode'] == 403

        body = json.loads(result['body'])
        assert 'Only Admins' in body['error']

    @mock_aws
    def test_readonly_denied(self, aws_mock):
        """ReadOnly should not be able to list tenant members."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='readonly@test.com', role='ReadOnly')

        event = make_api_event(email='readonly@test.com')

        result = users.list_tenant_members(event, None)
        assert result['statusCode'] == 403


class TestUpdateMemberRole:
    @mock_aws
    def test_admin_can_change_role(self, aws_mock):
        """Admin should be able to change another user's role."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', role='Admin')
        seed_user(aws_mock, email='viewer@test.com', role='Viewer')

        event = make_api_event(
            body={'role': 'ReadOnly'},
            path_params={'email': 'viewer@test.com'},
            email='admin@test.com'
        )

        result = users.update_member_role(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['role'] == 'ReadOnly'

        # Verify in DB
        user = aws_mock.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'viewer@test.com'}
        ).get('Item')
        assert user['role'] == 'ReadOnly'

    @mock_aws
    def test_cannot_change_own_role(self, aws_mock):
        """Admin should not be able to change their own role."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', role='Admin')

        event = make_api_event(
            body={'role': 'Viewer'},
            path_params={'email': 'admin@test.com'},
            email='admin@test.com'
        )

        result = users.update_member_role(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_invalid_role_rejected(self, aws_mock):
        """Should reject invalid role names."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', role='Admin')
        seed_user(aws_mock, email='target@test.com', role='Viewer')

        event = make_api_event(
            body={'role': 'SuperAdmin'},
            path_params={'email': 'target@test.com'},
            email='admin@test.com'
        )

        result = users.update_member_role(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_cross_tenant_denied(self, aws_mock):
        """Should not allow changing roles for users in different tenants."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123')
        seed_user(aws_mock, email='other@test.com', tenant_id='t-other')

        event = make_api_event(
            body={'role': 'Admin'},
            path_params={'email': 'other@test.com'},
            email='admin@test.com'
        )

        result = users.update_member_role(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    def test_viewer_cannot_change_roles(self, aws_mock):
        """Viewer should be denied from changing roles."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='viewer@test.com', role='Viewer')
        seed_user(aws_mock, email='target@test.com', role='Viewer')

        event = make_api_event(
            body={'role': 'Admin'},
            path_params={'email': 'target@test.com'},
            email='viewer@test.com'
        )

        result = users.update_member_role(event, None)
        assert result['statusCode'] == 403


class TestRemoveMember:
    @mock_aws
    def test_admin_can_remove_member(self, aws_mock):
        """Admin should be able to remove another user."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', role='Admin')
        seed_user(aws_mock, email='target@test.com', role='Viewer')

        event = make_api_event(
            path_params={'email': 'target@test.com'},
            email='admin@test.com'
        )

        result = users.remove_member(event, None)
        assert result['statusCode'] == 200

        # User should be gone from DB
        user = aws_mock.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'target@test.com'}
        ).get('Item')
        assert user is None

    @mock_aws
    def test_cannot_remove_self(self, aws_mock):
        """Admin should not be able to remove themselves."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', role='Admin')

        event = make_api_event(
            path_params={'email': 'admin@test.com'},
            email='admin@test.com'
        )

        result = users.remove_member(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_cross_tenant_denied(self, aws_mock):
        """Should not allow removing users from different tenants."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='admin@test.com', tenant_id='t-123')
        seed_user(aws_mock, email='other@test.com', tenant_id='t-other')

        event = make_api_event(
            path_params={'email': 'other@test.com'},
            email='admin@test.com'
        )

        result = users.remove_member(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    def test_viewer_cannot_remove(self, aws_mock):
        """Viewer should be denied from removing members."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='viewer@test.com', role='Viewer')
        seed_user(aws_mock, email='target@test.com', role='Viewer')

        event = make_api_event(
            path_params={'email': 'target@test.com'},
            email='viewer@test.com'
        )

        result = users.remove_member(event, None)
        assert result['statusCode'] == 403


class TestPostConfirmationWithInvitation:
    @mock_aws
    def test_joins_tenant_via_invitation(self, aws_mock):
        """New user with pending invitation should join the inviter's tenant."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        seed_tenant(aws_mock)
        # Create a pending invitation with future expiry
        future = int(time.time()) + 86400
        seed_invitation(aws_mock, token='tok-join', email='newbie@test.com',
                        tenant_id='t-123', role='Viewer', expires_at=future)

        event = {
            'request': {'userAttributes': {'email': 'newbie@test.com'}},
            'userName': 'newbie@test.com',
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        # User should be in the inviter's tenant
        user = aws_mock.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'newbie@test.com'}
        ).get('Item')
        assert user is not None
        assert user['tenantId'] == 't-123'
        assert user['role'] == 'Viewer'

        # Invitation should be marked accepted
        inv = aws_mock.Table('fleetmarshal-invitations-test').get_item(
            Key={'token': 'tok-join'}
        ).get('Item')
        assert inv['status'] == 'accepted'

    @mock_aws
    def test_creates_new_tenant_without_invitation(self, aws_mock):
        """New user without invitation should get a brand new tenant."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        event = {
            'request': {'userAttributes': {'email': 'solo@test.com'}},
            'userName': 'solo@test.com',
        }

        result = users.create_user_trigger(event, None)
        assert result == event

        user = aws_mock.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'solo@test.com'}
        ).get('Item')
        assert user is not None
        assert user['role'] == 'Admin'
        assert user['tenantId'] != 't-123'  # Should be a new unique tenant

    @mock_aws
    def test_ignores_expired_invitation(self, aws_mock):
        """Expired invitation should be ignored; new tenant created."""
        import users

        users.users_table = aws_mock.Table('fleetmarshal-users-test')
        users.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
        users.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')

        # Expired invitation
        seed_invitation(aws_mock, token='tok-expired', email='newbie@test.com',
                        tenant_id='t-123', expires_at=1000000000)

        event = {
            'request': {'userAttributes': {'email': 'newbie@test.com'}},
            'userName': 'newbie@test.com',
        }

        result = users.create_user_trigger(event, None)

        user = aws_mock.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'newbie@test.com'}
        ).get('Item')
        assert user is not None
        # Should have created their own tenant, not joined t-123
        assert user['role'] == 'Admin'
