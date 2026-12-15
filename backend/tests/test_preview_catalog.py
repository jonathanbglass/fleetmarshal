"""Coverage: every approved setting has a Preview (and catalog) handler."""
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from moto import mock_aws

from common.preview_catalog import all_preview_setting_ids, build_preview
from tests.conftest import make_api_event, seed_user, seed_connection, inline_async, queued_job

SETTINGS_PATH = Path(__file__).resolve().parents[1] / 'data' / 'settings.json'


def _setting_ids():
    return {s['id'] for s in json.loads(SETTINGS_PATH.read_text())}


def test_every_approved_setting_is_in_the_preview_catalog():
    catalog = all_preview_setting_ids()
    missing = sorted(_setting_ids() - catalog)
    extra = sorted(catalog - _setting_ids())
    assert missing == [], f'Preview catalog missing settings: {missing}'
    assert extra == [], f'Preview catalog has unknown ids: {extra}'


def test_dry_run_preview_bedrock1_not_generic_fallback():
    import remediation

    conn = {'id': 'conn-1', 'roleArn': 'arn:aws:iam::111:role/FleetMarshalRole'}
    mock_session = MagicMock()
    mock_session.client.return_value.get_caller_identity.return_value = {'Account': '111'}

    with patch('common.aws_lib.assume_role', return_value=mock_session), \
         patch('common.aws_lib.get_all_accounts', return_value=[{'Id': '111', 'Name': 'Mgmt'}]), \
         patch('common.scanners.check_bedrock_logging', return_value={
             'compliant': False,
             'findings': ['Bedrock Model Invocation Logging is disabled or not configured'],
         }):
        preview = remediation._dry_run_preview(conn, 'bedrock-1', lambda m, t: None)

    assert preview
    assert not any('No preview available' in str(row) for row in preview)
    assert any('cannot enable Bedrock logging' in (row.get('action') or '') for row in preview)
    assert any(row.get('accountId') == '111' for row in preview)


def test_dry_run_preview_unknown_id_still_fallback():
    import remediation

    conn = {'id': 'conn-1', 'roleArn': 'arn:aws:iam::111:role/FleetMarshalRole'}
    mock_session = MagicMock()
    mock_session.client.return_value.get_caller_identity.return_value = {'Account': '111'}

    with patch('common.aws_lib.assume_role', return_value=mock_session), \
         patch('common.aws_lib.get_all_accounts', return_value=[]):
        preview = remediation._dry_run_preview(conn, 'unknown-99', lambda m, t: None)

    assert preview == [{'message': 'No preview available for unknown-99'}]


def test_build_preview_network2_uses_result_key():
    mgmt = MagicMock()
    with patch('common.preview_catalog._account_session', return_value=mgmt), \
         patch('common.preview_catalog.get_all_regions', return_value=['us-east-1']), \
         patch('common.scanners.check_open_security_groups', return_value={
             'network-2': {'compliant': False, 'findings': ['sg-1 allows SSH from 0.0.0.0/0']},
             'network-3': {'compliant': True, 'findings': []},
         }):
        preview = build_preview('network-2', mgmt, '111', [{'Id': '111', 'Name': 'Mgmt'}], lambda m, t: None)
    assert any('SSH' in (row.get('action') or '') for row in preview)
    assert any('sg-1' in str(row.get('findings')) for row in preview)


@mock_aws
@patch('jobs.launch_async')
@patch('impact.assume_role')
@patch('impact.get_all_accounts')
@patch('common.scanners.check_bedrock_logging')
def test_impact_bedrock1_no_longer_400(mock_log, mock_accounts, mock_assume, mock_launch, aws_mock):
    import impact

    impact.dynamodb = aws_mock
    mock_launch.side_effect = inline_async(impact.impact_worker)
    seed_user(aws_mock)
    seed_connection(aws_mock)

    mock_session = MagicMock()
    mock_session.client.return_value.get_caller_identity.return_value = {'Account': '111'}
    mock_assume.return_value = mock_session
    mock_accounts.return_value = [{'Id': '111', 'Name': 'Acc1'}]
    mock_log.return_value = {
        'compliant': False,
        'findings': ['Bedrock Model Invocation Logging is disabled or not configured'],
    }

    event = make_api_event(path_params={'connectionId': 'conn-1', 'settingId': 'bedrock-1'})
    result = impact.get_impact(event, None)
    job = queued_job(aws_mock, result)
    assert job['status'] == 'complete'
    body = job['result']
    assert body['settingId'] == 'bedrock-1'
    assert body['findings']
    assert not any('No impact assessment available' in str(row) for row in body['findings'])
