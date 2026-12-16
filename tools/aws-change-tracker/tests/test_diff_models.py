"""Unit tests for the botocore service-model diff."""

from pathlib import Path

from aws_change_tracker.diff_models import diff_service_models
from aws_change_tracker.names import is_security_name

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_security_name_matching():
    assert is_security_name("PutBucketEncryption")
    assert is_security_name("KmsKeyId")
    assert is_security_name("BucketKeyEnabled")
    assert is_security_name("PublicAccessBlock")
    assert not is_security_name("MaxResults")
    assert not is_security_name("ListBuckets")
    assert not is_security_name("GetBucketWebsite")


def test_diff_finds_security_changes_and_skips_noise():
    items = diff_service_models(
        FIXTURES / "models_old",
        FIXTURES / "models_new",
        old_ref="1.0.0",
        new_ref="1.0.1",
    )
    by_id = {item.item_id: item for item in items}

    assert "model:guardduty:service" in by_id
    assert "model:widgets:service" not in by_id
    assert "model:s3:op:PutBucketEncryption" in by_id
    assert "model:s3:param:PutBucketLogging:KmsKeyId" in by_id
    assert "model:s3:deprecated:DeletePublicAccessBlock" in by_id

    ids = set(by_id)
    assert not any("MaxResults" in item_id for item_id in ids)
    assert not any("GetBucketWebsite" in item_id for item_id in ids)
    assert not any(item_id.endswith(":ListBuckets") for item_id in ids)

    encryption = by_id["model:s3:op:PutBucketEncryption"]
    assert encryption.kind == "new-operation"
    assert encryption.source_urls[0].startswith("https://github.com/boto/botocore/blob/1.0.1/")
    assert "https://github.com/boto/botocore/compare/1.0.0...1.0.1" in encryption.source_urls
    assert "ServerSideEncryption" in encryption.summary
