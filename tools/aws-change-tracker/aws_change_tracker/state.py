"""Cursor stored as JSON inside one GitHub issue body."""

from __future__ import annotations

import json
from datetime import datetime

STATE_START = "<!-- fmct-state:start -->"
STATE_END = "<!-- fmct-state:end -->"
MAX_STATE_CHARS = 60000
_VERSION = 1


def empty_state() -> dict:
    return {
        "version": _VERSION,
        "botocore_ref": None,
        "securityhub_ids": None,
        "config_ids": None,
        "rss_cursor": None,
        "pending": [],
        "seen_ids": [],
        "last_digest_title": "",
        "last_digest_body": "",
        "previous_digest_body": "",
    }


def parse_state_issue(body: str) -> dict:
    start = body.find(STATE_START)
    end = body.find(STATE_END)
    if start < 0 or end < start:
        return empty_state()
    raw = body[start + len(STATE_START) : end].strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return empty_state()
    if not isinstance(data, dict):
        return empty_state()
    state = empty_state()
    state.update(data)
    state["version"] = _VERSION
    return state


def render_state_issue(state: dict) -> str:
    fitted = fit_state(state)
    payload = json.dumps(fitted, indent=2, sort_keys=True)
    return (
        "Cursor for the maintainer AWS change tracker. "
        "The tracker updates this issue after a live run. "
        "Closing it makes the next live run take a new baseline.\n\n"
        f"{STATE_START}\n{payload}\n{STATE_END}\n"
    )


def fit_state(state: dict) -> dict:
    """Keep the issue body under GitHub's limit without dropping catalog ids."""
    fitted = {
        "version": _VERSION,
        "botocore_ref": state.get("botocore_ref"),
        "securityhub_ids": state.get("securityhub_ids"),
        "config_ids": state.get("config_ids"),
        "rss_cursor": state.get("rss_cursor"),
        "pending": [_compact_pending(item) for item in (state.get("pending") or [])][:40],
        "seen_ids": list(state.get("seen_ids") or [])[-400:],
        "last_digest_title": str(state.get("last_digest_title") or ""),
        "last_digest_body": str(state.get("last_digest_body") or "")[:20000],
        "previous_digest_body": str(state.get("previous_digest_body") or "")[:8000],
    }
    if len(render_unchecked(fitted)) <= MAX_STATE_CHARS:
        return fitted
    fitted["last_digest_body"] = fitted["last_digest_body"][:4000]
    fitted["previous_digest_body"] = fitted["previous_digest_body"][:2000]
    fitted["seen_ids"] = fitted["seen_ids"][-150:]
    if len(render_unchecked(fitted)) <= MAX_STATE_CHARS:
        return fitted
    fitted["pending"] = fitted["pending"][:10]
    for item in fitted["pending"]:
        item["summary"] = (item.get("summary") or "")[:120]
    fitted["last_digest_body"] = ""
    fitted["previous_digest_body"] = ""
    return fitted


def render_unchecked(state: dict) -> str:
    payload = json.dumps(state, indent=2, sort_keys=True)
    return f"{STATE_START}\n{payload}\n{STATE_END}\n"


def _compact_pending(item: dict) -> dict:
    return {
        "item_id": item.get("item_id"),
        "source": item.get("source"),
        "kind": item.get("kind"),
        "title": str(item.get("title") or "")[:180],
        "summary": str(item.get("summary") or "")[:240],
        "services": list(item.get("services") or [])[:8],
        "source_urls": list(item.get("source_urls") or [])[:4],
        "published": item.get("published"),
        "score": int(item.get("score") or 0),
    }


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def select_botocore_pair(tags: list[str], cursor: str | None) -> tuple[str | None, str | None, str]:
    """Pick the tag pair to diff.

    Returns (old_ref, new_ref, note). old_ref is None when there is nothing
    new to diff. new_ref is the cursor to store.
    """
    parsed = []
    for tag in tags:
        version = _version_tuple(tag)
        if version is not None:
            parsed.append((version, tag))
    parsed.sort(reverse=True)
    if not parsed:
        return None, None, "No botocore release tags were found."
    latest = parsed[0][1]
    cursor_version = _version_tuple(cursor or "")
    if cursor_version is not None:
        if cursor_version >= parsed[0][0]:
            return None, latest, f"botocore cursor {cursor} is already at the latest tag."
        return cursor, latest, f"botocore {cursor} to {latest}"
    if len(parsed) < 2:
        return None, latest, "Only one botocore tag is available, so the model cursor is baselined."
    previous = parsed[1][1]
    return previous, latest, f"First botocore diff is {previous} to {latest}."


def _version_tuple(tag: str) -> tuple[int, int, int] | None:
    parts = tag.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        return None
    return (int(parts[0]), int(parts[1]), int(parts[2]))
