"""
Tests for original-state inventory capture and APIs.
"""
import json
from unittest.mock import patch

import pytest
from botocore.exceptions import ClientError

from tests.conftest import make_api_event, seed_connection, seed_user


@pytest.fixture
def inventory_mod(aws_mock, monkeypatch):
    monkeypatch.setenv('INVENTORY_TABLE', 'fleetmarshal-org-state-inventory-test')
    import inventory
    return inventory


def _fake_snapshot(conn):
    return {
        'organizationId': 'r-root',
        'awsOrgId': 'o-abc123',
        'managementAccountId': '111111111111',
        'structure': [
            {
                'id': 'r-root',
                'name': 'Root',
                'type': 'ROOT',
                'children': [
                    {
                        'id': '222222222222',
                        'name': 'Member',
                        'email': 'm@example.com',
                        'status': 'ACTIVE',
                        'type': 'ACCOUNT',
                    }
                ],
            }
        ],
        'policies': [{'id': 'p-1', 'name': 'FullAWSAccess', 'type': 'SERVICE_CONTROL_POLICY', 'awsManaged': True}],
        'attachments': [{'targetId': 'r-root', 'targetType': 'ROOT', 'policyId': 'p-1', 'policyType': 'SERVICE_CONTROL_POLICY'}],
        'capturedAt': 1700000000,
        'connectionId': conn.get('id'),
        'adoptionIamEnabled': True,
    }


class TestCaptureOriginalState:
    def test_first_capture_writes_item_and_connection_pointer(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']

        with patch.object(inventory_mod, '_discover_snapshot', return_value=_fake_snapshot(conn)):
            result = inventory_mod.capture_original_state(
                conn,
                source='first_scan',
                control_states=[{'settingId': 'storage-1', 'status': 'Compliant', 'compliant': True, 'findings': []}],
            )

        assert result['alreadyCaptured'] is False
        assert result['sk'].startswith('ORIGINAL#')
        assert result['summary']['accountCount'] == 1
        assert result['summary']['policyCount'] == 1
        assert result['summary']['controlCount'] == 1

        item = aws_mock.Table('fleetmarshal-org-state-inventory-test').get_item(
            Key={'connectionId': 'conn-1', 'sk': result['sk']}
        )['Item']
        assert item['itemType'] == 'ORIGINAL'
        assert item['source'] == 'first_scan'
        assert len(item['policies']) == 1

        updated = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']
        assert updated['originalStateSk'] == result['sk']
        assert updated['originalStateCapturedAt'] == result['capturedAt']

    def test_second_capture_is_noop_without_rebaseline(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']

        with patch.object(inventory_mod, '_discover_snapshot', return_value=_fake_snapshot(conn)) as mock_disc:
            first = inventory_mod.capture_original_state(conn, source='first_scan')
            second = inventory_mod.capture_original_state(conn, source='manual')

        assert first['alreadyCaptured'] is False
        assert second['alreadyCaptured'] is True
        assert second['sk'] == first['sk']
        assert mock_disc.call_count == 1

    def test_rebaseline_writes_new_original(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']

        clock = {'t': 1700000000}

        def tick():
            clock['t'] += 1
            return clock['t']

        with patch.object(inventory_mod, '_discover_snapshot', return_value=_fake_snapshot(conn)):
            with patch.object(inventory_mod.time, 'time', side_effect=tick):
                first = inventory_mod.capture_original_state(conn, source='first_scan')
                second = inventory_mod.capture_original_state(
                    conn, source='rebaseline', force_rebaseline=True
                )

        assert second['alreadyCaptured'] is False
        assert second['sk'] != first['sk']
        updated = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']
        assert updated['originalStateSk'] == second['sk']


class TestCaptureIfMissing:
    def test_skips_when_already_captured(self, inventory_mod, aws_mock):
        seed_connection(aws_mock, conn_id='conn-1')
        table = aws_mock.Table('fleetmarshal-connections-test')
        table.update_item(
            Key={'id': 'conn-1'},
            UpdateExpression='SET originalStateCapturedAt = :t, originalStateSk = :sk',
            ExpressionAttributeValues={':t': 1, ':sk': 'ORIGINAL#1'},
        )
        conn = table.get_item(Key={'id': 'conn-1'})['Item']
        with patch.object(inventory_mod, 'capture_original_state') as mock_cap:
            assert inventory_mod.capture_if_missing(conn) is None
            mock_cap.assert_not_called()


class TestInventoryHttp:
    def test_get_returns_summary(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']
        with patch.object(inventory_mod, '_discover_snapshot', return_value=_fake_snapshot(conn)):
            captured = inventory_mod.capture_original_state(conn, source='manual')

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        event['httpMethod'] = 'GET'
        event['path'] = '/inventory/conn-1'
        result = inventory_mod.get_inventory(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['sk'] == captured['sk']
        assert 'structure' not in body
        assert body['summary']['policyCount'] == 1

    def test_get_full_includes_structure(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']
        with patch.object(inventory_mod, '_discover_snapshot', return_value=_fake_snapshot(conn)):
            inventory_mod.capture_original_state(conn, source='manual')

        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            query_params={'full': 'true'},
        )
        event['httpMethod'] = 'GET'
        result = inventory_mod.get_inventory(event, None)
        body = json.loads(result['body'])
        assert body['structure'][0]['type'] == 'ROOT'
        assert len(body['policies']) == 1

    def test_get_404_when_missing(self, inventory_mod, aws_mock):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        event = make_api_event(path_params={'connectionId': 'conn-1'})
        event['httpMethod'] = 'GET'
        result = inventory_mod.get_inventory(event, None)
        assert result['statusCode'] == 404

    def test_capture_rejects_non_admin(self, inventory_mod, aws_mock):
        seed_user(aws_mock, email='viewer@test.com', role='Viewer')
        seed_connection(aws_mock, conn_id='conn-1')
        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            body={},
            email='viewer@test.com',
        )
        event['httpMethod'] = 'POST'
        event['path'] = '/inventory/conn-1/capture'
        event['resource'] = '/inventory/{connectionId}/capture'
        result = inventory_mod.capture_inventory(event, None)
        assert result['statusCode'] == 403

    def test_capture_admin_inline(self, inventory_mod, aws_mock, monkeypatch):
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='conn-1')
        monkeypatch.setenv('IS_OFFLINE', 'true')
        # Force inline path (maybe_accept returns None when offline / sync)
        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            body={},
        )
        event['httpMethod'] = 'POST'
        event['path'] = '/inventory/conn-1/capture'
        event['resource'] = '/inventory/{connectionId}/capture'

        conn = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']
        with patch.object(inventory_mod, '_discover_snapshot', return_value=_fake_snapshot(conn)):
            with patch('jobs.maybe_accept', return_value=None):
                result = inventory_mod.capture_inventory(event, None)

        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['alreadyCaptured'] is False
        assert body['sk'].startswith('ORIGINAL#')


class TestControlStatesFromScan:
    def test_maps_scan_rows(self, inventory_mod):
        states = inventory_mod.control_states_from_scan_results([
            {'id': 'storage-1', 'status': 'Compliant', 'findings': [], 'totalAccounts': 2},
            {'id': 'iam-1', 'status': 'Non-Compliant', 'findings': ['bad'], 'reachableAccounts': 1},
        ])
        assert states[0]['compliant'] is True
        assert states[1]['compliant'] is False
        assert states[1]['findings'] == ['bad']
