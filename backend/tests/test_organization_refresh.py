"""Tests for organization.get_details cache vs refresh."""
import json
from unittest.mock import patch, MagicMock
from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection


@mock_aws
@patch('organization.assume_role')
@patch('organization.check_reachability', return_value=True)
def test_refresh_bypasses_cache(mock_reach, mock_assume, aws_mock):
    import organization
    organization.dynamodb = aws_mock
    seed_user(aws_mock)
    ddb = aws_mock
    seed_connection(aws_mock)
    ddb.Table('fleetmarshal-connections-test').update_item(
        Key={'id': 'conn-1'},
        UpdateExpression='SET cachedOrgTree = :t, cachedOrgTreeAt = :ts',
        ExpressionAttributeValues={
            ':t': {'organizationId': 'r-cached', 'structure': [{'id': 'r-cached', 'name': 'Cached', 'type': 'ROOT', 'children': []}]},
            ':ts': 1,
        },
    )

    event = make_api_event(path_params={'connectionId': 'conn-1'})
    cached = organization.get_details(event, None)
    body = json.loads(cached['body'])
    assert body['organizationId'] == 'r-cached'
    mock_assume.assert_not_called()
    assert cached['headers']['ETag']

    event['headers'] = {'If-None-Match': cached['headers']['ETag']}
    not_modified = organization.get_details(event, None)
    assert not_modified['statusCode'] == 304
    assert not_modified['body'] == ''

    mock_session = MagicMock()
    mock_assume.return_value = mock_session
    mock_org = MagicMock()
    mock_session.client.side_effect = lambda name: mock_org if name == 'organizations' else MagicMock(**{'get_caller_identity.return_value': {'Account': '111'}})
    mock_org.list_roots.return_value = {'Roots': [{'Id': 'r-live', 'Name': 'Live'}]}

    def get_paginator(api):
        mock_p = MagicMock()
        mock_p.paginate.return_value = [{'OrganizationalUnits': []}] if 'organizational' in api else [{'Accounts': []}]
        return mock_p
    mock_org.get_paginator.side_effect = get_paginator

    refresh_event = make_api_event(path_params={'connectionId': 'conn-1'}, query_params={'refresh': 'true'})
    live = organization.get_details(refresh_event, None)
    live_body = json.loads(live['body'])
    assert live_body['structure'][0]['id'] == 'r-live'
    mock_assume.assert_called()
    # Refresh still skips reachability unless includeReachability is set
    mock_reach.assert_not_called()


@mock_aws
@patch('organization.assume_role')
@patch('organization.check_reachability', return_value=True)
def test_build_and_cache_includes_reachability(mock_reach, mock_assume, aws_mock):
    """Scan-path cache builder still stamps reachable flags."""
    import organization
    organization.dynamodb = aws_mock
    seed_connection(aws_mock)

    mock_session = MagicMock()
    mock_org = MagicMock()
    mock_session.client.side_effect = lambda name: (
        mock_org if name == 'organizations'
        else MagicMock(**{'get_caller_identity.return_value': {'Account': '999'}})
    )
    mock_org.list_roots.return_value = {'Roots': [{'Id': 'r-1', 'Name': 'Root'}]}

    def get_paginator(api):
        mock_p = MagicMock()
        if 'organizational' in api:
            mock_p.paginate.return_value = [{'OrganizationalUnits': []}]
        else:
            mock_p.paginate.return_value = [{
                'Accounts': [{'Id': '111', 'Name': 'A', 'Email': 'a@b.com', 'Status': 'ACTIVE'}]
            }]
        return mock_p
    mock_org.get_paginator.side_effect = get_paginator

    organization.build_and_cache_org_tree('conn-1', mock_session)
    mock_reach.assert_called()
    item = aws_mock.Table('fleetmarshal-connections-test').get_item(Key={'id': 'conn-1'})['Item']
    account = item['cachedOrgTree']['structure'][0]['children'][0]
    assert account['reachable'] is True
