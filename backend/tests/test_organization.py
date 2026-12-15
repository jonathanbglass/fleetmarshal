"""Tests for organization.py — DynamoDB get_item + Organizations API tree building."""
import json
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection


def _mock_org_tree(mock_assume, accounts=None):
    """Wire assume_role + Organizations paginators for a simple tree."""
    accounts = accounts or [
        {'Id': '111', 'Name': 'Account1', 'Email': 'a@b.com', 'Status': 'ACTIVE'}
    ]
    mock_session = MagicMock()
    mock_assume.return_value = mock_session
    mock_org = MagicMock()
    mock_session.client.side_effect = lambda name: (
        mock_org if name == 'organizations'
        else MagicMock(**{'get_caller_identity.return_value': {'Account': '999'}})
    )
    mock_org.list_roots.return_value = {
        'Roots': [{'Id': 'r-abc', 'Name': 'Root'}]
    }
    call_count = {'ou': 0}

    def make_ou_paginator():
        mock_p = MagicMock()
        if call_count['ou'] == 0:
            call_count['ou'] += 1
            mock_p.paginate.return_value = [
                {'OrganizationalUnits': [{'Id': 'ou-1', 'Name': 'Security'}]}
            ]
        else:
            mock_p.paginate.return_value = [{'OrganizationalUnits': []}]
        return mock_p

    def make_acc_paginator():
        mock_p = MagicMock()
        mock_p.paginate.return_value = [{'Accounts': accounts}]
        return mock_p

    def get_paginator(api):
        if api == 'list_organizational_units_for_parent':
            return make_ou_paginator()
        return make_acc_paginator()

    mock_org.get_paginator.side_effect = get_paginator
    return mock_org


class TestGetDetails:
    @mock_aws
    @patch('organization.assume_role')
    @patch('organization.check_reachability', return_value=True)
    def test_returns_org_tree(self, mock_reachability, mock_assume, aws_mock):
        """get_details should build and return the organization tree."""
        import organization

        organization.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)
        _mock_org_tree(mock_assume)

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = organization.get_details(event, None)
        assert result['statusCode'] == 200
        assert result['headers']['Access-Control-Allow-Origin'] == '*'

        body = json.loads(result['body'])
        assert 'structure' in body
        assert len(body['structure']) > 0
        assert body['structure'][0]['type'] == 'ROOT'
        # Interactive GET skips STS reachability by default (API GW timeout risk).
        mock_reachability.assert_not_called()
        account = body['structure'][0]['children'][0]['children'][0]
        assert account['type'] == 'ACCOUNT'
        assert 'reachable' not in account

    @mock_aws
    @patch('organization.assume_role')
    @patch('organization.check_reachability', return_value=True)
    def test_include_reachability_opt_in(self, mock_reachability, mock_assume, aws_mock):
        """?includeReachability=true runs STS checks on live fetch."""
        import organization

        organization.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)
        _mock_org_tree(mock_assume)

        event = make_api_event(
            path_params={'connectionId': 'conn-1'},
            query_params={'includeReachability': 'true'},
        )
        result = organization.get_details(event, None)
        assert result['statusCode'] == 200
        body = json.loads(result['body'])
        account = body['structure'][0]['children'][0]['children'][0]
        assert account['reachable'] is True
        mock_reachability.assert_called()

    @mock_aws
    def test_connection_not_found(self, aws_mock):
        """get_details should return 404 for missing connection."""
        import organization

        organization.dynamodb = aws_mock
        seed_user(aws_mock)

        event = make_api_event(path_params={'connectionId': 'no-such'})
        result = organization.get_details(event, None)
        assert result['statusCode'] == 404
        assert result['headers']['Access-Control-Allow-Origin'] == '*'
        assert json.loads(result['body'])['error'] == 'Connection not found'

    @mock_aws
    def test_unauthorized_tenant(self, aws_mock):
        """get_details should return 403 for wrong tenant."""
        import organization

        organization.dynamodb = aws_mock
        seed_user(aws_mock, tenant_id='t-attacker')
        seed_connection(aws_mock, tenant_id='t-victim')

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = organization.get_details(event, None)
        assert result['statusCode'] == 403
        assert result['headers']['Access-Control-Allow-Origin'] == '*'

    @mock_aws
    @patch('organization.assume_role')
    def test_assume_role_access_denied_is_actionable(self, mock_assume, aws_mock):
        """AssumeRole AccessDenied should not dump the raw STS ARN essay."""
        import organization
        from botocore.exceptions import ClientError

        organization.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)
        mock_assume.side_effect = ClientError(
            {
                'Error': {
                    'Code': 'AccessDenied',
                    'Message': (
                        'User: arn:aws:sts::111111111111:assumed-role/fleetmarshal-dev-'
                        'us-east-1-lambdaRole/fleetmarshal-dev-getOrganizationDetails '
                        'is not authorized to perform: sts:AssumeRole on resource: '
                        'arn:aws:iam::222222222222:role/FleetMarshalRole'
                    ),
                }
            },
            'AssumeRole',
        )

        event = make_api_event(path_params={'connectionId': 'conn-1'})
        result = organization.get_details(event, None)
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert 'could not assume the IAM role' in body['error']
        assert 'arn:aws:iam::123456789012:role/FleetMarshal' in body['error']
        assert 'External ID' in body['error']
        assert 'FleetMarshal-MgmtRole' in body['error']
        assert body['code'] == 'AccessDenied'
        assert 'sts:AssumeRole' in body['awsMessage']
        assert 'assumed-role/fleetmarshal-dev' not in body['error']

    @mock_aws
    @patch('organization.assume_role')
    def test_assume_role_access_denied_stringified(self, mock_assume, aws_mock):
        """Wrapped/stringified AssumeRole failures still get the friendly message."""
        import organization

        organization.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)
        mock_assume.side_effect = Exception(
            'An error occurred (AccessDenied) when calling the AssumeRole operation: '
            'User: arn:aws:sts::111111111111:assumed-role/fleetmarshal-dev-us-east-1-'
            'lambdaRole/x is not authorized to perform: sts:AssumeRole on resource: '
            'arn:aws:iam::222222222222:role/FleetMarshalRole'
        )

        result = organization.get_details(
            make_api_event(path_params={'connectionId': 'conn-1'}), None
        )
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert 'could not assume the IAM role' in body['error']
        assert 'External ID' in body['error']
        assert 'assumed-role/fleetmarshal-dev' not in body['error']

    @mock_aws
    @patch('organization.assume_role')
    def test_assume_role_missing_returns_404(self, mock_assume, aws_mock):
        import organization
        from botocore.exceptions import ClientError

        organization.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)
        mock_assume.side_effect = ClientError(
            {'Error': {'Code': 'NoSuchEntity', 'Message': 'Role not found'}},
            'AssumeRole',
        )

        result = organization.get_details(
            make_api_event(path_params={'connectionId': 'conn-1'}), None
        )
        assert result['statusCode'] == 404
        body = json.loads(result['body'])
        assert 'was not found' in body['error']
        assert body['code'] == 'NoSuchEntity'

    @mock_aws
    @patch('organization.assume_role')
    def test_org_api_access_denied_points_to_list_accounts_for_parent(
        self, mock_assume, aws_mock
    ):
        """Organizations AccessDenied after AssumeRole should guide CFN update."""
        import organization
        from botocore.exceptions import ClientError

        organization.dynamodb = aws_mock
        seed_user(aws_mock)
        seed_connection(aws_mock)

        mock_session = MagicMock()
        mock_assume.return_value = mock_session
        mock_org = MagicMock()
        mock_session.client.side_effect = lambda name: (
            mock_org if name == 'organizations'
            else MagicMock(**{'get_caller_identity.return_value': {'Account': '999'}})
        )
        mock_org.list_roots.side_effect = ClientError(
            {
                'Error': {
                    'Code': 'AccessDeniedException',
                    'Message': "You don't have permissions to access this resource.",
                }
            },
            'ListRoots',
        )

        result = organization.get_details(
            make_api_event(path_params={'connectionId': 'conn-1'}), None
        )
        assert result['statusCode'] == 403
        body = json.loads(result['body'])
        assert 'ListAccountsForParent' in body['error']
        assert 'FleetMarshal-MgmtRole' in body['error']
        assert "don't have permissions to access this resource" in body['awsMessage']
        assert 'Failed to fetch organization details:' not in body['error']


class TestCheckReachability:
    @patch('organization.chained_assume_role')
    def test_reachable_returns_true(self, mock_chained_assume):
        """check_reachability should return True if chained_assume_role succeeds."""
        from organization import check_reachability

        mock_chained_assume.return_value = MagicMock()
        result = check_reachability('123456789012', MagicMock())
        assert result is True
        mock_chained_assume.assert_called_once()

    @patch('organization.chained_assume_role')
    def test_unreachable_returns_false(self, mock_chained_assume):
        """check_reachability should return False if chained_assume_role fails."""
        from organization import check_reachability

        mock_chained_assume.side_effect = Exception("Access denied")
        result = check_reachability('123456789012', MagicMock())
        assert result is False
