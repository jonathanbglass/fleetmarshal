"""Fetch AWS sources. Callers can inject fakes; the defaults use the network."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from aws_change_tracker.diff_models import diff_service_models
from aws_change_tracker.feeds import (
    CONFIG_PAGE,
    SECURITYHUB_PAGE,
    WHATS_NEW_FEED,
    catalog_delta,
    parse_config_rules,
    parse_rss,
    parse_securityhub,
)
from aws_change_tracker.items import ChangeItem
from aws_change_tracker.state import parse_iso, select_botocore_pair

_SOURCE_COUNT = 4


@dataclass
class Collection:
    items: list[ChangeItem] = field(default_factory=list)
    cursor_update: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def fatal(self) -> str | None:
        if len(self.errors) >= _SOURCE_COUNT:
            return "; ".join(self.errors)
        return None


def collect(
    *,
    state: dict,
    now: datetime,
    lookback_days: int,
    list_tags,
    diff_refs,
    fetch_text,
) -> Collection:
    """Collect new items and the cursor values a successful live run should store.

    `list_tags()` returns botocore tag names. `diff_refs(old, new)` returns
    model ChangeItems. `fetch_text(url)` returns a response body. A failed
    source is recorded and its cursor is left unchanged.
    """
    result = Collection()
    _botocore(result, state, list_tags=list_tags, diff_refs=diff_refs)
    _securityhub(result, state, fetch_text=fetch_text)
    _config_rules(result, state, fetch_text=fetch_text)
    _rss(result, state, now=now, lookback_days=lookback_days, fetch_text=fetch_text)
    return result


def _botocore(result: Collection, state: dict, *, list_tags, diff_refs) -> None:
    try:
        tags = list(list_tags())
        old, new, note = select_botocore_pair(tags, state.get("botocore_ref"))
        if note:
            result.notes.append(note)
        if old and new and old != new:
            result.items.extend(diff_refs(old, new))
        if new:
            result.cursor_update["botocore_ref"] = new
    except Exception as exc:
        result.errors.append(f"botocore: {exc}")
        result.notes.append(f"botocore source failed: {exc}")


def _securityhub(result: Collection, state: dict, *, fetch_text) -> None:
    try:
        rows = parse_securityhub(fetch_text(SECURITYHUB_PAGE))
        previous = state.get("securityhub_ids")
        previous_ids = set(previous) if isinstance(previous, list) else None
        changes, ids = catalog_delta(
            previous_ids,
            rows,
            source="security-hub",
            id_prefix="securityhub",
            page_url=SECURITYHUB_PAGE,
            added_kind="new-control",
            removed_kind="removed-control",
            added_title="New Security Hub control {control_id}: {title}",
            removed_title="Security Hub control {control_id} was removed",
        )
        result.items.extend(changes)
        result.cursor_update["securityhub_ids"] = ids
        if previous_ids is None:
            result.notes.append(f"Security Hub baseline stored ({len(ids)} controls).")
        else:
            result.notes.append(f"Security Hub control changes: {len(changes)}.")
    except Exception as exc:
        result.errors.append(f"security-hub: {exc}")
        result.notes.append(f"Security Hub source failed: {exc}")


def _config_rules(result: Collection, state: dict, *, fetch_text) -> None:
    try:
        rows = parse_config_rules(fetch_text(CONFIG_PAGE))
        previous = state.get("config_ids")
        previous_ids = set(previous) if isinstance(previous, list) else None
        changes, ids = catalog_delta(
            previous_ids,
            rows,
            source="config",
            id_prefix="config",
            page_url=CONFIG_PAGE,
            added_kind="new-rule",
            removed_kind="removed-rule",
            added_title="New AWS Config managed rule {control_id}",
            removed_title="AWS Config managed rule {control_id} was removed",
        )
        result.items.extend(changes)
        result.cursor_update["config_ids"] = ids
        if previous_ids is None:
            result.notes.append(f"AWS Config baseline stored ({len(ids)} managed rules).")
        else:
            result.notes.append(f"AWS Config managed rule changes: {len(changes)}.")
    except Exception as exc:
        result.errors.append(f"config: {exc}")
        result.notes.append(f"AWS Config source failed: {exc}")


def _rss(result: Collection, state: dict, *, now, lookback_days, fetch_text) -> None:
    try:
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        cursor = parse_iso(state.get("rss_cursor"))
        items, newest = parse_rss(
            fetch_text(WHATS_NEW_FEED),
            cursor=cursor,
            now=now,
            lookback_days=lookback_days,
        )
        result.items.extend(items)
        if newest is not None:
            result.cursor_update["rss_cursor"] = newest.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            result.notes.append(f"What's New items in window: {len(items)}.")
        elif cursor is None:
            result.cursor_update["rss_cursor"] = now.astimezone(timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            result.notes.append("What's New lookback contained no items. Cursor set to this run.")
        else:
            result.notes.append("What's New had no items after the cursor.")
    except Exception as exc:
        result.errors.append(f"whats-new: {exc}")
        result.notes.append(f"What's New source failed: {exc}")


def diff_refs_from_trees(old_root, new_root, old_ref: str, new_ref: str):
    """Adapter used by tests that already have model directories on disk."""
    return diff_service_models(old_root, new_root, old_ref=old_ref, new_ref=new_ref)
