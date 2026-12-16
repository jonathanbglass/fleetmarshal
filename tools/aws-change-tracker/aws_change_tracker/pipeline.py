"""Rank, cap, call both models, and build the digest. Network stays outside."""

from __future__ import annotations

from dataclasses import dataclass, field

from aws_change_tracker.xai import (
    PASS1_SYSTEM,
    PASS2_SYSTEM,
    ModelError,
    extract_json,
    pass1_user,
    pass2_user,
)
from aws_change_tracker.cost import CostReport
from aws_change_tracker.digest import render_digest
from aws_change_tracker.items import ChangeItem
from aws_change_tracker.names import SECURITY_WORDS, words
from aws_change_tracker.state import empty_state
from aws_change_tracker.verify import citation_allowed_for_item, normalize_citation

PASS1_BATCH = 10
PASS2_BATCH = 5
MAX_PENDING = 40


@dataclass
class PipelineResult:
    title_day: str
    digest: str
    next_state: dict
    cost_line: str
    candidates: list[dict] = field(default_factory=list)


def score_item(item: ChangeItem) -> int:
    if item.source in {"security-hub", "config"}:
        return 5
    if item.source == "api-model":
        return 4 if item.kind in {"new-parameter", "deprecation"} else 3
    text = f"{item.title} {item.summary}"
    hits = len(words(text) & SECURITY_WORDS)
    lowered = text.lower()
    if "security hub" in lowered or "block public" in lowered or "service control policy" in lowered:
        hits += 2
    return hits


def run_pipeline(
    items: list[ChangeItem],
    *,
    state: dict | None,
    catalog_text: str,
    cursor_update: dict,
    notes: list[str],
    day: str,
    run_at: str,
    dry_run: bool,
    max_items: int,
    pass1_model: str,
    pass2_model: str,
    pass1_max_tokens: int,
    pass2_max_tokens: int,
    invoker,
    verifier,
    duplicates,
) -> PipelineResult:
    """Filter `items` and return the digest plus the state a live run should save.

    `invoker(model_id, system, user, max_tokens)` returns an object with text,
    input_tokens, and output_tokens. `verifier(url, source_urls)` returns bool.
    `duplicates(fingerprint)` returns a short reason string, or None.
    A model that returns unusable JSON raises ModelError and the caller must
    not save `next_state`.
    """
    current = empty_state()
    if state:
        current.update(state)
    pending_items = [ChangeItem.from_dict(raw) for raw in (current.get("pending") or [])]
    seen = {str(item_id) for item_id in (current.get("seen_ids") or [])}
    merged = _dedupe_items(pending_items + list(items))
    merged = [item for item in merged if item.item_id not in seen]
    for item in merged:
        item.score = score_item(item)

    ranked = sorted(merged, key=lambda item: (-item.score, item.item_id))
    selected = ranked[: max(0, max_items)]
    overflow = ranked[max(0, max_items) :]
    pending_all = [item for item in overflow if item.score > 0]
    pending = pending_all[:MAX_PENDING]
    pending_dropped = pending_all[MAX_PENDING:]
    discarded = [item for item in overflow if item.score <= 0]

    not_proposed: list[dict] = [
        {
            "fingerprint": item.fingerprint(),
            "reason": "over the item cap and no security keyword, so it was not sent to the model",
        }
        for item in discarded
    ]
    not_proposed.extend(
        {
            "fingerprint": item.fingerprint(),
            "reason": "pending queue is full, so this item will not be retried",
        }
        for item in pending_dropped
    )

    fresh: list[ChangeItem] = []
    for item in selected:
        hit = duplicates(item.fingerprint())
        if hit:
            not_proposed.append({"fingerprint": item.fingerprint(), "reason": f"duplicate of {hit}"})
            seen.add(item.item_id)
        else:
            fresh.append(item)

    cost = CostReport(pass1_model=pass1_model, pass2_model=pass2_model)
    kept, pass1_drops = _pass1(
        fresh,
        invoker=invoker,
        model_id=pass1_model,
        max_tokens=pass1_max_tokens,
        cost=cost,
    )
    for item, reason in pass1_drops:
        not_proposed.append({"fingerprint": item.fingerprint(), "reason": reason})
        seen.add(item.item_id)

    candidates, rejected = _pass2(
        kept,
        catalog_text=catalog_text,
        invoker=invoker,
        model_id=pass2_model,
        max_tokens=pass2_max_tokens,
        cost=cost,
        verifier=verifier,
    )
    for item, reason in rejected:
        not_proposed.append({"fingerprint": item.fingerprint(), "reason": reason})
        seen.add(item.item_id)
    for candidate in candidates:
        seen.add(candidate["item_id"])
    for item in discarded:
        seen.add(item.item_id)
    for item in pending_dropped:
        seen.add(item.item_id)

    cost_line = cost.log_line()
    digest = render_digest(
        day=day,
        run_at=run_at,
        dry_run=dry_run,
        cost_line=cost_line,
        notes=list(notes),
        considered=len(fresh),
        kept=len(kept),
        candidates=candidates,
        not_proposed=not_proposed,
    )
    next_state = _next_state(
        current,
        cursor_update=cursor_update,
        pending=pending,
        seen_ids=sorted(seen),
        day=day,
        digest=digest,
    )
    return PipelineResult(
        title_day=day,
        digest=digest,
        next_state=next_state,
        cost_line=cost_line,
        candidates=candidates,
    )


def _pass1(items, *, invoker, model_id, max_tokens, cost):
    if not items:
        return [], []
    keep: set[str] = set()
    reasons: dict[str, str] = {}
    by_id = {item.item_id: item for item in items}
    for batch in _chunks(items, PASS1_BATCH):
        payload = [item.to_dict() for item in batch]
        reply = invoker(model_id, PASS1_SYSTEM, pass1_user(payload), max_tokens)
        cost.add_pass1(reply.input_tokens, reply.output_tokens)
        parsed = extract_json(reply.text)
        for item_id in parsed.get("keep") or []:
            keep.add(str(item_id))
        for row in parsed.get("drop") or []:
            if not isinstance(row, dict):
                continue
            item_id = str(row.get("id") or "")
            if item_id:
                reasons[item_id] = str(row.get("reason") or "dropped by pass 1")
    kept = []
    dropped = []
    for item_id, item in by_id.items():
        if item_id in keep:
            kept.append(item)
        else:
            dropped.append((item, reasons.get(item_id) or "not kept by pass 1"))
    kept.sort(key=lambda item: item.item_id)
    return kept, dropped


def _pass2(items, *, catalog_text, invoker, model_id, max_tokens, cost, verifier):
    if not items:
        return [], []
    by_id = {item.item_id: item for item in items}
    accepted: dict[str, dict] = {}
    rejected: dict[str, str] = {}
    for batch in _chunks(items, PASS2_BATCH):
        payload = [item.to_dict() for item in batch]
        reply = invoker(model_id, PASS2_SYSTEM, pass2_user(catalog_text, payload), max_tokens)
        cost.add_pass2(reply.input_tokens, reply.output_tokens)
        parsed = extract_json(reply.text)
        mentioned: set[str] = set()
        for raw in parsed.get("candidates") or []:
            if not isinstance(raw, dict):
                continue
            item_id = str(raw.get("item_id") or "")
            item = by_id.get(item_id)
            if item is None:
                continue
            mentioned.add(item_id)
            candidate, reason = _validate_candidate(raw, item, verifier)
            if candidate is None:
                rejected[item_id] = reason
            else:
                accepted[item_id] = candidate
                rejected.pop(item_id, None)
        for item in batch:
            if item.item_id not in mentioned and item.item_id not in accepted:
                rejected.setdefault(item.item_id, "pass 2 returned no candidate")
    candidates = [accepted[key] for key in sorted(accepted)]
    rejected_items = [(by_id[key], rejected[key]) for key in sorted(rejected) if key not in accepted]
    return candidates, rejected_items


def _validate_candidate(raw: dict, item: ChangeItem, verifier) -> tuple[dict | None, str]:
    title = str(raw.get("title") or "").strip()
    gap = str(raw.get("gap") or "").strip()
    proposal = str(raw.get("proposal") or "").strip()
    source_url = normalize_citation(str(raw.get("source_url") or ""))
    if not title or not gap or not proposal:
        return None, "pass 2 omitted the gap, the proposal, or the title"
    if not citation_allowed_for_item(source_url, item.source_urls):
        return None, "dropped because the source URL was missing or was not one of the item URLs"
    if not verifier(source_url, item.source_urls):
        return None, "dropped because the source URL did not resolve"
    services = _string_list(raw.get("affected_services"))
    related = _string_list(raw.get("related_checks"))
    return (
        {
            "item_id": item.item_id,
            "title": title,
            "gap": gap,
            "proposal": proposal,
            "affected_services": services,
            "related_checks": related,
            "source_url": source_url,
            "fingerprint": item.fingerprint(),
        },
        "",
    )


def _next_state(current, *, cursor_update, pending, seen_ids, day, digest) -> dict:
    from aws_change_tracker.digest import digest_title

    title = digest_title(day)
    previous_title = str(current.get("last_digest_title") or "")
    if previous_title and previous_title != title:
        previous_body = str(current.get("last_digest_body") or "")
    else:
        previous_body = str(current.get("previous_digest_body") or "")
    state = empty_state()
    state.update(current)
    for key in ("botocore_ref", "securityhub_ids", "config_ids", "rss_cursor"):
        if key in cursor_update and cursor_update[key] is not None:
            state[key] = cursor_update[key]
    state["pending"] = [item.to_dict() for item in pending]
    prior = [item_id for item_id in (current.get("seen_ids") or []) if item_id in set(seen_ids)]
    prior_set = set(prior)
    added = [item_id for item_id in seen_ids if item_id not in prior_set]
    state["seen_ids"] = (prior + added)[-400:]
    state["last_digest_title"] = title
    state["last_digest_body"] = digest[:20000]
    state["previous_digest_body"] = previous_body[:8000]
    return state


def _dedupe_items(items: list[ChangeItem]) -> list[ChangeItem]:
    found: dict[str, ChangeItem] = {}
    for item in items:
        found[item.item_id] = item
    return list(found.values())


def _chunks(items, size: int):
    step = max(1, size)
    for index in range(0, len(items), step):
        yield items[index : index + step]


def _string_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


def previous_digest_text(state: dict, day: str) -> str:
    """Body to search for duplicates. Ignore the digest this run will replace."""
    from aws_change_tracker.digest import digest_title

    title = digest_title(day)
    if str(state.get("last_digest_title") or "") == title:
        return str(state.get("previous_digest_body") or "")
    return str(state.get("last_digest_body") or "")
