"""Duplicate detection against prior digest text and issue search."""

from aws_change_tracker.dedupe import duplicate_reason, fingerprint_in_text


def test_fingerprint_does_not_match_a_longer_id():
    text = "already filed fmct:securityhub:S3.10 in the previous digest"
    assert fingerprint_in_text("fmct:securityhub:S3.10", text)
    assert not fingerprint_in_text("fmct:securityhub:S3.1", text)


def test_duplicate_reason_checks_previous_digest_then_search():
    previous = "See fmct:config:access-keys-rotated for the earlier proposal."

    def search(fingerprint: str) -> str | None:
        if fingerprint == "fmct:securityhub:S3.1":
            return "#12"
        return None

    assert duplicate_reason("fmct:config:access-keys-rotated", previous, search) == "previous digest"
    assert duplicate_reason("fmct:securityhub:S3.1", previous, search) == "#12"
    assert duplicate_reason("fmct:rss:s3-default-encryption-keys", previous, search) is None
    assert duplicate_reason("fmct:securityhub:S3.1", "", None) is None
