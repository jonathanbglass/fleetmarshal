"""Tests for invitations.py — create, list, accept, delete invitation flows."""
import json
import time
import pytest
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_tenant, seed_invitation


class TestCreateInvitation:
    @mock_aws
    def test_admin_can_create_invitation(self, aws_mock):
        """Admin should be able to create an invitation."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(
            body={'email': 'newuser@test.com', 'role': 'Viewer'},
            email='admin@test.com'
        )

        result = invitations.create_invitation(event, None)
        assert result['statusCode'] == 201

        body = json.loads(result['body'])
        assert body['email'] == 'newuser@test.com'
        assert body['role'] == 'Viewer'
        assert 'token' in body
        assert 'inviteLink' in body
        assert body['expiresAt'] > int(time.time())

    @mock_aws
    def test_non_admin_cannot_create_invitation(self, aws_mock):
        """Viewer should be denied from creating invitations."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='viewer@test.com', role='Viewer')

        event = make_api_event(
            body={'email': 'newuser@test.com', 'role': 'Viewer'},
            email='viewer@test.com'
        )

        result = invitations.create_invitation(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_rejects_missing_email(self, aws_mock):
        """Should return 400 if email is missing."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(body={'role': 'Viewer'}, email='admin@test.com')

        result = invitations.create_invitation(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_rejects_invalid_role(self, aws_mock):
        """Should return 400 for invalid role."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_tenant(aws_mock)

        event = make_api_event(
            body={'email': 'test@test.com', 'role': 'SuperUser'},
            email='admin@test.com'
        )

        result = invitations.create_invitation(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_rejects_existing_member(self, aws_mock):
        """Should return 409 if invitee is already a member of this tenant."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_user(aws_mock, email='existing@test.com', role='Viewer')
        seed_tenant(aws_mock)

        event = make_api_event(
            body={'email': 'existing@test.com', 'role': 'Viewer'},
            email='admin@test.com'
        )

        result = invitations.create_invitation(event, None)
        assert result['statusCode'] == 409


class TestListInvitations:
    @mock_aws
    def test_lists_invitations_for_tenant(self, aws_mock):
        """Should return all invitations for the caller's tenant."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_invitation(aws_mock, token='tok-1', email='user1@test.com')
        seed_invitation(aws_mock, token='tok-2', email='user2@test.com')

        event = make_api_event(email='admin@test.com')

        result = invitations.list_invitations(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body) == 2

    @mock_aws
    def test_empty_list(self, aws_mock):
        """Should return empty list when no invitations exist."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)

        event = make_api_event(email='admin@test.com')

        result = invitations.list_invitations(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body) == 0


class TestAcceptInvitation:
    @mock_aws
    def test_accept_valid_invitation(self, aws_mock):
        """Should accept invitation and link user to tenant."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_tenant(aws_mock)
        # Create invitation with a future expiry
        future = int(time.time()) + 86400
        seed_invitation(aws_mock, token='valid-tok', email='invitee@test.com',
                        expires_at=future)

        event = make_api_event(
            body={'token': 'valid-tok'},
            email='invitee@test.com'
        )

        result = invitations.accept_invitation(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['tenantId'] == 't-123'
        assert body['role'] == 'Viewer'

        # User should now exist in UsersTable
        user = aws_mock.Table('fleetmarshal-users-test').get_item(
            Key={'email': 'invitee@test.com'}
        ).get('Item')
        assert user is not None
        assert user['tenantId'] == 't-123'
        assert user['role'] == 'Viewer'

        # Invitation status should be 'accepted'
        inv = aws_mock.Table('fleetmarshal-invitations-test').get_item(
            Key={'token': 'valid-tok'}
        ).get('Item')
        assert inv['status'] == 'accepted'

    @mock_aws
    def test_reject_expired_invitation(self, aws_mock):
        """Should reject an expired invitation."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        # Expired invitation
        seed_invitation(aws_mock, token='expired-tok', email='invitee@test.com',
                        expires_at=1000000000)

        event = make_api_event(
            body={'token': 'expired-tok'},
            email='invitee@test.com'
        )

        result = invitations.accept_invitation(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    def test_reject_wrong_email(self, aws_mock):
        """Should reject if email doesn't match invitation."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        future = int(time.time()) + 86400
        seed_invitation(aws_mock, token='tok-1', email='correct@test.com',
                        expires_at=future)

        event = make_api_event(
            body={'token': 'tok-1'},
            email='wrong@test.com'
        )

        result = invitations.accept_invitation(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_reject_not_found(self, aws_mock):
        """Should return 404 for nonexistent token."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        event = make_api_event(
            body={'token': 'nonexistent'},
            email='invitee@test.com'
        )

        result = invitations.accept_invitation(event, None)
        assert result['statusCode'] == 404

    @mock_aws
    def test_reject_already_accepted(self, aws_mock):
        """Should reject if invitation is already accepted."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        future = int(time.time()) + 86400
        seed_invitation(aws_mock, token='accepted-tok', email='invitee@test.com',
                        status='accepted', expires_at=future)

        event = make_api_event(
            body={'token': 'accepted-tok'},
            email='invitee@test.com'
        )

        result = invitations.accept_invitation(event, None)
        assert result['statusCode'] == 400


class TestDeleteInvitation:
    @mock_aws
    def test_admin_can_delete(self, aws_mock):
        """Admin should be able to delete/revoke an invitation."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock)
        seed_invitation(aws_mock, token='del-tok')

        event = make_api_event(
            path_params={'token': 'del-tok'},
            email='admin@test.com'
        )

        result = invitations.delete_invitation(event, None)
        assert result['statusCode'] == 200

        # Should be gone from DB
        inv = aws_mock.Table('fleetmarshal-invitations-test').get_item(
            Key={'token': 'del-tok'}
        ).get('Item')
        assert inv is None

    @mock_aws
    def test_non_admin_cannot_delete(self, aws_mock):
        """Viewer should not be able to delete invitations."""
        import invitations

        invitations.invitations_table = aws_mock.Table('fleetmarshal-invitations-test')
        invitations.users_table = aws_mock.Table('fleetmarshal-users-test')
        invitations.tenants_table = aws_mock.Table('fleetmarshal-tenants-test')

        seed_user(aws_mock, email='viewer@test.com', role='Viewer')
        seed_invitation(aws_mock, token='del-tok')

        event = make_api_event(
            path_params={'token': 'del-tok'},
            email='viewer@test.com'
        )

        result = invitations.delete_invitation(event, None)
        assert result['statusCode'] == 403
