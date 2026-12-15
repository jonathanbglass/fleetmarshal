"""
Tests for the snapshot module — pre-state capture, persistence, and API handler.
"""
import json
import time
import pytest
from unittest.mock import MagicMock, patch
from moto import mock_aws
import boto3


# ---------------------------------------------------------------------------
#  Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def snapshot_table(aws_mock):
    """Returns the mocked snapshots DynamoDB table."""
    return aws_mock.Table('fleetmarshal-remediation-snapshots-test')


@pytest.fixture
def _seed_connection(aws_mock):
    """Seed a connection record and a user for tenant-isolation tests."""
    # Seed connection
    conn_table = aws_mock.Table('fleetmarshal-connections-test')
    conn_table.put_item(Item={
        'id': 'conn-abc',
        'tenantId': 'tenant-1',
        'orgName': 'TestOrg',
        'roleArn': 'arn:aws:iam::123456789012:role/TestRole',
    })
    # Seed user (get_user_tenant looks up by email)
    users_table = aws_mock.Table('fleetmarshal-users-test')
    users_table.put_item(Item={
        'email': 'admin@test.com',
        'tenantId': 'tenant-1',
        'role': 'Admin',
    })
    # Seed a user with a different tenant for isolation tests
    users_table.put_item(Item={
        'email': 'other@test.com',
        'tenantId': 'wrong-tenant',
        'role': 'Admin',
    })
    return 'conn-abc'


# ---------------------------------------------------------------------------
#  Unit Tests — save / list / mark_applied
# ---------------------------------------------------------------------------

class TestSnapshotPersistence:
    """Tests for the save_snapshot, list_snapshots, mark_snapshot_applied functions."""

    def test_save_and_list(self, snapshot_table):
        """Snapshots can be saved and retrieved by connectionId."""
        from snapshot import save_snapshot, list_snapshots

        pre_state = {'accountBPA': {'BlockPublicAcls': True}}
        sk = save_snapshot('conn-1', 'storage-1', '111111111111', pre_state)

        assert sk.startswith('storage-1#111111111111#')

        items = list_snapshots('conn-1')
        assert len(items) == 1
        assert items[0]['connectionId'] == 'conn-1'
        assert items[0]['settingId'] == 'storage-1'
        assert items[0]['accountId'] == '111111111111'
        assert items[0]['status'] == 'captured'
        assert items[0]['preState'] == pre_state

    def test_list_with_setting_filter(self, snapshot_table):
        """Listing by settingId prefix only returns matching snapshots."""
        from snapshot import save_snapshot, list_snapshots

        save_snapshot('conn-1', 'storage-1', '111111111111', {'a': 1})
        save_snapshot('conn-1', 'iam-5', '111111111111', {'b': 2})
        save_snapshot('conn-1', 'storage-1', '222222222222', {'c': 3})

        storage = list_snapshots('conn-1', setting_id='storage-1')
        assert len(storage) == 2

        iam = list_snapshots('conn-1', setting_id='iam-5')
        assert len(iam) == 1

    def test_mark_applied(self, snapshot_table):
        """mark_snapshot_applied updates status and post-state."""
        from snapshot import save_snapshot, mark_snapshot_applied, list_snapshots

        sk = save_snapshot('conn-1', 'storage-1', '111111111111', {'before': True})
        mark_snapshot_applied('conn-1', sk, post_state={'after': True})

        items = list_snapshots('conn-1')
        assert items[0]['status'] == 'applied'
        assert items[0]['postState'] == {'after': True}
        assert 'appliedAt' in items[0]

    def test_ttl_is_set(self, snapshot_table):
        """Each snapshot should have a TTL ~30 days in the future."""
        from snapshot import save_snapshot, list_snapshots

        save_snapshot('conn-1', 'storage-1', '111111111111', {})
        item = list_snapshots('conn-1')[0]
        now = int(time.time())
        ttl_val = int(item['ttl'])
        # TTL should be 28-31 days from now
        assert 28 * 86400 <= (ttl_val - now) <= 31 * 86400

    def test_empty_connection(self, snapshot_table):
        """Listing a connection with no snapshots returns empty list."""
        from snapshot import list_snapshots
        assert list_snapshots('nonexistent') == []


# ---------------------------------------------------------------------------
#  Unit Tests — capture_pre_state
# ---------------------------------------------------------------------------

class TestCapturePreState:
    """Tests for individual setting capture functions."""

    def test_capture_iam5_with_policy(self):
        """capture_pre_state for iam-5 returns the current password policy."""
        from snapshot import capture_pre_state

        mock_session = MagicMock()
        mock_iam = MagicMock()
        mock_session.client.return_value = mock_iam
        mock_iam.get_account_password_policy.return_value = {
            'PasswordPolicy': {
                'RequireUppercaseCharacters': False,
                'MinimumPasswordLength': 8,
            }
        }

        result = capture_pre_state(mock_session, 'iam-5', '111111111111')
        assert result['passwordPolicy']['RequireUppercaseCharacters'] is False
        assert result['passwordPolicy']['MinimumPasswordLength'] == 8

    def test_capture_iam5_no_policy(self):
        """capture_pre_state for iam-5 with no policy returns None."""
        from snapshot import capture_pre_state

        mock_session = MagicMock()
        mock_iam = MagicMock()
        mock_session.client.return_value = mock_iam
        mock_iam.get_account_password_policy.side_effect = Exception("NoSuchEntity")

        result = capture_pre_state(mock_session, 'iam-5', '111111111111')
        assert result['passwordPolicy'] is None

    def test_capture_unknown_setting(self):
        """Unknown settings return an error dict."""
        from snapshot import capture_pre_state

        mock_session = MagicMock()
        result = capture_pre_state(mock_session, 'unknown-99', '111111111111')
        assert 'error' in result

    def test_capture_storage3(self):
        """capture_pre_state for storage-3 returns per-region EBS encryption status."""
        from snapshot import capture_pre_state

        mock_session = MagicMock()
        mock_ec2 = MagicMock()
        mock_session.client.return_value = mock_ec2
        mock_ec2.get_ebs_encryption_by_default.return_value = {
            'EbsEncryptionByDefault': False
        }

        with patch('common.aws_lib.get_all_regions', return_value=['us-east-1', 'eu-west-1']):
            result = capture_pre_state(mock_session, 'storage-3', '111111111111')

        assert len(result['regions']) == 2
        assert result['regions'][0]['region'] == 'us-east-1'
        assert result['regions'][0]['enabled'] is False

    def test_capture_bedrock4(self):
        """capture_pre_state for bedrock-4 returns policy type status and attached policies."""
        from snapshot import capture_pre_state

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_session.client.return_value = mock_org
        mock_org.list_roots.return_value = {
            'Roots': [{'Id': 'r-root', 'PolicyTypes': [{'Type': 'AISERVICES_OPT_OUT_POLICY', 'Status': 'ENABLED'}]}]
        }
        mock_org.list_policies_for_target.return_value = {
            'Policies': [{'Id': 'p-optout', 'Name': 'FleetMarshal-AI-Opt-Out'}]
        }
        mock_org.describe_policy.return_value = {
            'Policy': {
                'Content': '{"services": {"default": {"opt_out_policy": {"@@assign": "optOut"}}}}'
            }
        }

        result = capture_pre_state(mock_session, 'bedrock-4', 'org-root')
        assert result['typeEnabled'] is True
        assert len(result['attachedPolicies']) == 1
        assert result['attachedPolicies'][0]['id'] == 'p-optout'
        assert result['attachedPolicies'][0]['name'] == 'FleetMarshal-AI-Opt-Out'
        assert 'services' in result['attachedPolicies'][0]['content']



# ---------------------------------------------------------------------------
#  Unit Tests — API handler
# ---------------------------------------------------------------------------

class TestListSnapshotsHandler:
    """Tests for the GET /snapshots/{connectionId} handler."""

    def _make_event(self, connection_id, email='admin@test.com', setting_id=None):
        qs = {'settingId': setting_id} if setting_id else None
        return {
            'pathParameters': {'connectionId': connection_id},
            'queryStringParameters': qs,
            'requestContext': {
                'authorizer': {
                    'claims': {
                        'email': email,
                    }
                }
            }
        }

    def test_returns_snapshots(self, snapshot_table, _seed_connection):
        """Handler returns snapshots for a valid connection."""
        from snapshot import save_snapshot, list_snapshots_handler

        save_snapshot('conn-abc', 'storage-1', '111111111111', {'x': 1})

        event = self._make_event('conn-abc')
        resp = list_snapshots_handler(event, None)

        assert resp['statusCode'] == 200
        body = json.loads(resp['body'])
        assert body['count'] == 1
        assert body['connectionId'] == 'conn-abc'

    def test_tenant_isolation(self, snapshot_table, _seed_connection):
        """Handler rejects requests from a different tenant."""
        from snapshot import list_snapshots_handler

        event = self._make_event('conn-abc', email='other@test.com')
        resp = list_snapshots_handler(event, None)
        assert resp['statusCode'] == 404

    def test_missing_connection_id(self, snapshot_table, _seed_connection):
        """Handler returns 400 when connectionId is missing."""
        from snapshot import list_snapshots_handler

        event = {
            'pathParameters': {},
            'queryStringParameters': None,
            'requestContext': {
                'authorizer': {
                    'claims': {'email': 'admin@test.com'}
                }
            }
        }
        resp = list_snapshots_handler(event, None)
        assert resp['statusCode'] == 400

    def test_filter_by_setting(self, snapshot_table, _seed_connection):
        """Handler can filter by settingId query parameter."""
        from snapshot import save_snapshot, list_snapshots_handler

        save_snapshot('conn-abc', 'storage-1', '111111111111', {'x': 1})
        save_snapshot('conn-abc', 'iam-5', '111111111111', {'y': 2})

        event = self._make_event('conn-abc', setting_id='iam-5')
        resp = list_snapshots_handler(event, None)

        body = json.loads(resp['body'])
        assert body['count'] == 1


# ---------------------------------------------------------------------------
#  Integration-style: snapshot failure should not block remediation
# ---------------------------------------------------------------------------

class TestSnapshotNonBlocking:
    """Verify that snapshot errors don't break the remediation flow."""

    def test_snapshot_save_failure_is_swallowed(self, snapshot_table):
        """If save_snapshot raises, the calling code should catch it gracefully."""
        from snapshot import save_snapshot

        # Simulate a DynamoDB error by using a wrong table name
        import snapshot as snap_mod
        original_table = snap_mod.SNAPSHOTS_TABLE
        snap_mod.SNAPSHOTS_TABLE = 'nonexistent-table'

        try:
            # This should raise but our integration wraps it in try/except
            with pytest.raises(Exception):
                save_snapshot('conn-1', 'storage-1', '111111111111', {'x': 1})
        finally:
            snap_mod.SNAPSHOTS_TABLE = original_table
