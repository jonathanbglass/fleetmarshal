"""Tests for connections.py — CRUD operations + connection validation."""
import json
import pytest
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection


class TestGetAll:
    @mock_aws
    def test_returns_connections_for_tenant(self, aws_mock):
        """get_all should return only connections belonging to the user's tenant."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock)
        seed_connection(aws_mock, conn_id='c1', tenant_id='t-123', name='Org A',
                        cachedOrgTree={'structure': [{'id': 'r-1'}]},
                        cachedAssetSummary={'available': True})
        seed_connection(aws_mock, conn_id='c2', tenant_id='t-other', name='Org B')

        event = make_api_event()
        result = connections.get_all(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert len(body) == 1
        assert body[0]['name'] == 'Org A'
        assert 'cachedOrgTree' not in body[0]
        assert result['headers']['ETag']

        event['headers'] = {'If-None-Match': result['headers']['ETag']}
        again = connections.get_all(event, None)
        assert again['statusCode'] == 304


class TestCreate:
    @mock_aws
    @patch('connections._validate_connection')
    def test_creates_connection(self, mock_validate, aws_mock):
        """create should insert a new connection into DynamoDB."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock)
        mock_validate.return_value = ('o-test123', True)

        event = make_api_event(body={
            'name': 'New Org',
            'roleArn': 'arn:aws:iam::123456789012:role/FleetMarshal',
            'externalId': 'ext-abc',
        })

        result = connections.create(event, None)
        assert result['statusCode'] == 201

        body = json.loads(result['body'])
        assert body['name'] == 'New Org'
        assert body['orgId'] == 'o-test123'

    @mock_aws
    def test_create_rejects_non_admin(self, aws_mock):
        """create should return 403 for non-Admin users."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock, role='Member')

        event = make_api_event(body={
            'name': 'Org', 'roleArn': 'arn:...', 'externalId': 'x'
        })
        result = connections.create(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_create_rejects_missing_fields(self, aws_mock):
        """create should return 400 if required fields are missing."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock)

        event = make_api_event(body={'name': 'Org'})
        result = connections.create(event, None)
        assert result['statusCode'] == 400


class TestUpdate:
    @mock_aws
    @patch('connections._validate_connection')
    def test_updates_connection(self, mock_validate, aws_mock):
        """update should modify an existing connection."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock)
        seed_connection(aws_mock)
        mock_validate.return_value = ('o-new', False)

        event = make_api_event(
            body={'name': 'Updated Org', 'roleArn': 'arn:aws:iam::999:role/New'},
            path_params={'id': 'conn-1'}
        )
        result = connections.update(event, None)
        assert result['statusCode'] == 200

        body = json.loads(result['body'])
        assert body['name'] == 'Updated Org'

    @mock_aws
    def test_update_not_found(self, aws_mock):
        """update should return 404 for non-existent connection."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock)

        event = make_api_event(
            body={'name': 'X'},
            path_params={'id': 'no-such-conn'}
        )
        result = connections.update(event, None)
        assert result['statusCode'] == 404


class TestDelete:
    @mock_aws
    def test_deletes_connection(self, aws_mock):
        """delete should remove the connection from DynamoDB."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock)
        seed_connection(aws_mock)

        event = make_api_event(path_params={'id': 'conn-1'})
        result = connections.delete(event, None)
        assert result['statusCode'] == 204

        # Verify it's gone
        item = aws_mock.Table('fleetmarshal-connections-test').get_item(
            Key={'id': 'conn-1'}
        ).get('Item')
        assert item is None

    @mock_aws
    def test_delete_rejects_non_admin(self, aws_mock):
        """delete should return 403 for non-Admin users."""
        import connections

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')

        seed_user(aws_mock, role='ReadOnly')
        seed_connection(aws_mock)

        event = make_api_event(path_params={'id': 'conn-1'})
        result = connections.delete(event, None)
        assert result['statusCode'] == 403

    @mock_aws
    def test_delete_missing_returns_json_404(self, aws_mock):
        """delete should return JSON 404 so the UI can show a real message."""
        import connections
        import json

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_user(aws_mock)

        event = make_api_event(path_params={'id': 'missing'})
        result = connections.delete(event, None)
        assert result['statusCode'] == 404
        assert json.loads(result['body'])['error'] == 'Connection not found'



    @mock_aws
    @patch('connections.assume_role')
    def test_delete_with_aws_cleanup_scope(self, mock_assume, aws_mock):
        """delete with cleanup flags should invoke CFN cleanup then remove the connection."""
        import connections
        from botocore.exceptions import ClientError

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_user(aws_mock)
        seed_connection(aws_mock)

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_cfn = MagicMock()
        mock_session.client.return_value = mock_cfn
        mock_cfn.get_paginator.side_effect = lambda name: MagicMock(**{
            'paginate.return_value': (
                [{'Summaries': [{'StackSetName': 'FleetMarshal-Member-Roles'}]}]
                if name == 'list_stack_sets'
                else [{'Summaries': [{'Account': '111111111111', 'Region': 'us-east-1'}]}]
            )
        })
        mock_cfn.describe_stack_set.return_value = {
            'StackSet': {'PermissionModel': 'SELF_MANAGED'}
        }
        mock_cfn.delete_stack_instances.return_value = {'OperationId': 'op-1'}
        mock_cfn.delete_stack_set.side_effect = ClientError(
            {'Error': {'Code': 'OperationInProgressException', 'Message': 'still deleting'}},
            'DeleteStackSet',
        )
        mock_cfn.delete_stack.return_value = {}

        event = make_api_event(
            path_params={'id': 'conn-1'},
            query_params={
                'deleteMemberRoles': 'true',
                'deleteBaseline': 'true',
                'deleteMgmtStack': 'true',
            },
        )
        result = connections.delete(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['deleted'] is True
        assert body['cleanup']['mgmtStack']['status'] == 'delete_started'
        mock_cfn.delete_stack_instances.assert_called()
        mock_cfn.delete_stack.assert_called()
        # Connection removed
        item = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'}).get('Item')
        assert item is None

    @mock_aws
    @patch('connections.assume_role')
    def test_delete_keeps_connection_when_cleanup_errors(self, mock_assume, aws_mock):
        """AWS cleanup errors should keep the connection so Admin can retry."""
        import connections
        from botocore.exceptions import ClientError

        connections.dynamodb = aws_mock
        connections.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_user(aws_mock)
        seed_connection(aws_mock)

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_cfn = MagicMock()
        mock_session.client.return_value = mock_cfn
        mock_cfn.get_paginator.side_effect = ClientError(
            {'Error': {'Code': 'AccessDenied', 'Message': 'no cfn perms'}},
            'ListStackSets',
        )

        event = make_api_event(
            path_params={'id': 'conn-1'},
            query_params={'deleteBaseline': 'true'},
        )
        result = connections.delete(event, None)
        assert result['statusCode'] == 502
        body = json.loads(result['body'])
        assert 'NOT removed' in body['error'] or 'was NOT removed' in body['error']
        item = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'}).get('Item')
        assert item is not None

class TestValidateConnection:
    @mock_aws
    def test_validate_connection_calls_sts_and_org(self):
        """_validate_connection should assume role and describe organization."""
        from connections import _validate_connection
        from unittest.mock import patch

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_session.client.return_value = mock_org
        mock_org.describe_organization.return_value = {
            'Organization': {'Id': 'o-test'}
        }

        # Mock IAM list_roles for Control Tower detection
        mock_iam = MagicMock()
        mock_iam.list_roles.return_value = {
            'Roles': [{'RoleName': 'AWSControlTowerExecution'}]
        }

        def client_factory(service):
            if service == 'organizations':
                return mock_org
            elif service == 'iam':
                return mock_iam
            return MagicMock()

        mock_session.client.side_effect = client_factory

        with patch('connections.assume_role', return_value=mock_session):
            org_id, is_ct = _validate_connection(
                'arn:aws:iam::123:role/R', 'ext-1'
            )

        assert org_id == 'o-test'
        assert is_ct is True

    def test_standalone_account_connects_without_an_organization(self):
        """DescribeOrganization AWSOrganizationsNotInUseException is a single-account connection."""
        from botocore.exceptions import ClientError
        from connections import _validate_connection

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_sts = MagicMock()

        def client_factory(service):
            if service == 'organizations':
                return mock_org
            if service == 'sts':
                return mock_sts
            return MagicMock()

        mock_session.client.side_effect = client_factory
        mock_org.describe_organization.side_effect = ClientError(
            {'Error': {'Code': 'AWSOrganizationsNotInUseException', 'Message': 'not in an org'}},
            'DescribeOrganization',
        )
        mock_sts.get_caller_identity.return_value = {'Account': '123456789012'}

        with patch('connections.assume_role', return_value=mock_session):
            org_id, is_ct = _validate_connection(
                'arn:aws:iam::123456789012:role/FleetMarshalRole', 'ext-1'
            )

        assert org_id == 'standalone-123456789012'
        assert is_ct is False

    def test_organizations_access_denied_still_fails_validation(self):
        from botocore.exceptions import ClientError
        from connections import _validate_connection

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_session.client.return_value = mock_org
        mock_org.describe_organization.side_effect = ClientError(
            {'Error': {'Code': 'AccessDeniedException', 'Message': 'denied'}},
            'DescribeOrganization',
        )

        with patch('connections.assume_role', return_value=mock_session):
            with pytest.raises(ClientError):
                _validate_connection('arn:aws:iam::123456789012:role/FleetMarshalRole', 'ext-1')


class TestUpdateMgmtStack:
    @mock_aws
    @patch('connections.assume_role')
    def test_update_mgmt_stack_starts_update(self, mock_assume, aws_mock):
        import connections

        connections.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_cfn = MagicMock()
        mock_session.client.return_value = mock_cfn
        mock_cfn.describe_stacks.return_value = {
            'Stacks': [{
                'StackId': 'arn:aws:cloudformation:us-east-1:123:stack/FleetMarshal-MgmtRole/abc',
                'StackStatus': 'CREATE_COMPLETE',
                'Parameters': [
                    {'ParameterKey': 'FleetMarshalAccountId', 'ParameterValue': '111'},
                    {'ParameterKey': 'ExternalId', 'ParameterValue': 'ext'},
                    {'ParameterKey': 'EnableAdoption', 'ParameterValue': 'false'},
                ],
            }]
        }
        mock_cfn.update_stack.return_value = {
            'StackId': 'arn:aws:cloudformation:us-east-1:123:stack/FleetMarshal-MgmtRole/abc'
        }

        event = make_api_event(path_params={'id': 'conn-1'}, body={})
        # Simulate API Gateway resource path for dispatcher
        event['httpMethod'] = 'POST'
        event['path'] = '/connections/conn-1/update-stack'
        event['resource'] = '/connections/{id}/update-stack'
        result = connections.connection_http(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['updated'] is True
        assert body['stackName'] == 'FleetMarshal-MgmtRole'
        mock_cfn.update_stack.assert_called_once()
        kwargs = mock_cfn.update_stack.call_args.kwargs
        assert kwargs['TemplateURL']
        assert 'CAPABILITY_NAMED_IAM' in kwargs['Capabilities']

    @mock_aws
    @patch('connections.assume_role')
    def test_update_mgmt_stack_already_current(self, mock_assume, aws_mock):
        import connections
        from botocore.exceptions import ClientError

        connections.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_cfn = MagicMock()
        mock_session.client.return_value = mock_cfn
        mock_cfn.describe_stacks.return_value = {
            'Stacks': [{
                'StackId': 'arn:aws:cloudformation:us-east-1:123:stack/FleetMarshal-MgmtRole/abc',
                'StackStatus': 'UPDATE_COMPLETE',
                'Parameters': [{'ParameterKey': 'ExternalId', 'ParameterValue': 'ext'}],
            }]
        }
        mock_cfn.update_stack.side_effect = ClientError(
            {'Error': {'Code': 'ValidationError', 'Message': 'No updates are to be performed.'}},
            'UpdateStack',
        )

        event = make_api_event(path_params={'id': 'conn-1'}, body={})
        event['httpMethod'] = 'POST'
        event['path'] = '/connections/conn-1/update-stack'
        result = connections.update_mgmt_stack(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        assert body['updated'] is False

    @mock_aws
    @patch('connections.assume_role')
    def test_update_mgmt_stack_access_denied_is_actionable(self, mock_assume, aws_mock):
        import connections
        from botocore.exceptions import ClientError

        connections.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_cfn = MagicMock()
        mock_session.client.return_value = mock_cfn
        mock_cfn.describe_stacks.return_value = {
            'Stacks': [{
                'StackId': 'arn:aws:cloudformation:us-east-1:123:stack/FleetMarshal-MgmtRole/abc',
                'StackStatus': 'CREATE_COMPLETE',
                'Parameters': [],
            }]
        }
        mock_cfn.update_stack.side_effect = ClientError(
            {'Error': {'Code': 'AccessDenied', 'Message': 'User is not authorized to perform: cloudformation:UpdateStack'}},
            'UpdateStack',
        )

        event = make_api_event(path_params={'id': 'conn-1'}, body={})
        result = connections.update_mgmt_stack(event, None)
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert body['code'] == 'UpdateStackAccessDenied'
        assert 'console' in body['error'].lower()

    @mock_aws
    def test_update_mgmt_stack_rejects_non_admin(self, aws_mock):
        import connections

        connections.dynamodb = aws_mock
        seed_user(aws_mock, role='ReadOnly')
        seed_connection(aws_mock)

        event = make_api_event(path_params={'id': 'conn-1'}, body={})
        result = connections.update_mgmt_stack(event, None)
        assert result['statusCode'] == 403
