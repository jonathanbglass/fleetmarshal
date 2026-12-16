"""One digest issue body. Candidates without a source URL are refused."""

from __future__ import annotations

from aws_change_tracker.items import collapse


def digest_title(day: str) -> str:
    return f"AWS change digest {day}"


def render_digest(
    *,
    day: str,
    run_at: str,
    dry_run: bool,
    cost_line: str,
    notes: list[str],
    considered: int,
    kept: int,
    candidates: list[dict],
    not_proposed: list[dict],
) -> str:
    mode = "dry-run" if dry_run else "live"
    lines = [
        f"# {digest_title(day)}",
        "",
        f"Run: {run_at}",
        f"Mode: {mode}",
        f"Estimated cost: {cost_line}",
        "",
        f"Considered {considered} items. Pass 1 kept {kept}. "
        f"Proposed {len(candidates)}. Not proposed {len(not_proposed)}.",
        "",
        "## Window",
        "",
    ]
    if notes:
        lines.extend(f"- {collapse(note, 300)}" for note in notes)
    else:
        lines.append("- No source notes.")
    lines.extend(["", "## Candidates", ""])
    if not candidates:
        lines.append("No enhancement candidates this run.")
    else:
        for candidate in candidates:
            lines.extend(_candidate_lines(candidate))
            lines.append("")
    lines.extend(["## Not proposed", ""])
    if not not_proposed:
        lines.append("Nothing was dropped.")
    else:
        for entry in not_proposed[:40]:
            fingerprint = entry.get("fingerprint") or "fmct:unknown"
            reason = collapse(str(entry.get("reason") or "dropped"), 240)
            lines.append(f"- `{fingerprint}` {reason}")
        if len(not_proposed) > 40:
            lines.append(f"- {len(not_proposed) - 40} more items were dropped.")
    lines.append("")
    return "\n".join(lines)


def _candidate_lines(candidate: dict) -> list[str]:
    source = str(candidate.get("source_url") or "").strip()
    if not source.startswith("https://"):
        raise ValueError("refusing to render a candidate without an https source URL")
    services = ", ".join(candidate.get("affected_services") or []) or "unspecified"
    related = ", ".join(candidate.get("related_checks") or []) or "none"
    fingerprint = candidate.get("fingerprint") or f"fmct:{candidate.get('item_id')}"
    title = collapse(str(candidate.get("title") or candidate.get("item_id") or "Untitled"), 180)
    return [
        f"- [ ] **{title}** (`{fingerprint}`)",
        f"  - Gap: {collapse(str(candidate.get('gap') or ''), 500)}",
        f"  - Proposal: {collapse(str(candidate.get('proposal') or ''), 500)}",
        f"  - Affected services: {services}",
        f"  - Related checks: {related}",
        f"  - Source: {source}",
    ]
