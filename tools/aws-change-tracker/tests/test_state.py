"""Cursor parsing and botocore tag selection."""

from aws_change_tracker.state import (
    empty_state,
    fit_state,
    parse_state_issue,
    render_state_issue,
    select_botocore_pair,
)


def test_state_round_trip():
    state = empty_state()
    state["botocore_ref"] = "1.2.3"
    state["securityhub_ids"] = ["Account.1", "S3.1"]
    state["rss_cursor"] = "2026-01-13T15:04:00Z"
    parsed = parse_state_issue(render_state_issue(state))
    assert parsed["botocore_ref"] == "1.2.3"
    assert parsed["securityhub_ids"] == ["Account.1", "S3.1"]
    assert parsed["rss_cursor"] == "2026-01-13T15:04:00Z"


def test_invalid_state_body_is_a_fresh_cursor():
    parsed = parse_state_issue("this issue has no cursor")
    assert parsed["botocore_ref"] is None
    assert parsed["pending"] == []


def test_fit_state_shrinks_a_huge_digest_excerpt():
    state = empty_state()
    state["last_digest_body"] = "x" * 100000
    state["seen_ids"] = [f"rss:item-{index}" for index in range(500)]
    fitted = fit_state(state)
    assert len(render_state_issue(fitted)) <= 60000
    assert len(fitted["seen_ids"]) <= 400
    assert len(fitted["last_digest_body"]) < 100000


def test_select_botocore_pair():
    old, new, note = select_botocore_pair(["1.2.0", "1.1.9", "not-a-version"], None)
    assert (old, new) == ("1.1.9", "1.2.0")
    assert "1.1.9" in note and "1.2.0" in note

    old, new, _note = select_botocore_pair(["1.2.0", "1.1.9"], "1.2.0")
    assert old is None
    assert new == "1.2.0"

    old, new, _note = select_botocore_pair(["1.3.0", "1.2.0", "1.1.0"], "1.2.0")
    assert (old, new) == ("1.2.0", "1.3.0")
