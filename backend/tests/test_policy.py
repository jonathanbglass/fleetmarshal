"""Tests for policy apply HTTP returning 202 and queuing direct remediations."""
import json
from unittest.mock import patch, MagicMock

from moto import mock_aws

from tests.conftest import make_api_event, seed_user, seed_connection, seed_tenant


class TestApplyPolicy:
    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_returns_202_and_queues_direct_remediation(self, mock_git, mock_launch, aws_mock):
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-abc123def4')

        mock_git.commit_policy_update.return_value = {
            'commit_sha': 'abc1234deadbeef',
            'commit_url': 'https://github.com/org/repo/commit/abc1234',
        }

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-abc123def4',
            'settings': {'iam-5': True, 'storage-1': True},
            'mode': 'auto',
            'orgName': 'Test Org',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        body = json.loads(result['body'])
        assert body['commitSha'] == 'abc1234deadbeef'
        assert body['directRemediation'] == {'queued': True}
        mock_launch.assert_called_once()
        payload = mock_launch.call_args[0][1]
        assert payload['connectionId'] == 'conn-1'
        assert payload['settings']['iam-5'] is True
        kwargs = mock_git.commit_policy_update.call_args.kwargs
        assert kwargs.get('external_id') == 'ext-123'
        assert kwargs.get('role_arn') == 'arn:aws:iam::123456789012:role/FleetMarshal'

    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_approval_mode_does_not_queue_direct(self, mock_git, mock_launch, aws_mock):
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-abc123def4')

        mock_git.create_branch.return_value = None
        mock_git.commit_policy_update.return_value = {
            'commit_sha': 'abc1234',
            'commit_url': 'https://github.com/org/repo/commit/abc',
        }
        mock_git.create_pr.return_value = {'pr_url': 'https://github.com/org/repo/pull/1', 'pr_number': 1}

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-abc123def4',
            'settings': {'iam-5': True},
            'mode': 'approval',
            'orgName': 'Test Org',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        body = json.loads(result['body'])
        assert body['prUrl']
        mock_launch.assert_not_called()

    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_org_scoped_settings_do_not_queue_direct(self, mock_git, mock_launch, aws_mock):
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-abc123def4')

        mock_git.commit_policy_update.return_value = {
            'commit_sha': 'abc1234deadbeef',
            'commit_url': 'https://github.com/org/repo/commit/abc1234',
        }

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-abc123def4',
            'settings': {'org-1': True, 'bedrock-4': True, 'org-4': True},
            'mode': 'auto',
            'orgName': 'Test Org',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        mock_launch.assert_not_called()

    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_storage_1_queues_direct_remediation(self, mock_git, mock_launch, aws_mock):
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-abc123def4')

        mock_git.commit_policy_update.return_value = {
            'commit_sha': 'abc1234deadbeef',
            'commit_url': 'https://github.com/org/repo/commit/abc1234',
        }

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-abc123def4',
            'settings': {'storage-1': True},
            'mode': 'auto',
            'orgName': 'Test Org',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        mock_launch.assert_called_once()

    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_logging_3_queues_direct_remediation(self, mock_git, mock_launch, aws_mock):
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-abc123def4')

        mock_git.commit_policy_update.return_value = {
            'commit_sha': 'abc1234deadbeef',
            'commit_url': 'https://github.com/org/repo/commit/abc1234',
        }

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-abc123def4',
            'settings': {'logging-3': True},
            'mode': 'auto',
            'orgName': 'Test Org',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        mock_launch.assert_called_once()

    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_guardduty_queues_direct_remediation(self, mock_git, mock_launch, aws_mock):
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-abc123def4')

        mock_git.commit_policy_update.return_value = {
            'commit_sha': 'abc1234deadbeef',
            'commit_url': 'https://github.com/org/repo/commit/abc1234',
        }

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-abc123def4',
            'settings': {'monitor-2': True},
            'mode': 'auto',
            'orgName': 'Test Org',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        mock_launch.assert_called_once()

    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_commit_message_diffs_against_current_tfvars(self, mock_git, mock_launch, aws_mock):
        """Only the cart change should appear in the commit / pipeline history line."""
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-exampleorg1')

        mock_git.get_current_tfvars.return_value = {
            'storage-2': True,
            'iam-5': True,
            'storage-3': False,
            'logging-3': True,
        }
        mock_git.commit_policy_update.return_value = {
            'commit_sha': '261969a18f4406835f90489736c9173d9effca95',
            'commit_url': 'https://github.com/org/repo/commit/261969a',
        }

        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-exampleorg1',
            'settings': {
                'storage-2': True,
                'iam-5': True,
                'storage-3': True,
                'logging-3': True,
            },
            'mode': 'auto',
            'orgName': 'FleetMarshalDemo',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        message = mock_git.commit_policy_update.call_args[0][2]
        assert 'o-exampleorg1' in message
        assert 'EBS Encryption by Default' in message
        assert 'storage-3' in message
        assert 'S3 Bucket Encryption' not in message
        assert 'IAM Password Policy' not in message


class TestGetPolicyStatus:
    @mock_aws
    def test_serializes_decimal_updated_at(self, aws_mock):
        """DynamoDB Numbers become Decimal; GET /policy/status must still 200."""
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-exampleorg1', pipelineStatus={
            'status': 'applied',
            'conclusion': 'applied',
            'updatedAt': 1787433653,
            'commitSha': '261969a18f4406835f90489736c9173d9effca95',
            'mode': 'auto',
        })

        event = make_api_event(path_params={'orgId': 'o-exampleorg1'})
        result = policy.get_status(event, None)
        assert result['statusCode'] == 200, result['body']
        body = json.loads(result['body'])
        assert body['status'] == 'applied'
        assert body['conclusion'] == 'applied'
        assert body['updated_at'] == 1787433653
        assert body['commit_sha'].startswith('261969a')


class TestRunDirectRemediations:
    @mock_aws
    @patch('common.aws_lib.enable_cloudtrail_bucket_logging', return_value=1)
    @patch('common.aws_lib.block_s3_public_access', return_value=3)
    @patch('common.aws_lib.block_account_public_access', return_value=True)
    @patch('common.aws_lib.chained_assume_role')
    @patch('common.aws_lib.get_all_accounts')
    @patch('common.aws_lib.assume_role')
    def test_fans_out_storage_1_and_logging_3(
        self, mock_assume, mock_accounts, mock_chained, mock_acct_bpa,
        mock_bucket_bpa, mock_ct, aws_mock,
    ):
        import policy

        policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
        seed_connection(aws_mock)

        mgmt = MagicMock()
        mgmt.client.return_value.get_caller_identity.return_value = {'Account': '111111111111'}
        mock_assume.return_value = mgmt
        mock_accounts.return_value = [{'Id': '111111111111'}, {'Id': '222222222222'}]
        mock_chained.return_value = MagicMock()

        results = policy._run_direct_remediations(
            'conn-1',
            'arn:aws:iam::111111111111:role/FleetMarshal',
            {'storage-1': True, 'logging-3': True},
        )
        assert results['storage-1'] == 8  # (1 account BPA + 3 buckets) × 2 accounts
        assert results['logging-3'] == 2
        assert mock_acct_bpa.call_count == 2
        assert mock_bucket_bpa.call_count == 2
        assert mock_ct.call_count == 2
        assert mock_chained.call_count == 2


ORG_ID = 'o-abc123def4'


def _policy_tables(aws_mock):
    import policy
    policy.connections_table = aws_mock.Table('fleetmarshal-connections-test')
    return policy


class TestPolicyAuthorization:
    @mock_aws
    @patch('policy.git_client')
    def test_viewer_cannot_apply(self, mock_git, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock, role='Viewer')
        seed_connection(aws_mock, orgId=ORG_ID)
        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': ORG_ID,
            'settings': {'iam-5': True},
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 403
        mock_git.commit_policy_update.assert_not_called()

    @mock_aws
    @patch('policy.git_client')
    def test_cross_tenant_connection_is_not_found(self, mock_git, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, tenant_id='t-other', orgId=ORG_ID)
        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': ORG_ID,
            'settings': {'iam-5': True},
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 404
        mock_git.commit_policy_update.assert_not_called()

    @mock_aws
    @patch('policy.git_client')
    def test_org_id_must_match_connection(self, mock_git, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId='o-exampleorg1')
        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': ORG_ID,
            'settings': {'iam-5': True},
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 404
        mock_git.commit_policy_update.assert_not_called()

    @mock_aws
    @patch('policy.git_client')
    def test_invalid_org_id_is_400(self, mock_git, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId=ORG_ID)
        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': 'o-abc123/../other',
            'settings': {'iam-5': True},
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 400
        mock_git.commit_policy_update.assert_not_called()

    @mock_aws
    @patch('policy.git_client')
    def test_non_boolean_setting_is_400(self, mock_git, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId=ORG_ID)
        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': ORG_ID,
            'settings': {'iam-5': 'true); malicious = true'},
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 400
        mock_git.commit_policy_update.assert_not_called()

    @mock_aws
    @patch('jobs.launch_async')
    @patch('policy.git_client')
    def test_string_true_is_coerced_before_commit(self, mock_git, mock_launch, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, orgId=ORG_ID)
        mock_git.get_current_tfvars.return_value = {}
        mock_git.commit_policy_update.return_value = {'commit_sha': 'abc', 'commit_url': 'https://example'}
        event = make_api_event(body={
            'connectionId': 'conn-1',
            'orgId': ORG_ID,
            'settings': {'iam-5': 'true'},
            'mode': 'auto',
        })
        result = policy.apply_policy(event, None)
        assert result['statusCode'] == 202
        tfvars = mock_git.commit_policy_update.call_args[0][1]
        assert 'enable_password_policy' in tfvars
        assert '= true' in tfvars
        assert '"true"' not in tfvars

    @mock_aws
    @patch('policy.git_client')
    def test_status_requires_admin_and_tenant_org(self, mock_git, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock, role='ReadOnly')
        seed_connection(aws_mock, orgId=ORG_ID, pipelineStatus={'status': 'applied', 'updatedAt': 1})
        event = make_api_event(path_params={'orgId': ORG_ID})
        result = policy.get_status(event, None)
        assert result['statusCode'] == 403
        mock_git.get_pipeline_status.assert_not_called()

    @mock_aws
    @patch('policy.git_client')
    def test_history_hides_other_tenants(self, mock_git, aws_mock):
        policy = _policy_tables(aws_mock)
        seed_tenant(aws_mock, tenant_id='t-123', tier='pro')
        seed_user(aws_mock)
        seed_connection(aws_mock, tenant_id='t-other', orgId=ORG_ID)
        event = make_api_event(path_params={'orgId': ORG_ID})
        result = policy.get_history(event, None)
        assert result['statusCode'] == 404
        mock_git.get_commit_history.assert_not_called()


class TestCallbackToken:
    def test_empty_token_fails_closed(self, monkeypatch):
        import policy
        monkeypatch.setattr(policy, 'CALLBACK_TOKEN', '')
        event = {
            'headers': {'Authorization': 'Bearer '},
            'body': '{"orgId":"o-abc123def4","status":"applied"}',
        }
        result = policy.callback(event, None)
        assert result['statusCode'] == 403
        assert json.loads(result['body'])['error'] == 'Invalid callback token'

    def test_wrong_token_matches_missing_token_response(self, monkeypatch):
        import policy
        monkeypatch.setattr(policy, 'CALLBACK_TOKEN', 'expected-token-value')
        body = '{"orgId":"o-abc123def4","status":"applied"}'
        missing = policy.callback({'headers': {}, 'body': body}, None)
        wrong = policy.callback({'headers': {'Authorization': 'Bearer nope'}, 'body': body}, None)
        assert missing['statusCode'] == 403
        assert wrong['statusCode'] == 403
        assert missing['body'] == wrong['body']

    @mock_aws
    def test_matching_token_accepts_lowercase_header(self, monkeypatch, aws_mock):
        policy = _policy_tables(aws_mock)
        monkeypatch.setattr(policy, 'CALLBACK_TOKEN', 'expected-token-value')
        seed_connection(aws_mock, orgId=ORG_ID)
        event = {
            'headers': {'authorization': 'Bearer expected-token-value'},
            'body': json.dumps({'orgId': ORG_ID, 'status': 'applied', 'commitSha': 'abc'}),
        }
        result = policy.callback(event, None)
        assert result['statusCode'] == 200, result['body']

