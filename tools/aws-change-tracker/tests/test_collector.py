"""Collector orchestration with injected fetchers."""

from datetime import datetime, timezone
from pathlib import Path

from aws_change_tracker.collector import collect
from aws_change_tracker.items import ChangeItem
from aws_change_tracker.state import empty_state

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _fetch(url: str) -> str:
    if "securityhub" in url:
        return (FIXTURES / "securityhub.html").read_text(encoding="utf-8")
    if "config" in url:
        return (FIXTURES / "config-rules.html").read_text(encoding="utf-8")
    if "whats-new" in url:
        return (FIXTURES / "whats-new.xml").read_text(encoding="utf-8")
    raise AssertionError(url)


def test_first_collect_baselines_catalogs_and_diffs_one_botocore_release():
    seen = []

    def diff_refs(old, new):
        seen.append((old, new))
        return [
            ChangeItem(
                item_id="model:s3:op:PutBucketEncryption",
                source="api-model",
                kind="new-operation",
                title="New s3 operation PutBucketEncryption",
                summary="Sets default encryption.",
                services=["s3"],
                source_urls=["https://github.com/boto/botocore/compare/1.1.0...1.2.0"],
            )
        ]

    result = collect(
        state=empty_state(),
        now=datetime(2026, 1, 20, tzinfo=timezone.utc),
        lookback_days=14,
        list_tags=lambda: ["1.2.0", "1.1.0"],
        diff_refs=diff_refs,
        fetch_text=_fetch,
    )
    assert result.fatal is None
    assert seen == [("1.1.0", "1.2.0")]
    assert result.cursor_update["botocore_ref"] == "1.2.0"
    assert result.cursor_update["securityhub_ids"] == ["Account.1", "S3.1"]
    assert "s3-bucket-public-read-prohibited" in result.cursor_update["config_ids"]
    assert any(item.item_id == "model:s3:op:PutBucketEncryption" for item in result.items)
    assert not any(item.source == "security-hub" for item in result.items)
    assert not any(item.source == "config" for item in result.items)
    assert any(item.item_id == "rss:s3-default-encryption-keys" for item in result.items)
    assert any("baseline" in note.lower() for note in result.notes)


def test_second_collect_emits_only_new_controls():
    state = empty_state()
    state["botocore_ref"] = "1.2.0"
    state["securityhub_ids"] = ["S3.1"]
    state["config_ids"] = ["access-keys-rotated", "s3-bucket-public-read-prohibited"]
    state["rss_cursor"] = "2026-01-20T00:00:00Z"

    def diff_refs(_old, _new):
        raise AssertionError("botocore is current")

    result = collect(
        state=state,
        now=datetime(2026, 1, 21, tzinfo=timezone.utc),
        lookback_days=14,
        list_tags=lambda: ["1.2.0", "1.1.0"],
        diff_refs=diff_refs,
        fetch_text=_fetch,
    )
    ids = {item.item_id for item in result.items}
    assert "securityhub:Account.1" in ids
    assert "securityhub:S3.1" not in ids
    assert not any(item.source == "config" for item in result.items)
    assert not any(item.source == "whats-new" for item in result.items)


def test_all_sources_down_is_fatal_and_does_not_move_the_cursor():
    def boom(*_args, **_kwargs):
        raise RuntimeError("down")

    result = collect(
        state=empty_state(),
        now=datetime(2026, 1, 20, tzinfo=timezone.utc),
        lookback_days=14,
        list_tags=boom,
        diff_refs=boom,
        fetch_text=boom,
    )
    assert result.fatal
    assert result.cursor_update == {}
    assert len(result.errors) == 4
