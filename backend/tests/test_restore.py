"""
Tests for restore remediations (inventory restore + disconnect/trial hooks).
"""
import json
from unittest.mock import patch, MagicMock

import pytest

from tests.conftest import make_api_event, seed_connection, seed_user


@pytest.fixture
def inventory_mod(aws_mock, monkeypatch):
    monkeypatch.setenv('INVENTORY_TABLE', 'fleetmarshal-org-state-inventory-test')
    import inventory
    import importlib
    importlib.reload(inventory)
    return inventory


class TestRestoreRemediations:
    def test_restore_calls_revert_all_applied(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']

        with patch('revert.revert_all_applied', return_value={
            'reverted': True,
            'revertedCount': 2,
            'totalApplied': 2,
            'errors': [],
            'message': 'Restored 2/2',
            'reason': 'manual_restore',
        }) as mock_rev:
            result = inventory_mod.restore_remediations_for_connection(
                conn, user_email='admin@test.com', reason='manual_restore'
            )

        mock_rev.assert_called_once()
        assert result['scope'] == 'remediations'
        assert result['revertedCount'] == 2

    def test_restore_http_rejects_non_admin(self, inventory_mod, aws_mock):
        seed_user(aws_mock, email='viewer@test.com', role='Viewer')
        seed_connection(aws_mock, conn_id='conn-1')
        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            body={'scope': 'remediations'},
            email='viewer@test.com',
        )
        event['httpMethod'] = 'POST'
        event['path'] = '/inventory/conn-1/restore'
        event['resource'] = '/inventory/{connectionId}/restore'
        result = inventory_mod.restore_original(event, None)
        assert result['statusCode'] == 403

    def test_restore_http_rejects_unsupported_scope(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            body={'scope': 'policies'},
        )
        event['httpMethod'] = 'POST'
        event['path'] = '/inventory/conn-1/restore'
        with patch('jobs.maybe_accept', return_value=None):
            result = inventory_mod.restore_original(event, None)
        assert result['statusCode'] == 400
        assert 'remediations' in json.loads(result['body'])['error']

    def test_restore_http_admin_inline(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            body={'scope': 'remediations'},
        )
        event['httpMethod'] = 'POST'
        event['path'] = '/inventory/conn-1/restore'
        event['resource'] = '/inventory/{connectionId}/restore'

        with patch('jobs.maybe_accept', return_value=None):
            with patch.object(
                inventory_mod,
                'restore_remediations_for_connection',
                return_value={
                    'revertedCount': 1,
                    'totalApplied': 1,
                    'errors': [],
                    'message': 'ok',
                    'scope': 'remediations',
                },
            ):
                result = inventory_mod.restore_original(event, None)

        assert result['statusCode'] == 200
        assert json.loads(result['body'])['revertedCount'] == 1


class TestDisconnectRestoreFlag:
    def test_delete_runs_restore_before_cleanup(self, aws_mock, monkeypatch):
        monkeypatch.setenv('INVENTORY_TABLE', 'fleetmarshal-org-state-inventory-test')
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        import connections

        event = make_api_event(path_params={'id': 'conn-1'})
        event['httpMethod'] = 'DELETE'
        event['queryStringParameters'] = {'restoreRemediations': 'true'}

        order = []

        def fake_restore(conn, user_email='', reason=''):
            order.append('restore')
            return {'revertedCount': 1, 'totalApplied': 1, 'errors': []}

        with patch('inventory.restore_remediations_for_connection', side_effect=fake_restore):
            with patch.object(connections, 'assume_role') as mock_assume:
                result = connections.delete(event, None)

        assert result['statusCode'] in (200, 204)
        assert order == ['restore']
        mock_assume.assert_not_called()  # no CFN cleanup requested
        assert 'Item' not in aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})

    def test_delete_aborts_when_restore_errors(self, aws_mock, monkeypatch):
        monkeypatch.setenv('INVENTORY_TABLE', 'fleetmarshal-org-state-inventory-test')
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        import connections

        event = make_api_event(path_params={'id': 'conn-1'})
        event['queryStringParameters'] = {'restoreRemediations': 'true'}

        with patch(
            'inventory.restore_remediations_for_connection',
            return_value={'revertedCount': 0, 'totalApplied': 1, 'errors': ['boom']},
        ):
            result = connections.delete(event, None)

        assert result['statusCode'] == 502
        assert 'Item' in aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})


class TestTrialRestoreHook:
    def test_trial_expiry_calls_restore(self, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        tenants = aws_mock.Table('fleetmarshal-tenants-test')
        tenants.put_item(Item={
            'tenantId': 't-123',
            'tier': 'free_trial',
            'trialEndsAt': 1,
            'businessName': 'Test',
        })

        import offboarding
        with patch.object(offboarding, '_send_trial_expired_email'):
            with patch.object(offboarding, '_restore_tenant_remediations') as mock_restore:
                offboarding.check_trial_expirations({}, None)

        mock_restore.assert_called_once_with('t-123', reason='trial_expired')
        updated = tenants.get_item(Key={'tenantId': 't-123'})['Item']
        assert updated['tier'] == 'disabled'
