"""orgadopt command line.

Dry-run is the default for prepare and execute. Real AWS changes require
``--apply`` and ``--confirm`` set to the destination management account id.
"""
import argparse
import json
import sys
from pathlib import Path

from orgadopt import __version__
from orgadopt.credentials import (
    caller_account_id,
    list_landing_zones,
    member_org_client,
    org_client,
    session_for,
)


def _bootstrap_backend():
    override = __import__("os").environ.get("ORGADOPT_BACKEND")
    if override:
        backend = Path(override)
    else:
        backend = None
        for parent in Path(__file__).resolve().parents:
            candidate = parent / "backend" / "adoption_lib" / "__init__.py"
            if candidate.is_file():
                backend = candidate.parents[1]
                break
    if backend is None or not (backend / "adoption_lib" / "__init__.py").is_file():
        sys.stderr.write(
            "error: cannot find backend/adoption_lib. Run orgadopt from a FleetMarshal "
            "checkout, or set ORGADOPT_BACKEND to the backend directory.\n"
        )
        raise SystemExit(2)
    backend_str = str(backend)
    if backend_str not in sys.path:
        sys.path.insert(0, backend_str)


_bootstrap_backend()

from adoption_lib.analysis import dest_ou_for_account  # noqa: E402
from adoption_lib.awsops import (  # noqa: E402
    TERMINAL_ACCOUNT_STATUSES,
    collect_policies,
    detect_control_tower,
    discover_organization,
    migrate_account,
    prepare_landing,
)
from adoption_lib.report import render_markdown, report_document  # noqa: E402
from orgadopt.planfile import append_event, load_plan, new_plan, refresh_plan, save_plan  # noqa: E402

MODES = ("quarantine", "mirror-source", "inherit-master")


class CliError(Exception):
    def __init__(self, message, code=2):
        super().__init__(message)
        self.code = code


def _snapshot_side(session, landing_zones):
    org = org_client(session)
    sts = session.client("sts")
    snapshot = discover_organization(org, sts)
    policies, attachments = collect_policies(org, snapshot.get("structure") or [])
    snapshot["policies"] = policies
    snapshot["attachments"] = attachments
    snapshot["capturedAt"] = __import__("orgadopt.planfile", fromlist=["now_iso"]).now_iso()
    control_tower = detect_control_tower(snapshot, landing_zones=landing_zones)
    return snapshot, control_tower


def _side_config(args, plan, side):
    stored = (plan or {}).get("source" if side == "source" else "destination") or {}
    prefix = "source" if side == "source" else "dest"
    profile = getattr(args, f"{prefix}_profile", None) or stored.get("profile")
    role_arn = getattr(args, f"{prefix}_role_arn", None) or stored.get("roleArn")
    external_id = getattr(args, f"{prefix}_external_id", None)
    if stored.get("usesExternalId") and role_arn and not external_id:
        raise CliError(
            f"Pass --{prefix}-external-id again. The external id is not saved in the plan file."
        )
    if not profile and not role_arn:
        raise CliError(f"Provide --{prefix}-profile or --{prefix}-role-arn.")
    return profile, role_arn, external_id


def _open_session(args, plan, side):
    profile, role_arn, external_id = _side_config(args, plan, side)
    try:
        session = session_for(profile, role_arn, external_id, region=args.region)
        account_id = caller_account_id(session)
    except Exception as exc:
        raise CliError(f"Could not open the {side} AWS session: {exc}", code=1) from exc
    return session, account_id, profile, role_arn, bool(external_id or (plan or {}).get(
        "source" if side == "source" else "destination", {}
    ).get("usesExternalId"))


def _require_plan(path):
    try:
        return load_plan(path)
    except FileNotFoundError as exc:
        raise CliError(f"Plan file not found: {path}. Run discover first.") from exc
    except json.JSONDecodeError as exc:
        raise CliError(f"Plan file is not valid JSON: {path} ({exc})") from exc


def _dest_account_id(plan):
    dest = plan.get("destination") or {}
    snap = dest.get("snapshot") or {}
    return dest.get("accountId") or snap.get("managementAccountId")


def _dry_run(args):
    if args.apply and getattr(args, "dry_run", False):
        raise CliError("Pass either --apply or --dry-run, not both.")
    return not args.apply


def _require_confirm(args, plan):
    if not args.apply:
        return
    expected = _dest_account_id(plan)
    if not expected:
        raise CliError("Destination management account id is missing. Run discover first.")
    if not args.confirm:
        raise CliError(
            "Refusing to change AWS. Re-run with "
            f"--apply --confirm {expected} "
            "(the destination management account id)."
        )
    if str(args.confirm) != str(expected):
        raise CliError(
            f"Refusing to change AWS. --confirm must be the destination management account id {expected}."
        )


def _print_blockers(plan):
    blockers = [f for f in (plan.get("findings") or []) if f.get("severity") == "blocker"]
    summary = plan.get("findingsSummary") or {}
    print(
        "Findings: "
        f"blocker {summary.get('blocker', 0)}, "
        f"high {summary.get('high', 0)}, "
        f"medium {summary.get('medium', 0)}, "
        f"info {summary.get('info', 0)}"
    )
    if not blockers:
        print("No blocker findings.")
        return blockers
    print("Blockers:")
    for finding in blockers:
        account = finding.get("accountId") or "org"
        print(f"  - {finding.get('code')} [{account}] {finding.get('title')}")
        if finding.get("detail"):
            print(f"    {finding['detail']}")
    return blockers


def _guard_apply_blockers(args, plan):
    if not args.apply:
        return
    blockers = [f for f in (plan.get("findings") or []) if f.get("severity") == "blocker"]
    if blockers and not getattr(args, "acknowledge_blockers", False):
        _print_blockers(plan)
        raise CliError(
            "Refusing to change AWS while blocker findings remain. "
            "Read the report, fix or accept them, then pass --acknowledge-blockers with --apply."
        )


def cmd_discover(args):
    plan = new_plan()
    if Path(args.plan).is_file():
        plan = _require_plan(args.plan)
    source_session, source_account, source_profile, source_role, source_ext = _open_session(args, plan, "source")
    dest_session, dest_account, dest_profile, dest_role, dest_ext = _open_session(args, plan, "dest")
    if source_account == dest_account:
        raise CliError(
            "Source and destination resolved to the same AWS account "
            f"({source_account}). Use two management account profiles."
        )
    print(f"Discovering source management account {source_account} (read-only)...")
    source_snap, source_ct = _snapshot_side(source_session, list_landing_zones(source_session))
    print(f"Discovering destination management account {dest_account} (read-only)...")
    dest_snap, dest_ct = _snapshot_side(dest_session, list_landing_zones(dest_session))
    if source_snap.get("awsOrgId") and source_snap.get("awsOrgId") == dest_snap.get("awsOrgId"):
        raise CliError("Source and destination are the same organization. Nothing to migrate.")

    kept_landing = plan.get("landingOuId")
    kept_mapping = plan.get("mapping") or {}
    plan["mode"] = args.mode or plan.get("mode") or "quarantine"
    org_label = source_snap.get("awsOrgId") or source_account
    if args.landing_ou_name:
        plan["landingOuName"] = args.landing_ou_name.strip()
    elif not plan.get("landingOuName"):
        plan["landingOuName"] = f"Imported - {org_label}"
    plan["source"] = {
        "profile": source_profile,
        "roleArn": source_role,
        "usesExternalId": source_ext,
        "accountId": source_account,
        "snapshot": source_snap,
        "controlTower": source_ct,
    }
    plan["destination"] = {
        "profile": dest_profile,
        "roleArn": dest_role,
        "usesExternalId": dest_ext,
        "accountId": dest_account,
        "snapshot": dest_snap,
        "controlTower": dest_ct,
    }
    if kept_landing:
        plan["landingOuId"] = kept_landing
        plan["mapping"] = kept_mapping
    refresh_plan(plan)
    append_event(plan, "discover completed")
    save_plan(args.plan, plan)
    members = sum(1 for w in plan["waves"] for _ in (w.get("accountIds") or []))
    print(f"Wrote {args.plan}")
    print(f"Source org {source_snap.get('awsOrgId') or source_snap.get('organizationId')} "
          f"management {source_account}")
    print(f"Destination org {dest_snap.get('awsOrgId') or dest_snap.get('organizationId')} "
          f"management {dest_account}")
    print(f"Member accounts in waves: {members}. Landing OU name: {plan['landingOuName']}")
    if source_ct.get("organization") or dest_ct.get("organization"):
        print("Control Tower signal found. Those accounts are in a manual wave.")
    _print_blockers(plan)
    print("Next, stay read-only: orgadopt analyze, then orgadopt report.")
    print("prepare and execute default to dry-run. They do not change AWS until you pass --apply.")
    return 0


def cmd_analyze(args):
    plan = _require_plan(args.plan)
    if args.mode:
        plan["mode"] = args.mode
    if args.accounts:
        ids = [part.strip() for part in args.accounts.split(",") if part.strip()]
        plan["scope"] = {"type": "accounts", "accountIds": ids}
    elif args.all_accounts:
        plan["scope"] = {"type": "org", "accountIds": []}
    try:
        refresh_plan(plan)
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    append_event(plan, f"analyze mode={plan.get('mode')}")
    save_plan(args.plan, plan)
    print(f"Mode: {plan.get('mode')}")
    print(f"Status: {plan.get('status')}")
    _print_blockers(plan)
    print(f"Updated {args.plan}")
    return 0


def cmd_report(args):
    plan = _require_plan(args.plan)
    try:
        refresh_plan(plan)
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    markdown = render_markdown(plan)
    document = report_document(plan)
    plan_path = Path(args.plan)
    md_path = Path(args.out) if args.out else plan_path.with_name(plan_path.stem + "-report.md")
    json_path = Path(args.json_out) if args.json_out else plan_path.with_name(plan_path.stem + "-report.json")
    md_path.write_text(markdown)
    json_path.write_text(json.dumps(document, indent=2) + "\n")
    append_event(plan, f"report wrote {md_path.name}")
    save_plan(args.plan, plan)
    print(f"Wrote {md_path}")
    print(f"Wrote {json_path}")
    print("This report is read-only. No AWS changes were made.")
    return 0


def _attach_quarantine(args, plan):
    if args.attach_quarantine_scp and args.no_attach_quarantine_scp:
        raise CliError("Pass only one of --attach-quarantine-scp and --no-attach-quarantine-scp.")
    if args.no_attach_quarantine_scp:
        return False
    if args.attach_quarantine_scp:
        return True
    return (plan.get("mode") or "quarantine") == "quarantine"


def cmd_prepare(args):
    plan = _require_plan(args.plan)
    try:
        refresh_plan(plan)
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    dry_run = _dry_run(args)
    _require_confirm(args, plan)
    _guard_apply_blockers(args, plan)
    dest_session, _, _, _, _ = _open_session(args, plan, "dest")
    dest_snap = (plan.get("destination") or {}).get("snapshot") or {}
    source_snap = (plan.get("source") or {}).get("snapshot") or {}
    root = None
    for node in dest_snap.get("structure") or []:
        if node.get("type") == "ROOT":
            root = node.get("id")
            break
    if root is None and dest_snap.get("structure"):
        root = dest_snap["structure"][0].get("id")
    attach = _attach_quarantine(args, plan)
    print("prepare dry-run (read-only)." if dry_run else "prepare apply: creating OUs in the destination organization.")
    try:
        prepared = prepare_landing(
            org_client(dest_session),
            master_root=root,
            landing_name=plan.get("landingOuName") or "Imported",
            source_structure=source_snap.get("structure") or [],
            mirror_ous=args.mirror_ous,
            attach_quarantine=attach,
            dry_run=dry_run,
        )
    except Exception as exc:
        raise CliError(f"prepare failed: {exc}", code=1) from exc
    plan["preparePreview"] = prepared
    if not dry_run:
        plan["landingOuId"] = prepared.get("landingOuId")
        plan["mapping"] = prepared.get("mapping") or {}
        plan["quarantinePolicyId"] = prepared.get("quarantinePolicyId")
        refresh_plan(plan)
        append_event(plan, f"prepare applied landing OU {plan.get('landingOuId')}")
    else:
        append_event(plan, "prepare dry-run")
    save_plan(args.plan, plan)
    for action in prepared.get("actions") or []:
        verb = "would" if action.get("dryRun") and action.get("action") == "create" else action.get("action")
        ident = action.get("id") or "(new)"
        print(f"  {verb}: {action.get('name') or action.get('api')} id={ident} parent={action.get('parentId') or action.get('targetId') or ''}")
    if prepared.get("landingOuId"):
        print(f"Landing OU: {prepared['landingOuId']}")
    elif dry_run:
        print(
            "Landing OU is not created yet. Re-run with "
            f"--apply --confirm {_dest_account_id(plan)} "
            "(destination management account id)."
        )
    if dry_run and any(f.get("severity") == "blocker" for f in (plan.get("findings") or [])):
        print("Blockers are still open. --apply also needs --acknowledge-blockers.")
    print(f"Updated {args.plan}")
    return 0


def _selected_waves(plan, wave_id):
    waves = plan.get("waves") or []
    if not wave_id:
        return waves
    match = [wave for wave in waves if wave.get("id") == wave_id]
    if not match:
        known = ", ".join(wave.get("id") or "?" for wave in waves) or "(none)"
        raise CliError(f"Wave {wave_id} not found. Known waves: {known}")
    return match


def cmd_execute(args):
    plan = _require_plan(args.plan)
    try:
        refresh_plan(plan)
    except ValueError as exc:
        raise CliError(str(exc)) from exc
    dry_run = _dry_run(args)
    _require_confirm(args, plan)
    _guard_apply_blockers(args, plan)
    if args.apply and not plan.get("landingOuId"):
        raise CliError("Landing OU is missing. Run prepare --apply before execute --apply.")
    source_session, _, _, _, _ = _open_session(args, plan, "source")
    dest_session, _, _, _, _ = _open_session(args, plan, "dest")
    source_org = org_client(source_session)
    dest_org = org_client(dest_session)
    source_snap = (plan.get("source") or {}).get("snapshot") or {}
    dest_snap = (plan.get("destination") or {}).get("snapshot") or {}
    source_mgmt = source_snap.get("managementAccountId") or (plan.get("source") or {}).get("accountId")
    dest_root = None
    for node in dest_snap.get("structure") or []:
        if node.get("type") == "ROOT":
            dest_root = node.get("id")
            break
    ct_accounts = set(((plan.get("source") or {}).get("controlTower") or {}).get("accountIds") or [])
    org_is_ct = bool(((plan.get("source") or {}).get("controlTower") or {}).get("organization")) or bool(
        ((plan.get("destination") or {}).get("controlTower") or {}).get("organization")
    )

    def member_factory(account_id):
        return member_org_client(source_session, account_id, args.member_role_name)

    print("execute dry-run (read-only). No invites, removals, accepts, or moves." if dry_run
          else "execute apply: inviting, removing, accepting, and moving accounts.")
    if args.apply and args.acknowledge_blockers:
        print("Blockers acknowledged on the command line.")
    exit_code = 0
    results = dict(plan.get("accountResults") or {})
    for wave in _selected_waves(plan, args.wave):
        account_ids = list(wave.get("accountIds") or [])
        manual = wave.get("status") == "needs_manual_ct" or wave.get("id") == "wave-ct"
        print(f"Wave {wave.get('id')}: {wave.get('label')} ({len(account_ids)} accounts)")
        if manual and not args.include_control_tower:
            print("  skipped: Control Tower wave. Unmanage those accounts, then pass --include-control-tower.")
            for account_id in account_ids:
                previous = results.get(account_id) or {}
                if previous.get("status") in TERMINAL_ACCOUNT_STATUSES:
                    continue
                results[account_id] = {
                    "accountId": account_id,
                    "status": "skipped_control_tower",
                    "retryable": False,
                    "reason": "Control Tower wave was not included.",
                }
            continue
        for account_id in account_ids:
            if str(account_id) == str(source_mgmt):
                results[account_id] = {
                    "accountId": account_id,
                    "status": "skipped",
                    "retryable": False,
                    "reason": "Source management account cannot join another organization.",
                }
                print(f"  {account_id}: skipped (source management account)")
                continue
            previous = results.get(account_id) or {}
            if previous.get("status") in TERMINAL_ACCOUNT_STATUSES and not args.retry_succeeded:
                print(f"  {account_id}: already {previous.get('status')}")
                continue
            dest_ou = dest_ou_for_account(
                source_snap.get("structure") or [],
                plan.get("mapping") or {},
                account_id,
                plan.get("landingOuId"),
            )
            is_ct = manual or org_is_ct or account_id in ct_accounts
            outcome = migrate_account(
                source_org,
                dest_org,
                account_id,
                dest_ou_id=dest_ou,
                source_mgmt_account_id=source_mgmt,
                dest_root_id=dest_root,
                dry_run=dry_run,
                is_control_tower=is_ct,
                include_control_tower=args.include_control_tower or not is_ct,
                member_client_factory=None if dry_run else member_factory,
                plan_label=Path(args.plan).name,
                accept_attempts=args.accept_attempts,
            )
            results[account_id] = outcome
            detail = outcome.get("error") or outcome.get("reason") or ""
            print(f"  {account_id}: {outcome.get('status')} {detail}".rstrip())
            for action in outcome.get("actions") or []:
                print(f"    - {action.get('api')}{' (dry-run)' if action.get('dryRun') else ''}")
            if outcome.get("status") in ("failed", "awaiting_accept"):
                exit_code = 3
    plan["accountResults"] = results
    if dry_run:
        append_event(plan, "execute dry-run")
    else:
        append_event(plan, "execute apply")
        failed = [aid for aid, row in results.items() if row.get("status") in ("failed", "awaiting_accept")]
        if not failed:
            plan["status"] = "completed"
        else:
            plan["status"] = "incomplete"
    save_plan(args.plan, plan)
    print(f"Updated {args.plan}")
    if exit_code == 3:
        print("Some accounts were not finished. Re-run the same execute command. Finished accounts are skipped.")
    elif dry_run:
        extra = ""
        if any(f.get("severity") == "blocker" for f in (plan.get("findings") or [])):
            extra = " --acknowledge-blockers"
        print(
            "Dry-run only. To make changes: "
            f"orgadopt execute --apply --confirm {_dest_account_id(plan)}{extra} --plan {args.plan}"
        )
    return exit_code


def _add_credential_args(parser):
    parser.add_argument("--source-profile", help="AWS profile for the source management account")
    parser.add_argument("--dest-profile", help="AWS profile for the destination management account")
    parser.add_argument("--source-role-arn", help="Role to assume in the source account after the profile (or default chain)")
    parser.add_argument("--dest-role-arn", help="Role to assume in the destination account after the profile (or default chain)")
    parser.add_argument("--source-external-id", help="External ID for the source role. Not written to the plan file.")
    parser.add_argument("--dest-external-id", help="External ID for the destination role. Not written to the plan file.")
    parser.add_argument("--region", help="Home region for STS. Organizations calls always use us-east-1.")
    parser.add_argument("--plan", default="orgadopt-plan.json", help="Local plan JSON path (default: ./orgadopt-plan.json)")


def build_parser():
    parser = argparse.ArgumentParser(
        prog="orgadopt",
        description=(
            "Move member accounts from one AWS Organization into another. "
            "Same adoption engine as FleetMarshal Migrate. "
            "Discover, analyze, and report are read-only. "
            "prepare and execute dry-run unless you pass --apply and --confirm."
        ),
    )
    parser.add_argument("--version", action="version", version=f"orgadopt {__version__}")
    common = argparse.ArgumentParser(add_help=False)
    _add_credential_args(common)
    sub = parser.add_subparsers(dest="command", required=True)

    discover = sub.add_parser("discover", parents=[common], help="Read both organizations and write a local plan")
    discover.add_argument("--mode", choices=MODES, default="quarantine")
    discover.add_argument("--landing-ou-name", help="Destination OU that will hold imported accounts")
    discover.set_defaults(func=cmd_discover)

    analyze = sub.add_parser("analyze", parents=[common], help="Recompute findings for a mode or an account subset")
    analyze.add_argument("--mode", choices=MODES)
    analyze.add_argument("--accounts", help="Comma-separated member account ids to include")
    analyze.add_argument("--all-accounts", action="store_true", help="Clear an account subset and analyze the whole org")
    analyze.set_defaults(func=cmd_analyze)

    report = sub.add_parser("report", parents=[common], help="Write a Markdown report and a JSON report from the plan")
    report.add_argument("--out", help="Markdown path (default: <plan stem>-report.md)")
    report.add_argument("--json-out", help="JSON path (default: <plan stem>-report.json)")
    report.set_defaults(func=cmd_report)

    prepare = sub.add_parser("prepare", parents=[common], help="Create the destination landing OU (dry-run by default)")
    prepare.add_argument("--dry-run", action="store_true", help="Read-only preview. This is the default.")
    prepare.add_argument("--apply", action="store_true", help="Create OUs. Requires --confirm.")
    prepare.add_argument("--confirm", help="Destination management account id. Required with --apply.")
    prepare.add_argument("--acknowledge-blockers", action="store_true",
                         help="Allow --apply even when blocker findings are present")
    prepare.add_argument("--mirror-ous", action=argparse.BooleanOptionalAction, default=True,
                         help="Recreate source OU names under the landing OU (default: yes)")
    prepare.add_argument("--attach-quarantine-scp", action="store_true",
                         help="Create and attach the narrow leave-deny SCP")
    prepare.add_argument("--no-attach-quarantine-scp", action="store_true",
                         help="Do not create the quarantine SCP")
    prepare.set_defaults(func=cmd_prepare)

    execute = sub.add_parser("execute", parents=[common], help="Run migration waves (dry-run by default)")
    execute.add_argument("--dry-run", action="store_true", help="Read-only preview. This is the default.")
    execute.add_argument("--apply", action="store_true", help="Invite, remove, accept, and move. Requires --confirm.")
    execute.add_argument("--confirm", help="Destination management account id. Required with --apply.")
    execute.add_argument("--wave", help="Run one wave id (default: every wave)")
    execute.add_argument("--acknowledge-blockers", action="store_true",
                         help="Allow --apply even when blocker findings are present")
    execute.add_argument("--include-control-tower", action="store_true",
                         help="Also move accounts flagged as Control Tower managed")
    execute.add_argument("--member-role-name", default="OrganizationAccountAccessRole",
                         help="Role in each member account used to accept the handshake")
    execute.add_argument("--retry-succeeded", action="store_true",
                         help="Run again for accounts that already moved")
    execute.add_argument("--accept-attempts", type=int, default=4,
                         help="How many times to retry AcceptHandshake after removal")
    execute.set_defaults(func=cmd_execute)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except CliError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
