"""
Tests for the revert module — handler logic, RBAC, tenant isolation, and snapshot updates.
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
    """Seed a connection, users, and applied snapshots for revert tests."""
    # Seed tenants with PRO tier to satisfy billing gates
    tenants_table = aws_mock.Table('fleetmarshal-tenants-test')
    tenants_table.put_item(Item={
        'tenantId': 'tenant-1',
        'businessName': 'TestOrg',
        'tier': 'pro',
        'maxAccounts': 10,
        'maxOrganizations': 1,
    })
    tenants_table.put_item(Item={
        'tenantId': 'wrong-tenant',
        'businessName': 'OtherOrg',
        'tier': 'pro',
        'maxAccounts': 10,
        'maxOrganizations': 1,
    })

    # Seed connection
    conn_table = aws_mock.Table('fleetmarshal-connections-test')
    conn_table.put_item(Item={
        'id': 'conn-abc',
        'tenantId': 'tenant-1',
        'orgName': 'TestOrg',
        'roleArn': 'arn:aws:iam::123456789012:role/TestRole',
        'externalId': 'ext-123',
    })
    # Seed admin user
    users_table = aws_mock.Table('fleetmarshal-users-test')
    users_table.put_item(Item={
        'email': 'admin@test.com',
        'tenantId': 'tenant-1',
        'role': 'Admin',
    })
    # Seed viewer user (non-Admin)
    users_table.put_item(Item={
        'email': 'viewer@test.com',
        'tenantId': 'tenant-1',
        'role': 'Viewer',
    })
    # Seed user from a different tenant
    users_table.put_item(Item={
        'email': 'other@test.com',
        'tenantId': 'wrong-tenant',
        'role': 'Admin',
    })
    return 'conn-abc'


def _make_event(connection_id, setting_id, email='admin@test.com'):
    """Build a POST /revert event."""
    return {
        'body': json.dumps({
            'connectionId': connection_id,
            'settingId': setting_id,
        }),
        'requestContext': {
            'authorizer': {
                'claims': {
                    'email': email,
                }
            }
        }
    }


def _seed_applied_snapshot(aws_mock, connection_id, setting_id, account_id, pre_state):
    """Insert an 'applied' snapshot directly into DynamoDB."""
    table = aws_mock.Table('fleetmarshal-remediation-snapshots-test')
    sk = f"{setting_id}#{account_id}#{int(time.time() * 1000)}"
    table.put_item(Item={
        'connectionId': connection_id,
        'sk': sk,
        'settingId': setting_id,
        'accountId': account_id,
        'preState': pre_state,
        'status': 'applied',
        'capturedAt': str(int(time.time() * 1000)),
        'appliedAt': str(int(time.time() * 1000)),
        'ttl': int(time.time()) + 30 * 86400,
    })
    return sk


# ---------------------------------------------------------------------------
#  Handler tests — RBAC & validation
# ---------------------------------------------------------------------------

class TestRevertHandlerAuth:
    """Tests for RBAC, tenant isolation, and input validation."""

    def test_missing_fields(self, snapshot_table, _seed_connection):
        """Handler returns 400 when connectionId or settingId is missing."""
        from revert import revert_handler

        event = {
            'body': json.dumps({}),
            'requestContext': {
                'authorizer': {'claims': {'email': 'admin@test.com'}}
            }
        }
        resp = revert_handler(event, None)
        assert resp['statusCode'] == 400

    def test_non_admin_rejected(self, snapshot_table, _seed_connection):
        """Viewer users cannot trigger reverts."""
        from revert import revert_handler

        event = _make_event('conn-abc', 'storage-1', email='viewer@test.com')
        resp = revert_handler(event, None)
        assert resp['statusCode'] == 403
        assert 'Admin' in json.loads(resp['body'])['error']

    def test_tenant_isolation(self, snapshot_table, _seed_connection):
        """Users from a different tenant cannot revert."""
        from revert import revert_handler

        event = _make_event('conn-abc', 'storage-1', email='other@test.com')
        resp = revert_handler(event, None)
        assert resp['statusCode'] == 404

    def test_no_applied_snapshots(self, snapshot_table, _seed_connection):
        """When no applied snapshots exist, handler returns gracefully."""
        from revert import revert_handler

        event = _make_event('conn-abc', 'storage-1')
        resp = revert_handler(event, None)
        assert resp['statusCode'] == 200
        body = json.loads(resp['body'])
        assert body['reverted'] is False
        assert 'No applied snapshots' in body['message']


# ---------------------------------------------------------------------------
#  Handler tests — revert execution
# ---------------------------------------------------------------------------

from tests.conftest import inline_async, queued_job

# ---------------------------------------------------------------------------
#  Handler tests — revert execution
# ---------------------------------------------------------------------------

@pytest.fixture
def run_revert_jobs(monkeypatch):
    import revert
    monkeypatch.setattr('jobs.launch_async', inline_async(revert.revert_worker))


class TestRevertExecution:
    """Tests for the actual revert flow with mocked AWS calls."""

    @patch('revert._revert_setting')
    @patch('revert.log_action')
    def test_revert_marks_snapshot_reverted(self, mock_audit, mock_revert_setting,
                                            snapshot_table, _seed_connection, aws_mock,
                                            run_revert_jobs):
        """After a successful revert, the snapshot status becomes 'reverted'."""
        from revert import revert_handler
        from snapshot import list_snapshots

        sk = _seed_applied_snapshot(aws_mock, 'conn-abc', 'iam-5', '111111111111',
                                     {'passwordPolicy': {'RequireUppercaseCharacters': False}})

        event = _make_event('conn-abc', 'iam-5')
        resp = revert_handler(event, None)

        job = queued_job(aws_mock, resp)
        body = job['result']
        assert body['reverted'] is True
        assert body['revertedCount'] == 1

        # Verify snapshot is now 'reverted'
        snaps = list_snapshots('conn-abc', setting_id='iam-5')
        assert snaps[0]['status'] == 'reverted'
        assert 'revertedAt' in snaps[0]

    @patch('revert._revert_setting')
    @patch('revert.log_action')
    def test_revert_audit_logged(self, mock_audit, mock_revert_setting,
                                  snapshot_table, _seed_connection, aws_mock,
                                  run_revert_jobs):
        """Revert actions are recorded in the audit trail."""
        from revert import revert_handler

        _seed_applied_snapshot(aws_mock, 'conn-abc', 'storage-3', '111111111111',
                                {'regions': [{'region': 'us-east-1', 'enabled': False}]})

        event = _make_event('conn-abc', 'storage-3')
        revert_handler(event, None)

        mock_audit.assert_called_once()
        call_args = mock_audit.call_args
        assert call_args.kwargs.get('action') == 'revert'
        assert call_args.kwargs.get('details', {}).get('settingId') == 'storage-3'

    @patch('revert._revert_setting', side_effect=Exception("AWS blew up"))
    @patch('revert.log_action')
    def test_revert_failure_logged(self, mock_audit, mock_revert_setting,
                                    snapshot_table, _seed_connection, aws_mock,
                                    run_revert_jobs):
        """If a revert fails, errors are in the execution log but handler doesn't crash."""
        from revert import revert_handler

        _seed_applied_snapshot(aws_mock, 'conn-abc', 'db-1', '111111111111',
                                {'tables': [{'name': 'MyTable', 'pitrEnabled': False}]})

        event = _make_event('conn-abc', 'db-1')
        resp = revert_handler(event, None)

        job = queued_job(aws_mock, resp)
        body = job['result']
        assert body['revertedCount'] == 0  # Failed, so 0 reverted

        # Check that error is in execution log
        log_messages = [e['message'] for e in body['executionLog']]
        assert any('failed' in m.lower() or 'error' in m.lower() for m in log_messages)

    @patch('revert._revert_setting')
    @patch('revert.log_action')
    def test_multiple_snapshots_reverted(self, mock_audit, mock_revert_setting,
                                          snapshot_table, _seed_connection, aws_mock,
                                          run_revert_jobs):
        """Multiple applied snapshots for different accounts are all reverted."""
        from revert import revert_handler

        _seed_applied_snapshot(aws_mock, 'conn-abc', 'storage-1', '111111111111',
                                {'accountBPA': None})
        time.sleep(0.01)  # Ensure different timestamps
        _seed_applied_snapshot(aws_mock, 'conn-abc', 'storage-1', '222222222222',
                                {'accountBPA': {'BlockPublicAcls': True}})

        event = _make_event('conn-abc', 'storage-1')
        resp = revert_handler(event, None)

        body = queued_job(aws_mock, resp)['result']
        assert body['revertedCount'] == 2

    @patch('revert._revert_setting')
    @patch('revert.log_action')
    def test_revert_org_root_account_id(self, mock_audit, mock_revert_setting,
                                         snapshot_table, _seed_connection, aws_mock,
                                         run_revert_jobs):
        """Snapshots with account_id='org-root' (iam-1) should revert successfully."""
        from revert import revert_handler

        _seed_applied_snapshot(aws_mock, 'conn-abc', 'iam-1', 'org-root',
                                {'existingScps': []})

        event = _make_event('conn-abc', 'iam-1')
        resp = revert_handler(event, None)

        job = queued_job(aws_mock, resp)
        body = job['result']
        assert body['reverted'] is True
        assert body['revertedCount'] == 1
        assert mock_revert_setting.call_count == 1


# ---------------------------------------------------------------------------
#  Unit tests — mark_snapshot_reverted
# ---------------------------------------------------------------------------

class TestMarkSnapshotReverted:
    """Tests for the mark_snapshot_reverted function in snapshot.py."""

    def test_mark_reverted(self, snapshot_table):
        """mark_snapshot_reverted updates status and adds revertedAt."""
        from snapshot import save_snapshot, mark_snapshot_applied, mark_snapshot_reverted, list_snapshots

        sk = save_snapshot('conn-1', 'iam-5', '111111111111', {'before': True})
        mark_snapshot_applied('conn-1', sk)
        mark_snapshot_reverted('conn-1', sk)

        items = list_snapshots('conn-1')
        assert items[0]['status'] == 'reverted'
        assert 'revertedAt' in items[0]
