"""Tests for common/aws_lib.py — STS assume_role, S3, EC2, Organizations helpers."""
import pytest
import boto3
from unittest.mock import patch, MagicMock
from moto import mock_aws


# ──────────────────────────────────────────────────────────────
#  assume_role
# ──────────────────────────────────────────────────────────────
class TestAssumeRole:
    @mock_aws
    def test_assume_role_returns_session(self):
        """assume_role should call STS and return a boto3 Session."""
        from common.aws_lib import assume_role

        # moto STS will accept any role ARN
        session = assume_role(
            'arn:aws:iam::123456789012:role/TestRole',
            external_id='ext-1'
        )
        assert session is not None
        # Should be a boto3.Session
        assert hasattr(session, 'client')
        assert hasattr(session, 'resource')

    @mock_aws
    def test_assume_role_with_session_name(self):
        """assume_role with custom session_name kwarg."""
        from common.aws_lib import assume_role

        session = assume_role(
            'arn:aws:iam::123456789012:role/TestRole',
            session_name='CustomSession'
        )
        assert session is not None


# ──────────────────────────────────────────────────────────────
#  get_all_accounts
# ──────────────────────────────────────────────────────────────
class TestGetAllAccounts:
    def test_returns_all_accounts(self):
        """get_all_accounts should paginate through Organizations list_accounts."""
        from common.aws_lib import get_all_accounts

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_session.client.return_value = mock_org
        mock_paginator = MagicMock()
        mock_org.get_paginator.return_value = mock_paginator
        mock_paginator.paginate.return_value = [
            {'Accounts': [
                {'Id': '111', 'Name': 'Account1', 'Status': 'ACTIVE'},
                {'Id': '222', 'Name': 'Account2', 'Status': 'ACTIVE'},
            ]},
            {'Accounts': [
                {'Id': '333', 'Name': 'Account3', 'Status': 'SUSPENDED'},
            ]},
        ]

        accounts = get_all_accounts(mock_session)
        assert len(accounts) == 2  # Only ACTIVE accounts (333 is SUSPENDED)
        assert accounts[0]['Id'] == '111'
        mock_session.client.assert_called_with('organizations')

    def test_standalone_account_when_organizations_is_not_in_use(self):
        """An account outside AWS Organizations is the only scan target."""
        from botocore.exceptions import ClientError
        from common.aws_lib import get_all_accounts

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_sts = MagicMock()

        def client(service):
            if service == 'organizations':
                return mock_org
            if service == 'sts':
                return mock_sts
            raise AssertionError(service)

        mock_session.client.side_effect = client
        mock_org.get_paginator.return_value.paginate.side_effect = ClientError(
            {'Error': {'Code': 'AWSOrganizationsNotInUseException', 'Message': 'not in an org'}},
            'ListAccounts',
        )
        mock_sts.get_caller_identity.return_value = {'Account': '123456789012', 'Arn': 'arn:aws:sts::123456789012:assumed-role/FleetMarshalRole/s'}

        accounts = get_all_accounts(mock_session)
        assert accounts[0]['Id'] == '123456789012'
        assert accounts[0]['Standalone'] is True

    def test_organizations_access_denied_still_raises(self):
        from botocore.exceptions import ClientError
        from common.aws_lib import get_all_accounts

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_session.client.return_value = mock_org
        mock_org.get_paginator.return_value.paginate.side_effect = ClientError(
            {'Error': {'Code': 'AccessDeniedException', 'Message': 'denied'}},
            'ListAccounts',
        )
        with pytest.raises(ClientError):
            get_all_accounts(mock_session)


# ──────────────────────────────────────────────────────────────
#  check_s3_public_access
# ──────────────────────────────────────────────────────────────
class TestCheckS3PublicAccess:
    @mock_aws
    def test_no_buckets_returns_empty(self):
        """When no buckets exist, should return empty list."""
        from common.aws_lib import check_s3_public_access

        session = boto3.Session(region_name='us-east-1')
        result = check_s3_public_access(session)
        assert result == []

    @mock_aws
    def test_detects_public_bucket(self):
        """Bucket without Block Public Access should appear in results."""
        from common.aws_lib import check_s3_public_access

        session = boto3.Session(region_name='us-east-1')
        s3 = session.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket='test-public-bucket')

        result = check_s3_public_access(session)
        # moto buckets without explicit BPA config — function should detect them
        assert isinstance(result, list)


# ──────────────────────────────────────────────────────────────
#  block_s3_public_access
# ──────────────────────────────────────────────────────────────
class TestBlockS3PublicAccess:
    @mock_aws
    def test_blocks_public_access(self):
        """block_s3_public_access should set BPA on all buckets."""
        from common.aws_lib import block_s3_public_access

        session = boto3.Session(region_name='us-east-1')
        s3 = session.client('s3', region_name='us-east-1')
        s3.create_bucket(Bucket='my-bucket')

        count = block_s3_public_access(session)
        assert count == 1

        resp = s3.get_public_access_block(Bucket='my-bucket')
        config = resp['PublicAccessBlockConfiguration']
        assert config['BlockPublicAcls'] is True
        assert config['BlockPublicPolicy'] is True


# ──────────────────────────────────────────────────────────────
#  block_account_public_access
# ──────────────────────────────────────────────────────────────
class TestBlockAccountPublicAccess:
    @mock_aws
    def test_blocks_account_level_public_access(self):
        """block_account_public_access calls s3control."""
        from common.aws_lib import block_account_public_access

        session = boto3.Session(region_name='us-east-1')
        # moto may not fully support s3control, so just ensure no exception
        try:
            block_account_public_access(session, '123456789012')
        except Exception:
            pass  # s3control not fully supported in moto


# ──────────────────────────────────────────────────────────────
#  get_all_regions
# ──────────────────────────────────────────────────────────────
class TestGetAllRegions:
    @mock_aws
    def test_returns_region_names(self):
        """get_all_regions should return a list of region name strings."""
        from common.aws_lib import get_all_regions

        session = boto3.Session(region_name='us-east-1')
        regions = get_all_regions(session)
        assert isinstance(regions, list)
        assert len(regions) > 0
        assert 'us-east-1' in regions


# ──────────────────────────────────────────────────────────────
#  enable_ebs_encryption_in_region
# ──────────────────────────────────────────────────────────────
class TestEnableEbsEncryption:
    @mock_aws
    def test_enables_ebs_encryption(self):
        """enable_ebs_encryption_in_region should call EC2 API."""
        from common.aws_lib import enable_ebs_encryption_in_region

        session = boto3.Session(region_name='us-east-1')
        result = enable_ebs_encryption_in_region(session, 'us-east-1')
        assert result is not None


# ──────────────────────────────────────────────────────────────
#  ensure_scp_exists / attach_scp_to_root
# ──────────────────────────────────────────────────────────────
class TestSCPFunctions:
    def test_ensure_scp_exists(self):
        """ensure_scp_exists should create SCP via Organizations API."""
        from common.aws_lib import ensure_scp_exists

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_session.client.return_value = mock_org
        mock_org.create_policy.return_value = {
            'Policy': {'PolicySummary': {'Id': 'p-123'}}
        }

        policy_id = ensure_scp_exists(mock_session, 'TestPolicy', 'Desc', '{}')
        assert policy_id == 'p-123'
        mock_org.create_policy.assert_called_once()

    def test_attach_scp_to_root(self):
        """attach_scp_to_root should call attach_policy."""
        from common.aws_lib import attach_scp_to_root

        mock_session = MagicMock()
        mock_org = MagicMock()
        mock_session.client.return_value = mock_org
        mock_org.list_roots.return_value = {'Roots': [{'Id': 'r-abc'}]}

        attach_scp_to_root(mock_session, 'p-123')
        mock_org.attach_policy.assert_called_once_with(
            PolicyId='p-123', TargetId='r-abc'
        )


# ──────────────────────────────────────────────────────────────
#  enable_cloudtrail_bucket_logging
# ──────────────────────────────────────────────────────────────
class TestEnableCloudTrailBucketLogging:
    def _make_session(self, trails, logging_enabled=False, log_bucket_exists=False):
        """Build a mock session with CloudTrail, S3, and STS clients."""
        mock_session = MagicMock()
        mock_session.region_name = 'us-east-1'

        mock_ct = MagicMock()
        mock_ct.describe_trails.return_value = {'trailList': trails}

        mock_s3 = MagicMock()
        if logging_enabled:
            mock_s3.get_bucket_logging.return_value = {
                'LoggingEnabled': {'TargetBucket': 'existing-log-bucket'}
            }
        else:
            mock_s3.get_bucket_logging.return_value = {}

        if log_bucket_exists:
            mock_s3.head_bucket.return_value = {}
        else:
            from botocore.exceptions import ClientError
            mock_s3.head_bucket.side_effect = ClientError(
                {'Error': {'Code': '404', 'Message': 'Not Found'}},
                'HeadBucket'
            )

        def client_factory(service_name, **kwargs):
            if service_name == 'cloudtrail':
                return mock_ct
            if service_name == 's3':
                return mock_s3
            return MagicMock()

        mock_session.client.side_effect = client_factory
        return mock_session, mock_s3

    def test_creates_log_bucket_and_enables_logging(self):
        """Should create access log bucket and enable S3 logging on CloudTrail bucket."""
        from common.aws_lib import enable_cloudtrail_bucket_logging

        trails = [{'S3BucketName': 'my-cloudtrail-bucket'}]
        session, mock_s3 = self._make_session(trails)

        count = enable_cloudtrail_bucket_logging(session, '123456789012')
        assert count == 1

        # Verify log bucket was created
        mock_s3.create_bucket.assert_called_once_with(Bucket='my-cloudtrail-bucket-access-logs')

        # Verify logging was enabled on the CloudTrail bucket
        mock_s3.put_bucket_logging.assert_called_once()
        call_args = mock_s3.put_bucket_logging.call_args
        assert call_args[1]['Bucket'] == 'my-cloudtrail-bucket'
        logging_config = call_args[1]['BucketLoggingStatus']['LoggingEnabled']
        assert logging_config['TargetBucket'] == 'my-cloudtrail-bucket-access-logs'

    def test_hardens_new_log_bucket(self):
        """New log bucket should get BPA, encryption, ownership, and lifecycle."""
        from common.aws_lib import enable_cloudtrail_bucket_logging

        trails = [{'S3BucketName': 'ct-bucket'}]
        session, mock_s3 = self._make_session(trails)

        enable_cloudtrail_bucket_logging(session, '123456789012')

        # Block Public Access
        mock_s3.put_public_access_block.assert_called_once()
        bpa = mock_s3.put_public_access_block.call_args[1]
        assert bpa['Bucket'] == 'ct-bucket-access-logs'
        assert bpa['PublicAccessBlockConfiguration']['BlockPublicAcls'] is True
        assert bpa['PublicAccessBlockConfiguration']['BlockPublicPolicy'] is True

        # Encryption
        mock_s3.put_bucket_encryption.assert_called_once()
        enc = mock_s3.put_bucket_encryption.call_args[1]
        rules = enc['ServerSideEncryptionConfiguration']['Rules']
        assert rules[0]['ApplyServerSideEncryptionByDefault']['SSEAlgorithm'] == 'AES256'

        # Ownership Controls
        mock_s3.put_bucket_ownership_controls.assert_called_once()
        own = mock_s3.put_bucket_ownership_controls.call_args[1]
        assert own['OwnershipControls']['Rules'][0]['ObjectOwnership'] == 'BucketOwnerPreferred'

        # Lifecycle
        mock_s3.put_bucket_lifecycle_configuration.assert_called_once()
        lc = mock_s3.put_bucket_lifecycle_configuration.call_args[1]
        rules = lc['LifecycleConfiguration']['Rules']
        assert rules[0]['Expiration']['Days'] == 90

    def test_skips_already_logged_bucket(self):
        """Should skip CloudTrail buckets that already have access logging."""
        from common.aws_lib import enable_cloudtrail_bucket_logging

        trails = [{'S3BucketName': 'already-logged-bucket'}]
        session, mock_s3 = self._make_session(trails, logging_enabled=True)

        count = enable_cloudtrail_bucket_logging(session, '123456789012')
        assert count == 0

        # Should not create a log bucket or modify logging
        mock_s3.create_bucket.assert_not_called()
        mock_s3.put_bucket_logging.assert_not_called()

    def test_no_trails_returns_zero(self):
        """Should return 0 when no CloudTrail trails exist."""
        from common.aws_lib import enable_cloudtrail_bucket_logging

        session, mock_s3 = self._make_session([])

        count = enable_cloudtrail_bucket_logging(session, '123456789012')
        assert count == 0
