"""Tests for adoption.py HTTP handlers."""
import json
from unittest.mock import MagicMock, patch
from botocore.exceptions import ClientError
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection


def _snapshots():
    leave = {
        'id': 'p-leave', 'name': 'DenyLeave', 'type': 'SERVICE_CONTROL_POLICY',
        'awsManaged': False,
        'content': {'Version': '2012-10-17', 'Statement': [
            {'Effect': 'Deny', 'Action': 'organizations:LeaveOrganization', 'Resource': '*'}
        ]},
    }
    source = {
        'organizationId': 'r-src',
        'managementAccountId': '999999999999',
        'structure': [{
            'id': 'r-src', 'name': 'Root', 'type': 'ROOT', 'children': [
                {'id': 'ou-w', 'name': 'Workloads', 'type': 'OU', 'children': [
                    {'id': '111111111111', 'name': 'App', 'type': 'ACCOUNT', 'reachable': True},
                ]},
                {'id': '999999999999', 'name': 'Mgmt', 'type': 'ACCOUNT', 'reachable': True},
            ],
        }],
        'policies': [leave],
        'attachments': [{'targetId': 'r-src', 'policyId': 'p-leave', 'policyType': 'SERVICE_CONTROL_POLICY'}],
    }
    master = {
        'organizationId': 'r-mst',
        'managementAccountId': '888888888888',
        'structure': [{
            'id': 'r-mst', 'name': 'Root', 'type': 'ROOT', 'children': [
                {'id': '888888888888', 'name': 'Master Mgmt', 'type': 'ACCOUNT', 'reachable': True},
            ],
        }],
        'policies': [],
        'attachments': [],
    }
    return master, source


class TestAdoptionPlans:
    @mock_aws
    @patch('adoption._discover_connection')
    def test_create_plan_discovers_and_blocks_on_leave_deny(self, mock_disc, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='master-1', name='Master')
        seed_connection(aws_mock, conn_id='source-1', name='Source')
        master_snap, source_snap = _snapshots()
        mock_disc.side_effect = lambda conn: master_snap if conn['id'] == 'master-1' else source_snap

        event = make_api_event(body={'masterConnectionId': 'master-1', 'sourceConnectionId': 'source-1'})
        result = adoption.create_plan(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['status'] == 'blocked'
        assert body['findingsSummary']['blocker'] >= 1
        assert any(f['code'] == 'LEAVE_DENIED' for f in body['findings'])
        assert any(f['code'] == 'MGMT_ACCOUNT' for f in body['findings'])

    @mock_aws
    def test_create_plan_rejects_non_admin(self, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock, role='Viewer')
        event = make_api_event(body={'masterConnectionId': 'a', 'sourceConnectionId': 'b'})
        result = adoption.create_plan(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_create_plan_requires_two_connections(self, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock)
        event = make_api_event(body={'masterConnectionId': 'only'})
        result = adoption.create_plan(event, None)
        assert result['statusCode'] == 400

    @mock_aws
    @patch('adoption._discover_connection')
    def test_prepare_blocked_when_findings_exist(self, mock_disc, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='master-1')
        seed_connection(aws_mock, conn_id='source-1')
        master_snap, source_snap = _snapshots()
        mock_disc.side_effect = lambda conn: master_snap if conn['id'] == 'master-1' else source_snap
        created = json.loads(adoption.create_plan(make_api_event(body={
            'masterConnectionId': 'master-1', 'sourceConnectionId': 'source-1',
        }), None)['body'])
        result = adoption.prepare(make_api_event(path_params={'planId': created['planId']}), None)
        assert result['statusCode'] == 409

    @mock_aws
    @patch('adoption._discover_connection')
    def test_update_scope_and_list(self, mock_disc, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='master-1', name='Master')
        seed_connection(aws_mock, conn_id='source-1', name='Source')
        # No leave deny so plan is ready
        master_snap, source_snap = _snapshots()
        source_snap['policies'] = []
        source_snap['attachments'] = []
        mock_disc.side_effect = lambda conn: master_snap if conn['id'] == 'master-1' else source_snap

        created = json.loads(adoption.create_plan(make_api_event(body={
            'masterConnectionId': 'master-1', 'sourceConnectionId': 'source-1',
        }), None)['body'])
        assert created['status'] == 'ready'

        updated = json.loads(adoption.update_plan(make_api_event(
            path_params={'planId': created['planId']},
            body={'scope': {'type': 'accounts', 'accountIds': ['111111111111']}, 'mode': 'quarantine'},
        ), None)['body'])
        assert updated['scope']['accountIds'] == ['111111111111']

        listed = json.loads(adoption.list_plans(make_api_event(), None)['body'])
        assert len(listed) == 1
        assert 'sourceSnapshot' not in listed[0]

        findings = json.loads(adoption.get_findings(make_api_event(
            path_params={'planId': created['planId']},
        ), None)['body'])
        assert findings['heuristic'] is True


class TestIacAndOu:
    @mock_aws
    @patch('adoption._discover_connection')
    def test_export_iac_returns_terraform(self, mock_disc, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='master-1', name='Master', **{'orgId': 'o-abc'})
        master_snap, _ = _snapshots()
        mock_disc.return_value = master_snap
        result = adoption.export_iac(make_api_event(path_params={'connectionId': 'master-1'}, body={}), None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert 'aws_organizations_organizational_unit' in body['terraform'] or 'data "aws_organizations_organization"' in body['terraform']
        assert body['committed'] is False

    @mock_aws
    def test_mutate_ou_rejects_bad_action(self, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='master-1')
        result = adoption.mutate_ou(make_api_event(
            path_params={'connectionId': 'master-1'},
            body={'action': 'explode'},
        ), None)
        assert result['statusCode'] == 400


def _access_denied(op='CreateOrganizationalUnit'):
    return ClientError(
        {'Error': {'Code': 'AccessDeniedException',
                   'Message': "You don't have permissions to access this resource."}},
        op,
    )


class TestAdoptionIam:
    def test_probe_false_on_access_denied(self):
        import adoption
        session = MagicMock()
        session.client.return_value.list_parents.side_effect = _access_denied('ListParents')
        assert adoption._probe_adoption_iam(session, '111111111111') is False

    def test_probe_true_when_list_parents_works(self):
        import adoption
        session = MagicMock()
        session.client.return_value.list_parents.return_value = {'Parents': [{'Id': 'r-1'}]}
        assert adoption._probe_adoption_iam(session, '111111111111') is True

    @mock_aws
    @patch('adoption._org_session')
    @patch('adoption._discover_connection')
    def test_prepare_maps_access_denied(self, mock_disc, mock_session, aws_mock):
        import adoption
        adoption.dynamodb = aws_mock
        adoption.IS_OFFLINE = ''
        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='master-1')
        seed_connection(aws_mock, conn_id='source-1')
        master_snap, source_snap = _snapshots()
        source_snap['policies'] = []
        source_snap['attachments'] = []
        mock_disc.side_effect = lambda conn: master_snap if conn['id'] == 'master-1' else source_snap
        created = json.loads(adoption.create_plan(make_api_event(body={
            'masterConnectionId': 'master-1', 'sourceConnectionId': 'source-1',
        }), None)['body'])
        assert created['status'] == 'ready'

        org = MagicMock()
        org.create_organizational_unit.side_effect = _access_denied()
        mock_session.return_value.client.return_value = org

        result = adoption.prepare(make_api_event(path_params={'planId': created['planId']}), None)
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert 'EnableAdoption' in body['error']
        assert body['code'] == 'AccessDeniedException'
