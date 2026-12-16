"""
Tests for revert_all_handler and scheduled_revert.
Also tests the isDemo gate in connections.update().
"""
import json
import time
import pytest
from unittest.mock import patch, MagicMock

from tests.conftest import seed_user, seed_connection, make_api_event, inline_async, queued_job


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _seed_demo_env(aws_mock, is_demo=True):
    """Set up a connection + users for revert-all tests."""
    from tests.conftest import seed_tenant
    seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
    seed_tenant(aws_mock, tenant_id='wrong-tenant', tier='pro')

    seed_user(aws_mock, email='admin@test.com', tenant_id='t-123', role='Admin')
    seed_user(aws_mock, email='viewer@test.com', tenant_id='t-123', role='Viewer')
    seed_user(aws_mock, email='other@test.com', tenant_id='wrong-tenant', role='Admin')
    seed_user(aws_mock, email='support@example.com', tenant_id='t-123', role='Admin')
    return seed_connection(aws_mock, conn_id='conn-1', tenant_id='t-123', isDemo=is_demo)


def _seed_applied_snapshot(aws_mock, conn_id, setting_id, account_id, pre_state):
    """Insert an applied snapshot."""
    table = aws_mock.Table('fleetmarshal-remediation-snapshots-test')
    sk = f"{setting_id}#{account_id}#{int(time.time() * 1000)}"
    table.put_item(Item={
        'connectionId': conn_id,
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


def _make_revert_all_event(conn_id, email='admin@test.com'):
    return {
        'body': json.dumps({'connectionId': conn_id}),
        'requestContext': {
            'authorizer': {
                'claims': {'email': email}
            }
        }
    }


# ---------------------------------------------------------------------------
# revert_all_handler tests
# ---------------------------------------------------------------------------

@pytest.fixture
def run_revert_all_jobs(monkeypatch):
    import revert
    monkeypatch.setattr('jobs.launch_async', inline_async(revert.revert_all_worker))


class TestRevertAllHandler:
    """Tests for POST /revert-all handler."""

    @patch('revert._revert_setting')
    @patch('revert.log_action')
    def test_revert_all_success(self, mock_audit, mock_revert_fn, aws_mock, run_revert_all_jobs):
        """Should revert all applied snapshots for a connection."""
        from revert import revert_all_handler

        _seed_demo_env(aws_mock)
        _seed_applied_snapshot(aws_mock, 'conn-1', 'iam-1', '111111111111',
                               {'existingScps': []})
        time.sleep(0.01)
        _seed_applied_snapshot(aws_mock, 'conn-1', 'storage-1', '222222222222',
                               {'accountBPA': None})

        event = _make_revert_all_event('conn-1')
        resp = revert_all_handler(event, None)

        job = queued_job(aws_mock, resp)
        body = job['result']
        assert body['reverted'] is True
        assert body['revertedCount'] == 2
        assert body['totalApplied'] == 2
        assert mock_revert_fn.call_count == 2

    def test_revert_all_requires_admin(self, aws_mock):
        """Should reject non-admin users."""
        from revert import revert_all_handler

        _seed_demo_env(aws_mock)

        event = _make_revert_all_event('conn-1', email='viewer@test.com')
        resp = revert_all_handler(event, None)

        assert resp['statusCode'] == 403
        assert 'Admin' in json.loads(resp['body'])['error']

    def test_revert_all_tenant_isolation(self, aws_mock):
        """Should not allow access to connections from other tenants."""
        from revert import revert_all_handler

        _seed_demo_env(aws_mock)

        event = _make_revert_all_event('conn-1', email='other@test.com')
        resp = revert_all_handler(event, None)

        assert resp['statusCode'] == 404

    def test_revert_all_no_snapshots(self, aws_mock):
        """Should return reverted=False when no applied snapshots exist."""
        from revert import revert_all_handler

        _seed_demo_env(aws_mock)

        event = _make_revert_all_event('conn-1')
        resp = revert_all_handler(event, None)

        assert resp['statusCode'] == 200
        body = json.loads(resp['body'])
        assert body['reverted'] is False

    def test_revert_all_missing_connection_id(self, aws_mock):
        """Should return 400 if connectionId is missing."""
        from revert import revert_all_handler

        _seed_demo_env(aws_mock)

        event = {
            'body': json.dumps({}),
            'requestContext': {
                'authorizer': {'claims': {'email': 'admin@test.com'}}
            }
        }
        resp = revert_all_handler(event, None)
        assert resp['statusCode'] == 400

    @patch('revert._revert_setting')
    @patch('revert.log_action')
    def test_revert_all_partial_failure(self, mock_audit, mock_revert_fn, aws_mock, run_revert_all_jobs):
        """Should continue reverting even if one snapshot fails."""
        from revert import revert_all_handler

        _seed_demo_env(aws_mock)
        _seed_applied_snapshot(aws_mock, 'conn-1', 'iam-1', '111111111111',
                               {'existingScps': []})
        time.sleep(0.01)
        _seed_applied_snapshot(aws_mock, 'conn-1', 'storage-1', '222222222222',
                               {'accountBPA': None})

        mock_revert_fn.side_effect = [None, Exception("AWS error")]

        event = _make_revert_all_event('conn-1')
        resp = revert_all_handler(event, None)

        job = queued_job(aws_mock, resp)
        body = job['result']
        assert body['revertedCount'] == 1
        assert body['totalApplied'] == 2

    @patch('revert._revert_setting')
    @patch('revert.log_action')
    def test_revert_all_marks_snapshots_reverted(self, mock_audit, mock_revert_fn, aws_mock, run_revert_all_jobs):
        """After revert-all, all snapshots should be marked as reverted in DynamoDB."""
        from revert import revert_all_handler
        from snapshot import list_snapshots

        _seed_demo_env(aws_mock)
        _seed_applied_snapshot(aws_mock, 'conn-1', 'iam-5', '111111111111',
                               {'passwordPolicy': None})

        event = _make_revert_all_event('conn-1')
        resp = revert_all_handler(event, None)

        queued_job(aws_mock, resp)

        snaps = list_snapshots('conn-1')
        assert all(s['status'] == 'reverted' for s in snaps)


# ---------------------------------------------------------------------------
# scheduled_revert tests
# ---------------------------------------------------------------------------

class TestScheduledRevert:

    @patch('scheduled_revert._rescan_connection')
    @patch('scheduled_revert._revert_connection')
    @patch('scheduled_revert._load_demo_connections')
    def test_nightly_revert_processes_demo_connections(self, mock_load, mock_revert, mock_rescan, aws_mock):
        """Should revert and rescan each demo connection."""
        from scheduled_revert import handler

        mock_load.return_value = [
            {'id': 'conn-1', 'name': 'Demo Org 1', 'isDemo': True},
            {'id': 'conn-2', 'name': 'Demo Org 2', 'isDemo': True},
        ]
        mock_revert.return_value = 3
        mock_rescan.return_value = 45

        result = handler({}, None)

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert len(body['results']) == 2
        assert mock_revert.call_count == 2
        assert mock_rescan.call_count == 2

    @patch('scheduled_revert._load_demo_connections')
    def test_nightly_revert_no_demo_connections(self, mock_load, aws_mock):
        """Should exit early when no demo connections exist."""
        from scheduled_revert import handler

        mock_load.return_value = []
        result = handler({}, None)

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert 'No demo connections' in body['message']

    @patch('scheduled_revert._rescan_connection')
    @patch('scheduled_revert._revert_connection')
    @patch('scheduled_revert._load_demo_connections')
    def test_nightly_revert_skips_rescan_when_nothing_reverted(self, mock_load, mock_revert, mock_rescan, aws_mock):
        """Should skip rescan if no snapshots were reverted."""
        from scheduled_revert import handler

        mock_load.return_value = [{'id': 'conn-1', 'name': 'Test', 'isDemo': True}]
        mock_revert.return_value = 0

        result = handler({}, None)

        assert result['statusCode'] == 200
        mock_rescan.assert_not_called()


# ---------------------------------------------------------------------------
# isDemo gate in connections.update()
# ---------------------------------------------------------------------------

class TestIsDemoGate:

    def test_isdemo_allowed_for_configured_email(self, aws_mock, monkeypatch):
        """An address in DEMO_ADMIN_EMAILS can set isDemo."""
        from connections import update

        monkeypatch.setenv('DEMO_ADMIN_EMAILS', 'Support@example.com, other@example.com')
        _seed_demo_env(aws_mock)

        event = {
            'pathParameters': {'id': 'conn-1'},
            'body': json.dumps({'name': 'Test', 'isDemo': True}),
            'requestContext': {
                'authorizer': {
                    'claims': {'email': 'support@example.com'}
                }
            }
        }
        resp = update(event, None)

        assert resp['statusCode'] == 200
        # Verify isDemo was persisted
        conn_table = aws_mock.Table('fleetmarshal-connections-test')
        item = conn_table.get_item(Key={'id': 'conn-1'}).get('Item')
        assert item['isDemo'] is True

    def test_isdemo_blocked_for_other_email(self, aws_mock):
        """Non-demo users should get 403 when trying to set isDemo."""
        from connections import update

        _seed_demo_env(aws_mock)

        event = {
            'pathParameters': {'id': 'conn-1'},
            'body': json.dumps({'name': 'Test', 'isDemo': True}),
            'requestContext': {
                'authorizer': {
                    'claims': {'email': 'admin@test.com'}
                }
            }
        }
        resp = update(event, None)

        assert resp['statusCode'] == 403
        assert 'demo admin' in json.loads(resp['body'])['error']

    def test_isdemo_blocked_when_allow_list_is_empty(self, aws_mock, monkeypatch):
        """The old hardcoded support address is not special when the list is empty."""
        from connections import update

        monkeypatch.delenv('DEMO_ADMIN_EMAILS', raising=False)
        _seed_demo_env(aws_mock)

        event = {
            'pathParameters': {'id': 'conn-1'},
            'body': json.dumps({'name': 'Test', 'isDemo': True}),
            'requestContext': {
                'authorizer': {
                    'claims': {'email': 'support@example.com'}
                }
            }
        }
        resp = update(event, None)
        assert resp['statusCode'] == 403
