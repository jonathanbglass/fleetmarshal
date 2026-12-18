"""Unit tests for RSS, Security Hub, and Config parsers."""

from datetime import datetime, timezone
from pathlib import Path

import pytest

from aws_change_tracker.feeds import (
    CONFIG_PAGE,
    SECURITYHUB_PAGE,
    catalog_delta,
    parse_config_rules,
    parse_rss,
    parse_securityhub,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_parse_rss_rejects_a_dtd():
    with pytest.raises(ValueError, match="DTD"):
        parse_rss(
            "<!DOCTYPE foo [<!ENTITY xxe 'no'>]><rss></rss>",
            cursor=None,
            now=datetime(2026, 1, 1, tzinfo=timezone.utc),
            lookback_days=1,
        )


def test_parse_rss_respects_cursor_and_requires_https():
    xml_text = (FIXTURES / "whats-new.xml").read_text(encoding="utf-8")
    cursor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    items, newest = parse_rss(
        xml_text,
        cursor=cursor,
        now=datetime(2026, 1, 20, tzinfo=timezone.utc),
        lookback_days=14,
    )
    ids = {item.item_id for item in items}
    assert ids == {"rss:s3-default-encryption-keys", "rss:ec2-c9-stockholm"}
    assert newest == datetime(2026, 1, 13, 15, 4, tzinfo=timezone.utc)
    encryption = next(item for item in items if item.item_id.endswith("encryption-keys"))
    assert encryption.source_urls == [
        "https://aws.amazon.com/about-aws/whats-new/2026/01/s3-default-encryption-keys/"
    ]
    assert "<p>" not in encryption.summary
    assert "encryption key" in encryption.summary


def test_parse_rss_lookback_when_cursor_is_missing():
    xml_text = (FIXTURES / "whats-new.xml").read_text(encoding="utf-8")
    items, _newest = parse_rss(
        xml_text,
        cursor=None,
        now=datetime(2026, 1, 20, tzinfo=timezone.utc),
        lookback_days=14,
    )
    assert {item.item_id for item in items} == {
        "rss:s3-default-encryption-keys",
        "rss:ec2-c9-stockholm",
    }


def test_parse_securityhub_fixture():
    rows = parse_securityhub((FIXTURES / "securityhub.html").read_text(encoding="utf-8"))
    by_id = {row["id"]: row for row in rows}
    assert set(by_id) == {"S3.1", "Account.1"}
    assert by_id["S3.1"]["url"] == (
        "https://docs.aws.amazon.com/securityhub/latest/userguide/s3-controls.html#s3-1"
    )
    assert "block public access" in by_id["S3.1"]["title"]


def test_securityhub_baseline_then_delta():
    rows = parse_securityhub((FIXTURES / "securityhub.html").read_text(encoding="utf-8"))
    baseline_items, ids = catalog_delta(
        None,
        rows,
        source="security-hub",
        id_prefix="securityhub",
        page_url=SECURITYHUB_PAGE,
        added_kind="new-control",
        removed_kind="removed-control",
        added_title="New Security Hub control {control_id}: {title}",
        removed_title="Security Hub control {control_id} was removed",
    )
    assert baseline_items == []
    assert ids == ["Account.1", "S3.1"]

    changes, _ids = catalog_delta(
        {"S3.1", "Gone.1"},
        rows,
        source="security-hub",
        id_prefix="securityhub",
        page_url=SECURITYHUB_PAGE,
        added_kind="new-control",
        removed_kind="removed-control",
        added_title="New Security Hub control {control_id}: {title}",
        removed_title="Security Hub control {control_id} was removed",
    )
    by_id = {item.item_id: item for item in changes}
    assert set(by_id) == {"securityhub:Account.1", "securityhub:removed:Gone.1"}
    assert by_id["securityhub:removed:Gone.1"].source_urls == [SECURITYHUB_PAGE]


def test_parse_config_rules_fixture():
    rows = parse_config_rules((FIXTURES / "config-rules.html").read_text(encoding="utf-8"))
    by_id = {row["id"]: row for row in rows}
    assert set(by_id) == {"s3-bucket-public-read-prohibited", "access-keys-rotated"}
    assert by_id["access-keys-rotated"]["url"] == (
        "https://docs.aws.amazon.com/config/latest/developerguide/access-keys-rotated.html"
    )
    added, ids = catalog_delta(
        set(),
        rows,
        source="config",
        id_prefix="config",
        page_url=CONFIG_PAGE,
        added_kind="new-rule",
        removed_kind="removed-rule",
        added_title="New AWS Config managed rule {control_id}",
        removed_title="AWS Config managed rule {control_id} was removed",
    )
    assert len(added) == 2
    assert "access-keys-rotated" in ids
