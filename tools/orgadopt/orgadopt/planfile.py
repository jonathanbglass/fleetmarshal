"""Local adoption plan JSON. No credentials are stored."""
import json
from datetime import datetime, timezone
from pathlib import Path

from adoption_lib.analysis import (
    analyze_adoption,
    build_remediation,
    build_waves,
    summarize_findings,
)


def now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def new_plan():
    stamp = now_iso()
    return {
        "schemaVersion": 1,
        "tool": "orgadopt",
        "createdAt": stamp,
        "updatedAt": stamp,
        "mode": "quarantine",
        "landingOuName": None,
        "landingOuId": None,
        "quarantinePolicyId": None,
        "mapping": {},
        "scope": {"type": "org", "accountIds": []},
        "source": {},
        "destination": {},
        "findings": [],
        "findingsSummary": {},
        "waves": [],
        "accountResults": {},
        "remediation": {},
        "preparePreview": None,
        "events": [],
        "status": "new",
    }


def load_plan(path):
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(path)
    with file_path.open() as handle:
        return json.load(handle)


def save_plan(path, plan):
    file_path = Path(path)
    if file_path.parent and str(file_path.parent) not in ("", "."):
        file_path.parent.mkdir(parents=True, exist_ok=True)
    plan["updatedAt"] = now_iso()
    payload = json.dumps(plan, indent=2) + "\n"
    temporary = file_path.with_suffix(file_path.suffix + ".tmp")
    temporary.write_text(payload)
    temporary.replace(file_path)
    return file_path


def append_event(plan, message):
    events = list(plan.get("events") or [])
    events.append({"ts": now_iso(), "message": message})
    plan["events"] = events[-200:]


def refresh_plan(plan):
    """Recompute findings, waves, and the remediation report from stored snapshots."""
    source = plan.get("source") or {}
    dest = plan.get("destination") or {}
    source_snap = source.get("snapshot") or {}
    dest_snap = dest.get("snapshot") or {}
    if not source_snap or not dest_snap:
        raise ValueError("Plan has no snapshots. Run discover first.")
    scope = plan.get("scope") or {"type": "org", "accountIds": []}
    selected = scope.get("accountIds") if scope.get("type") == "accounts" else None
    source_ct = bool((source.get("controlTower") or {}).get("organization"))
    dest_ct = bool((dest.get("controlTower") or {}).get("organization"))
    findings = analyze_adoption(
        dest_snap,
        source_snap,
        selected_account_ids=selected,
        mode=plan.get("mode") or "quarantine",
        master_is_control_tower=dest_ct,
        source_is_control_tower=source_ct,
        source_mgmt_account_id=source_snap.get("managementAccountId"),
        master_adoption_iam=True,
        source_adoption_iam=True,
    )
    plan["findings"] = findings
    plan["findingsSummary"] = summarize_findings(findings)
    ct_ids = (source.get("controlTower") or {}).get("accountIds") or []
    plan["waves"] = build_waves(
        source_snap,
        scope=scope,
        source_is_control_tower=source_ct,
        master_is_control_tower=dest_ct,
        control_tower_account_ids=None if (source_ct or dest_ct) else ct_ids,
    )
    plan["remediation"] = build_remediation(
        dest_snap,
        source_snap,
        findings,
        mode=plan.get("mode") or "quarantine",
        mapping=plan.get("mapping") or {},
        landing_ou_name=plan.get("landingOuName") or "Imported",
    )
    blocked = (plan["findingsSummary"] or {}).get("blocker", 0) > 0
    if plan.get("landingOuId"):
        plan["status"] = "prepared-blocked" if blocked else "prepared"
    else:
        plan["status"] = "blocked" if blocked else "ready"
    return plan
