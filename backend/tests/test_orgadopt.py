"""Tests for the shared adoption library and the orgadopt CLI."""
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "orgadopt"))

from adoption_lib.analysis import (  # noqa: E402
    analyze_adoption,
    build_remediation,
    build_waves,
)
from adoption_lib.awsops import (  # noqa: E402
    migrate_account,
    migrate_account_in_app,
    prepare_landing,
)
from adoption_lib.report import render_markdown, report_document  # noqa: E402
from orgadopt import cli  # noqa: E402
from orgadopt.planfile import load_plan, new_plan, refresh_plan, save_plan  # noqa: E402


MGMT = "999999999999"
DEST_MGMT = "888888888888"
ACC_A = "111111111111"
ACC_B = "222222222222"
DEST_ROOT = "r-dest"
LANDING = "ou-landing"


def _not_found(operation):
    return ClientError(
        {"Error": {"Code": "AccountNotFoundException", "Message": "not a member"}},
        operation,
    )


def _service_error(operation, message="boom"):
    return ClientError(
        {"Error": {"Code": "ServiceException", "Message": message}},
        operation,
    )


def _scp(pid, name, statements):
    return {
        "id": pid,
        "name": name,
        "type": "SERVICE_CONTROL_POLICY",
        "awsManaged": False,
        "content": {"Version": "2012-10-17", "Statement": statements},
    }


def _source_tree(accounts=(ACC_A, ACC_B)):
    return [{
        "id": "r-src",
        "name": "Root",
        "type": "ROOT",
        "children": [
            {
                "id": "ou-src-work",
                "name": "Workloads",
                "type": "OU",
                "children": [
                    {"id": acc, "name": f"App-{acc[-4:]}", "type": "ACCOUNT"}
                    for acc in accounts
                ],
            },
            {"id": MGMT, "name": "Source Mgmt", "type": "ACCOUNT"},
        ],
    }]


def _dest_tree():
    return [{
        "id": DEST_ROOT,
        "name": "Root",
        "type": "ROOT",
        "children": [
            {"id": DEST_MGMT, "name": "Dest Mgmt", "type": "ACCOUNT"},
        ],
    }]


def _snapshots(source_policies=None, source_attachments=None):
    source = {
        "organizationId": "r-src",
        "awsOrgId": "o-source",
        "managementAccountId": MGMT,
        "structure": _source_tree(),
        "policies": source_policies or [],
        "attachments": source_attachments or [],
    }
    dest = {
        "organizationId": DEST_ROOT,
        "awsOrgId": "o-dest",
        "managementAccountId": DEST_MGMT,
        "structure": _dest_tree(),
        "policies": [],
        "attachments": [],
    }
    return dest, source


def _plan(tmp_path, source_policies=None, source_attachments=None, mode="quarantine"):
    dest, source = _snapshots(source_policies, source_attachments)
    plan = new_plan()
    plan["mode"] = mode
    plan["landingOuName"] = "Imported - o-source"
    plan["source"] = {
        "profile": "source-mgmt",
        "accountId": MGMT,
        "snapshot": source,
        "controlTower": {"organization": False, "reasons": [], "accountIds": []},
    }
    plan["destination"] = {
        "profile": "dest-mgmt",
        "accountId": DEST_MGMT,
        "snapshot": dest,
        "controlTower": {"organization": False, "reasons": [], "accountIds": []},
    }
    refresh_plan(plan)
    path = tmp_path / "orgadopt-plan.json"
    save_plan(path, plan)
    return path, plan


def test_remediation_lists_quarantine_and_leave_detach():
    leave = _scp("p-leave", "DenyLeave", [{
        "Effect": "Deny", "Action": "organizations:LeaveOrganization", "Resource": "*",
    }])
    guard = _scp("p-guard", "NoUsers", [{
        "Effect": "Deny", "Action": "iam:CreateUser", "Resource": "*",
    }])
    dest, source = _snapshots(
        [leave, guard],
        [
            {"targetId": "r-src", "targetType": "ROOT", "policyId": "p-leave", "policyType": "SERVICE_CONTROL_POLICY"},
            {"targetId": "ou-src-work", "targetType": "OU", "policyId": "p-guard", "policyType": "SERVICE_CONTROL_POLICY"},
        ],
    )
    findings = analyze_adoption(dest, source, mode="quarantine", source_mgmt_account_id=MGMT)
    report = build_remediation(dest, source, findings, mode="quarantine", landing_ou_name="Imported - o-source")
    apis = [step["api"] for step in report["actions"]]
    assert apis[0] == "CreatePolicy"
    assert apis[1] == "AttachPolicy"
    assert any(step["api"] == "DetachPolicy" and step["policyId"] == "p-leave" for step in report["actions"])
    leave_row = next(row for row in report["scpMap"] if row["sourcePolicyId"] == "p-leave")
    assert leave_row["recommendedAction"] == "detach-before-member-leave"
    guard_row = next(row for row in report["scpMap"] if row["sourcePolicyId"] == "p-guard")
    assert guard_row["recommendedAction"] == "do-not-copy"
    assert any(row["accountId"] == MGMT and row["managementAccount"] for row in report["impacts"])
    assert any(f["code"] == "LEAVE_DENIED" for f in findings)


def test_mirror_source_recommends_create_policy_for_customer_scp():
    guard = _scp("p-guard", "NoUsers", [{
        "Effect": "Deny", "Action": "iam:CreateUser", "Resource": "*",
    }])
    dest, source = _snapshots(
        [guard],
        [{"targetId": "ou-src-work", "targetType": "OU", "policyId": "p-guard", "policyType": "SERVICE_CONTROL_POLICY"}],
    )
    findings = analyze_adoption(dest, source, mode="mirror-source", source_mgmt_account_id=MGMT)
    report = build_remediation(
        dest, source, findings, mode="mirror-source",
        mapping={"ou-src-work": "ou-dest-work"},
        landing_ou_name="Imported - o-source",
    )
    created = [step for step in report["actions"] if step["api"] == "CreatePolicy" and step.get("sourcePolicyId") == "p-guard"]
    assert created
    assert created[0]["document"]["Statement"][0]["Action"] == "iam:CreateUser"
    assert any(step["api"] == "AttachPolicy" and step["targetId"] == "ou-dest-work" for step in report["actions"])
    assert not any(f["code"] == "COVERAGE_GAP" for f in findings)


def test_report_markdown_and_json_cover_modes_and_steps(tmp_path):
    path, plan = _plan(tmp_path)
    markdown = render_markdown(plan, generated_at="2026-01-01T00:00:00+00:00")
    document = report_document(plan, generated_at="2026-01-01T00:00:00+00:00")
    assert "quarantine" in markdown
    assert "inherit-master" in markdown
    assert "mirror-source" in markdown
    assert "CreatePolicy" in markdown
    assert MGMT in markdown
    assert "do not travel" in markdown
    assert document["source"]["managementAccountId"] == MGMT
    assert document["destination"]["managementAccountId"] == DEST_MGMT
    assert document["requiredSteps"]
    assert "SecretAccessKey" not in json.dumps(document)


def test_plan_roundtrip_refreshes_findings(tmp_path):
    path, plan = _plan(tmp_path)
    loaded = load_plan(path)
    assert loaded["schemaVersion"] == 1
    assert loaded["waves"]
    assert all(MGMT not in (wave.get("accountIds") or []) for wave in loaded["waves"])
    loaded["mode"] = "inherit-master"
    refresh_plan(loaded)
    save_plan(path, loaded)
    again = load_plan(path)
    assert again["mode"] == "inherit-master"
    assert again["remediation"]["mode"] == "inherit-master"


def test_control_tower_org_is_a_manual_wave():
    _, source = _snapshots()
    waves = build_waves(source, source_is_control_tower=True)
    assert len(waves) == 1
    assert waves[0]["status"] == "needs_manual_ct"
    assert ACC_A in waves[0]["accountIds"]
    assert MGMT not in waves[0]["accountIds"]


def test_prepare_dry_run_does_not_mutate():
    org = MagicMock()
    org.list_organizational_units_for_parent.return_value = {"OrganizationalUnits": []}
    org.list_policies.return_value = {"Policies": []}
    result = prepare_landing(
        org,
        master_root=DEST_ROOT,
        landing_name="Imported - o-source",
        source_structure=_source_tree(),
        mirror_ous=True,
        attach_quarantine=True,
        dry_run=True,
    )
    org.create_organizational_unit.assert_not_called()
    org.create_policy.assert_not_called()
    org.attach_policy.assert_not_called()
    org.close_account.assert_not_called()
    assert result["dryRun"] is True
    assert result["landingOuId"] is None
    assert any(action["action"] == "create" and action["name"] == "Imported - o-source" for action in result["actions"])


@mock_aws
def test_prepare_apply_is_idempotent():
    import boto3
    org = boto3.client("organizations", region_name="us-east-1")
    org.create_organization(FeatureSet="ALL")
    root_id = org.list_roots()["Roots"][0]["Id"]
    org.enable_policy_type(RootId=root_id, PolicyType="SERVICE_CONTROL_POLICY")
    first = prepare_landing(
        org,
        master_root=root_id,
        landing_name="Imported - o-source",
        source_structure=_source_tree(accounts=(ACC_A,)),
        mirror_ous=True,
        attach_quarantine=True,
        dry_run=False,
    )
    assert first["landingOuId"]
    assert first["mapping"]["ou-src-work"]
    assert first["quarantinePolicyId"]
    names = [
        ou["Name"]
        for ou in org.list_organizational_units_for_parent(ParentId=root_id)["OrganizationalUnits"]
    ]
    assert names.count("Imported - o-source") == 1
    second = prepare_landing(
        org,
        master_root=root_id,
        landing_name="Imported - o-source",
        source_structure=_source_tree(accounts=(ACC_A,)),
        mirror_ous=True,
        attach_quarantine=True,
        dry_run=False,
    )
    assert second["landingOuId"] == first["landingOuId"]
    assert second["mapping"]["ou-src-work"] == first["mapping"]["ou-src-work"]
    assert second["quarantinePolicyId"] == first["quarantinePolicyId"]
    names_again = [
        ou["Name"]
        for ou in org.list_organizational_units_for_parent(ParentId=root_id)["OrganizationalUnits"]
    ]
    assert names_again.count("Imported - o-source") == 1
    attached = org.list_policies_for_target(
        TargetId=first["landingOuId"], Filter="SERVICE_CONTROL_POLICY",
    )["Policies"]
    assert any(policy["Name"] == "orgadopt-quarantine-deny-leave" for policy in attached)


def test_library_source_never_calls_close_account():
    source = (ROOT / "backend" / "adoption_lib" / "awsops.py").read_text()
    assert "close_account" not in source
    cli_source = (ROOT / "tools" / "orgadopt" / "orgadopt" / "cli.py").read_text()
    assert "close_account" not in cli_source


class _Org:
    """Small Organizations stand-in with explicit call recording."""

    def __init__(self, state, kind):
        self.state = state
        self.kind = kind
        self.calls = []

    def describe_account(self, AccountId):
        self.calls.append(("describe_account", AccountId))
        if self.kind == "dest" and AccountId in self.state["joined"]:
            return {"Account": {"Id": AccountId, "Name": "App"}}
        if self.kind == "source" and AccountId == MGMT:
            return {"Account": {"Id": MGMT, "Name": "Mgmt"}}
        if self.kind == "source" and AccountId in self.state["source_members"]:
            return {"Account": {"Id": AccountId, "Name": "App"}}
        raise _not_found("DescribeAccount")

    def list_handshakes_for_organization(self, **kwargs):
        self.calls.append(("list_handshakes_for_organization", kwargs.get("Filter")))
        handshakes = []
        for account_id, handshake_id in self.state["invites"].items():
            if account_id in self.state["joined"]:
                continue
            handshakes.append({
                "Id": handshake_id,
                "State": "OPEN",
                "Parties": [{"Id": account_id, "Type": "ACCOUNT"}],
            })
        return {"Handshakes": handshakes}

    def invite_account_to_organization(self, **kwargs):
        account_id = kwargs["Target"]["Id"]
        self.calls.append(("invite_account_to_organization", account_id))
        if account_id == self.state.get("fail_invite"):
            raise _service_error("InviteAccountToOrganization", "invite failed")
        handshake_id = f"h-{account_id}"
        self.state["invites"][account_id] = handshake_id
        return {"Handshake": {"Id": handshake_id, "State": "OPEN"}}

    def remove_account_from_organization(self, AccountId):
        self.calls.append(("remove_account_from_organization", AccountId))
        if AccountId == MGMT:
            raise AssertionError("refusing to remove the source management account")
        if AccountId == self.state.get("fail_remove"):
            raise _service_error("RemoveAccountFromOrganization", "remove failed")
        self.state["source_members"].discard(AccountId)

    def list_parents(self, ChildId):
        self.calls.append(("list_parents", ChildId))
        parent = self.state["parents"].get(ChildId)
        if not parent:
            raise _not_found("ListParents")
        return {"Parents": [{"Id": parent, "Type": "ORGANIZATIONAL_UNIT"}]}

    def move_account(self, **kwargs):
        account_id = kwargs["AccountId"]
        self.calls.append(("move_account", account_id, kwargs.get("DestinationParentId")))
        if account_id == MGMT:
            raise AssertionError("refusing to move the source management account")
        self.state["parents"][account_id] = kwargs["DestinationParentId"]

    def accept_handshake(self, HandshakeId):
        self.calls.append(("accept_handshake", HandshakeId))
        account_id = HandshakeId.removeprefix("h-")
        self.state["joined"].add(account_id)
        self.state["parents"][account_id] = DEST_ROOT

    def close_account(self, **kwargs):
        raise AssertionError("close_account must never be called")


def _state():
    return {
        "source_members": {ACC_A, ACC_B},
        "joined": set(),
        "parents": {},
        "invites": {},
        "fail_invite": None,
        "fail_remove": None,
    }


def _run(source, dest, member, account_id, dry_run):
    def factory(_account_id):
        return member

    return migrate_account(
        source, dest, account_id,
        dest_ou_id=LANDING,
        source_mgmt_account_id=MGMT,
        dest_root_id=DEST_ROOT,
        dry_run=dry_run,
        member_client_factory=None if dry_run else factory,
        accept_attempts=1,
        sleeper=lambda _seconds: None,
    )


def test_execute_dry_run_reads_but_does_not_change():
    state = _state()
    source, dest, member = _Org(state, "source"), _Org(state, "dest"), _Org(state, "member")
    result = _run(source, dest, member, ACC_A, dry_run=True)
    assert result["status"] == "dry_run"
    assert result["retryable"] is False
    apis = [call[0] for call in dest.calls + source.calls + member.calls]
    assert "invite_account_to_organization" not in apis
    assert "remove_account_from_organization" not in apis
    assert "accept_handshake" not in apis
    assert "move_account" not in apis
    assert "describe_account" in apis


def test_execute_happy_path_and_skips_management_account():
    state = _state()
    source, dest, member = _Org(state, "source"), _Org(state, "dest"), _Org(state, "member")
    skipped = _run(source, dest, member, MGMT, dry_run=False)
    assert skipped["status"] == "skipped"
    moved = _run(source, dest, member, ACC_A, dry_run=False)
    assert moved["status"] == "moved"
    assert moved["handshakeId"] == f"h-{ACC_A}"
    assert moved["destinationOuId"] == LANDING
    assert state["parents"][ACC_A] == LANDING
    assert ACC_A not in state["source_members"]
    assert any(call[0] == "accept_handshake" for call in member.calls)
    assert all(call[1] != MGMT for call in dest.calls if call[0] == "invite_account_to_organization")


def test_execute_failure_is_retryable_and_second_run_skips_success():
    state = _state()
    source, dest, member = _Org(state, "source"), _Org(state, "dest"), _Org(state, "member")
    state["fail_remove"] = ACC_A
    failed = _run(source, dest, member, ACC_A, dry_run=False)
    assert failed["status"] == "failed"
    assert failed["retryable"] is True
    moved_b = _run(source, dest, member, ACC_B, dry_run=False)
    assert moved_b["status"] == "moved"

    state["fail_remove"] = None
    invite_calls_before = [call for call in dest.calls if call[0] == "invite_account_to_organization"]
    retried = _run(source, dest, member, ACC_A, dry_run=False)
    assert retried["status"] == "moved"
    again = _run(source, dest, member, ACC_B, dry_run=False)
    assert again["status"] == "already_in_place"
    invite_calls_after = [call for call in dest.calls if call[0] == "invite_account_to_organization"]
    # B was not invited a second time. A was invited once on the first attempt.
    assert invite_calls_after == invite_calls_before


def test_in_app_executor_keeps_invited_status_when_move_fails():
    source = MagicMock()
    dest = MagicMock()
    dest.invite_account_to_organization.return_value = {"Handshake": {"Id": "h-9"}}
    dest.move_account.side_effect = _service_error("MoveAccount", "not in org yet")
    result = migrate_account_in_app(
        source, dest, ACC_A,
        dest_ou_id=LANDING,
        source_mgmt_account_id=MGMT,
        dest_root_id=DEST_ROOT,
        plan_id="plan-1",
    )
    assert result["status"] == "invited"
    assert result["handshakeId"] == "h-9"
    assert result["removedFromSource"] is True
    assert result["moveError"] == "not in org yet"
    source.remove_account_from_organization.assert_called_once_with(AccountId=ACC_A)
    skipped = migrate_account_in_app(
        source, dest, MGMT,
        dest_ou_id=LANDING,
        source_mgmt_account_id=MGMT,
        dest_root_id=DEST_ROOT,
        plan_id="plan-1",
    )
    assert skipped["status"] == "skipped"


def _patch_sessions(monkeypatch):
    def fake_open(args, plan, side):
        account = MGMT if side == "source" else DEST_MGMT
        return object(), account, f"{side}-profile", None, False
    monkeypatch.setattr(cli, "_open_session", fake_open)


def test_cli_report_does_not_overwrite_plan(tmp_path, capsys):
    path, _plan_body = _plan(tmp_path)
    code = cli.main(["report", "--plan", str(path)])
    assert code == 0
    assert load_plan(path)["schemaVersion"] == 1
    markdown = path.with_name("orgadopt-plan-report.md").read_text()
    document = json.loads(path.with_name("orgadopt-plan-report.json").read_text())
    assert "Organization adoption report" in markdown
    assert document["mode"] == "quarantine"
    captured = capsys.readouterr()
    assert "read-only" in captured.out


def test_cli_apply_requires_matching_confirm(tmp_path, monkeypatch):
    path, plan = _plan(tmp_path)
    plan["landingOuId"] = LANDING
    save_plan(path, plan)
    called = {"prepare": 0, "open": 0}

    def fake_prepare(*args, **kwargs):
        called["prepare"] += 1
        raise AssertionError("prepare should not call AWS without a matching confirm")

    def fake_open(*args, **kwargs):
        called["open"] += 1
        raise AssertionError("credentials should not be opened without a matching confirm")

    monkeypatch.setattr(cli, "prepare_landing", fake_prepare)
    monkeypatch.setattr(cli, "_open_session", fake_open)
    missing = cli.main(["prepare", "--plan", str(path), "--apply", "--dest-profile", "dest-mgmt"])
    assert missing == 2
    wrong = cli.main([
        "prepare", "--plan", str(path), "--apply", "--confirm", "000000000000",
        "--dest-profile", "dest-mgmt",
    ])
    assert wrong == 2
    assert called == {"prepare": 0, "open": 0}


def test_cli_execute_apply_refuses_blockers_until_acknowledged(tmp_path, monkeypatch):
    leave = _scp("p-leave", "DenyLeave", [{
        "Effect": "Deny", "Action": "organizations:LeaveOrganization", "Resource": "*",
    }])
    path, plan = _plan(
        tmp_path,
        source_policies=[leave],
        source_attachments=[{
            "targetId": "r-src", "targetType": "ROOT", "policyId": "p-leave",
            "policyType": "SERVICE_CONTROL_POLICY",
        }],
    )
    plan["landingOuId"] = LANDING
    save_plan(path, plan)
    monkeypatch.setattr(cli, "_open_session", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("no aws")))
    code = cli.main([
        "execute", "--plan", str(path), "--apply", "--confirm", DEST_MGMT,
        "--source-profile", "source-mgmt", "--dest-profile", "dest-mgmt",
    ])
    assert code == 2


def test_cli_execute_dry_run_and_retries_failures(tmp_path, monkeypatch, capsys):
    path, plan = _plan(tmp_path)
    plan["landingOuId"] = LANDING
    plan["mapping"] = {"r-src": LANDING, "ou-src-work": LANDING}
    save_plan(path, plan)
    state = _state()
    source, dest, member = _Org(state, "source"), _Org(state, "dest"), _Org(state, "member")
    sessions = {"source": object(), "dest": object()}

    def fake_open(args, plan_body, side):
        account = MGMT if side == "source" else DEST_MGMT
        return sessions[side], account, f"{side}-profile", None, False

    def fake_org(session):
        return source if session is sessions["source"] else dest

    monkeypatch.setattr(cli, "_open_session", fake_open)
    monkeypatch.setattr(cli, "org_client", fake_org)
    monkeypatch.setattr(cli, "member_org_client", lambda *args, **kwargs: member)

    dry = cli.main([
        "execute", "--plan", str(path),
        "--source-profile", "source-mgmt", "--dest-profile", "dest-mgmt",
    ])
    assert dry == 0
    assert "invite_account_to_organization" not in [call[0] for call in dest.calls]
    saved = load_plan(path)
    assert saved["accountResults"][ACC_A]["status"] == "dry_run"
    assert "externalId" not in json.dumps(saved)
    assert "SecretAccessKey" not in json.dumps(saved)

    state["fail_invite"] = ACC_A
    # Drop dry-run results so apply actually runs.
    saved["accountResults"] = {}
    save_plan(path, saved)
    failed = cli.main([
        "execute", "--plan", str(path), "--apply", "--confirm", DEST_MGMT,
        "--source-profile", "source-mgmt", "--dest-profile", "dest-mgmt",
        "--accept-attempts", "1",
    ])
    assert failed == 3
    after_fail = load_plan(path)
    assert after_fail["accountResults"][ACC_A]["status"] == "failed"
    assert after_fail["accountResults"][ACC_A]["retryable"] is True
    assert after_fail["accountResults"][ACC_B]["status"] == "moved"

    state["fail_invite"] = None
    invites_before = [call for call in dest.calls if call[0] == "invite_account_to_organization" and call[1] == ACC_B]
    retried = cli.main([
        "execute", "--plan", str(path), "--apply", "--confirm", DEST_MGMT,
        "--source-profile", "source-mgmt", "--dest-profile", "dest-mgmt",
        "--accept-attempts", "1",
    ])
    assert retried == 0
    final = load_plan(path)
    assert final["accountResults"][ACC_A]["status"] == "moved"
    assert final["accountResults"][ACC_B]["status"] == "moved"
    invites_after = [call for call in dest.calls if call[0] == "invite_account_to_organization" and call[1] == ACC_B]
    assert invites_after == invites_before
    assert MGMT not in state["joined"]
    capsys.readouterr()


def test_cli_discover_does_not_store_external_id(tmp_path, monkeypatch):
    dest, source = _snapshots()
    snaps = iter([
        (source, {"organization": False, "reasons": [], "accountIds": [], "heuristic": True}),
        (dest, {"organization": False, "reasons": [], "accountIds": [], "heuristic": True}),
    ])
    seen_secrets = []

    def fake_session(profile=None, role_arn=None, external_id=None, region=None):
        seen_secrets.append(external_id)
        return profile

    monkeypatch.setattr(cli, "session_for", fake_session)
    monkeypatch.setattr(
        cli, "caller_account_id",
        lambda session: MGMT if session == "source-mgmt" else DEST_MGMT,
    )
    monkeypatch.setattr(cli, "_snapshot_side", lambda session, landing_zones: next(snaps))
    path = tmp_path / "orgadopt-plan.json"
    code = cli.main([
        "discover", "--plan", str(path),
        "--source-profile", "source-mgmt", "--dest-profile", "dest-mgmt",
        "--source-role-arn", "arn:aws:iam::999999999999:role/OrgAdmin",
        "--dest-role-arn", "arn:aws:iam::888888888888:role/OrgAdmin",
        "--source-external-id", "super-secret-external-id",
        "--dest-external-id", "other-secret-external-id",
        "--mode", "quarantine",
    ])
    assert code == 0
    text = path.read_text()
    assert "super-secret-external-id" not in text
    assert "other-secret-external-id" not in text
    loaded = json.loads(text)
    assert loaded["source"]["usesExternalId"] is True
    assert loaded["source"]["roleArn"].endswith("role/OrgAdmin")
    assert "super-secret-external-id" in seen_secrets
    assert "other-secret-external-id" in seen_secrets
    assert loaded["findingsSummary"]["blocker"] == 0
    assert MGMT not in [acc for wave in loaded["waves"] for acc in wave["accountIds"]]


def test_cli_prepare_dry_run_flag(tmp_path, monkeypatch):
    path, _plan_body = _plan(tmp_path)
    seen = {}

    def fake_open(args, plan, side):
        return object(), DEST_MGMT if side == "dest" else MGMT, "dest-mgmt", None, False

    def fake_prepare(org, **kwargs):
        seen["dry_run"] = kwargs["dry_run"]
        seen["attach"] = kwargs["attach_quarantine"]
        seen["mirror"] = kwargs["mirror_ous"]
        return {
            "landingOuId": None,
            "mapping": {"r-src": "pending:landing"},
            "actions": [{
                "action": "create", "name": "Imported - o-source", "id": None,
                "parentId": DEST_ROOT, "dryRun": True,
            }],
            "quarantinePolicyId": None,
            "dryRun": True,
        }

    monkeypatch.setattr(cli, "_open_session", fake_open)
    monkeypatch.setattr(cli, "org_client", lambda session: MagicMock())
    monkeypatch.setattr(cli, "prepare_landing", fake_prepare)
    code = cli.main([
        "prepare", "--plan", str(path), "--dest-profile", "dest-mgmt",
    ])
    assert code == 0
    assert seen["dry_run"] is True
    assert seen["attach"] is True
    assert seen["mirror"] is True
    assert load_plan(path).get("landingOuId") in (None, "")


def test_cli_help_lists_subcommands(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--help"])
    assert exc.value.code == 0
    text = capsys.readouterr().out
    for name in ("discover", "analyze", "report", "prepare", "execute"):
        assert name in text
