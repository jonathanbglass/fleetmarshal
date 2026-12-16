"""Self-hosted install: bootstrap template, handoff, billing off, disconnect report."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import boto3
import pytest
from botocore.exceptions import ClientError
from moto import mock_aws

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from installer.bootstrap.quick_create import quick_create_url  # noqa: E402
from installer.bootstrap.render import (  # noqa: E402
    INSTALLER_ALLOWED_ACTIONS,
    POLICY_PATH,
    PUBLIC_TEMPLATE_PATH,
    TEMPLATE_PATH,
    render_template,
    render_template_text,
    resolved_deploy_policy_size,
)
from installer.disconnect.aws import (  # noqa: E402
    RoleDeleteError,
    delete_installer_role,
    validate_installer_role_name,
)
from installer.disconnect.report import (  # noqa: E402
    build_report,
    generate_signing_key,
    retained_customer_resources,
    sign_report,
    verify_signed_report,
)
from installer.handoff.apply import apply_handoff  # noqa: E402
from installer.handoff.github import GitHubError, RestGitHubClient  # noqa: E402
from installer.handoff.plan import plan_handoff  # noqa: E402
from installer.validate import InputError  # noqa: E402
from installer.verify import verify_bootstrap  # noqa: E402
from tests.conftest import make_api_event, seed_connection, seed_tenant, seed_user  # noqa: E402

PRINCIPAL = "arn:aws:iam::123456789012:role/FleetMarshalInstallerCaller"
DEPLOY_ROLE = "arn:aws:iam::123456789012:role/fleetmarshal-github-deploy"
KMS_KEY = "arn:aws:kms:us-east-1:123456789012:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
EXTERNAL = "external-id-value1"


class MemoryGitHub:
    def __init__(self):
        self.variables = {}
        self.dispatches = []
        self.created = None

    def create_repository(self, owner, name, private, template=""):
        self.created = {"owner": owner, "name": name, "private": private, "template": template}
        return {"created": True, "fromTemplate": template}

    def set_actions_variable(self, owner, repo, name, value):
        self.variables[name] = value
        return {"name": name, "status": 201}

    def dispatch_workflow(self, owner, repo, workflow, inputs=None, ref="main", installation_id=None):
        self.dispatches.append({"workflow": workflow, "inputs": inputs, "installation_id": installation_id})
        return {"workflow": workflow, "status": 204, "ref": ref}

    def delete_installation(self, installation_id):
        self.deleted = installation_id
        return {"type": "github-installation", "id": str(installation_id), "status": "deleted"}


def test_bootstrap_template_matches_the_renderer_and_the_spa_copy():
    text = render_template_text()
    assert TEMPLATE_PATH.read_text() == text
    assert PUBLIC_TEMPLATE_PATH.read_text() == text
    template = json.loads(text)
    resources = template["Resources"]
    bucket = resources["StateBucket"]["Properties"]
    assert bucket["VersioningConfiguration"]["Status"] == "Enabled"
    assert bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"][0][
        "ServerSideEncryptionByDefault"
    ]["SSEAlgorithm"] == "aws:kms"
    assert bucket["LoggingConfiguration"]["LogFilePrefix"] == "state/"
    prefixes = [rule["Prefix"] for rule in bucket["LifecycleConfiguration"]["Rules"]]
    assert {"Ref": "StateKey"} in prefixes
    assert {"Fn::Sub": "${StateKey}.tflock"} in prefixes
    assert resources["GitHubOidcProvider"]["Properties"]["Url"] == "https://token.actions.githubusercontent.com"
    assert "WorkflowLogKey" in resources
    assert resources["WorkflowLogKeyAlias"]["Properties"]["AliasName"] == "alias/fleetmarshal-workflow-logs"
    assert "YOUR_TF_STATE_BUCKET" not in text
    assert "YOUR_ACCOUNT" not in text
    assert "YOUR_GITHUB" not in text


def test_deploy_policy_keeps_the_shared_statements_and_fits_an_inline_policy():
    source_sids = {item["Sid"] for item in json.loads(POLICY_PATH.read_text())["Statement"]}
    rendered = render_template()["Resources"]["DeployPolicy"]["Properties"]["PolicyDocument"]["Statement"]["Fn::If"]
    with_installer = rendered[1]
    without_installer = rendered[2]
    assert source_sids <= {item["Sid"] for item in with_installer}
    assert "DeleteInstallerRole" in {item["Sid"] for item in with_installer}
    assert "DeleteInstallerRole" not in {item["Sid"] for item in without_installer}
    assert "StateKey" in {item["Sid"] for item in without_installer}
    assert resolved_deploy_policy_size() < 10240
    source = json.loads(POLICY_PATH.read_text())["Statement"]
    put = next(item for item in source if item["Sid"] == "WorkflowLogPutObject")
    assert put["Action"] == "s3:PutObject"
    for item in source:
        if "fleetmarshal-workflow-logs-" not in json.dumps(item.get("Resource")):
            continue
        action = item["Action"]
        actions = action if isinstance(action, list) else [action]
        assert "s3:GetObject" not in actions
        assert "s3:DeleteObject" not in actions
    key_use = next(item for item in source if item["Sid"] == "WorkflowLogKeyUse")
    assert "kms:Decrypt" not in key_use["Action"]
    assert "kms:GenerateDataKey" in key_use["Action"]


def test_installer_role_cannot_read_state_objects_or_call_unlisted_actions():
    document = render_template()["Resources"]["InstallerPolicy"]["Properties"]["PolicyDocument"]
    denies = [item for item in document["Statement"] if item["Effect"] == "Deny"]
    state_deny = next(item for item in denies if item["Sid"] == "DenyStateObjects")
    assert "s3:GetObject" in state_deny["Action"]
    unlisted = next(item for item in denies if item["Sid"] == "DenyUnlistedActions")
    assert unlisted["NotAction"] == list(INSTALLER_ALLOWED_ACTIONS)
    allows = [item for item in document["Statement"] if item["Effect"] == "Allow"]
    allowed_actions = []
    for item in allows:
        action = item["Action"]
        allowed_actions.extend(action if isinstance(action, list) else [action])
    assert "s3:GetObject" not in allowed_actions
    assert "s3:PutObject" not in allowed_actions
    assert "iam:PassRole" not in allowed_actions
    assert "organizations:MoveAccount" not in allowed_actions


def test_quick_create_url_carries_parameters_and_rejects_a_root_principal():
    url = quick_create_url(
        region_name="us-west-2",
        template_url="https://templates.example/fleetmarshal-account-bootstrap.json",
        github_org="acme",
        github_repo="fleetmarshal",
        state_bucket="acme-fleetmarshal-state",
        installer_principal_arn=PRINCIPAL,
        external_id_value=EXTERNAL,
    )
    assert "region=us-west-2" in url
    assert "stackName=FleetMarshal-AccountBootstrap" in url
    assert "param_GitHubOrg=acme" in url
    assert "param_StateBucketName=acme-fleetmarshal-state" in url
    assert "param_AccessLogsBucketName=acme-fleetmarshal-state-logs" in url
    with pytest.raises(InputError):
        quick_create_url(
            region_name="us-east-1",
            template_url="http://templates.example/t.json",
            github_org="acme",
            github_repo="fleetmarshal",
            state_bucket="acme-fleetmarshal-state",
            installer_principal_arn=PRINCIPAL,
            external_id_value=EXTERNAL,
        )
    with pytest.raises(InputError):
        quick_create_url(
            region_name="us-east-1",
            template_url="https://templates.example/t.json",
            github_org="acme",
            github_repo="fleetmarshal",
            state_bucket="acme-fleetmarshal-state",
            installer_principal_arn="arn:aws:iam::123456789012:root",
            external_id_value=EXTERNAL,
        )


def test_handoff_forces_billing_off_and_dispatches_deploy_workflows():
    plan = plan_handoff(
        github_owner="acme",
        github_repo="fleetmarshal",
        deploy_role_arn=DEPLOY_ROLE,
        state_bucket="acme-fleetmarshal-state",
        region_name="us-east-1",
        kms_key_arn=KMS_KEY,
        template_repository="template-owner/fleetmarshal",
    )
    assert plan["variables"]["BILLING_ENABLED"] == "false"
    assert plan["billingEnabled"] is False
    github = MemoryGitHub()
    result = apply_handoff(github, plan)
    assert result["billingEnabled"] is False
    assert github.variables["BILLING_ENABLED"] == "false"
    assert github.variables["TF_STATE_KMS_KEY_ARN"] == KMS_KEY
    assert github.dispatches[0]["workflow"] == "deploy-backend.yml"
    assert github.dispatches[1]["workflow"] == "deploy-frontend.yml"


def test_rest_client_sets_variables_and_scrubs_tokens():
    calls = []

    def transport(method, url, headers, body):
        calls.append((method, url, body))
        assert "ghp_" not in headers["Authorization"] or headers["Authorization"].startswith("Bearer ")
        if method == "POST" and url.endswith("/actions/variables"):
            return 409, {"message": "already exists ghp_shouldnotleak"}
        return 204, {}

    client = RestGitHubClient("ghp_testtokenvalue", transport=transport)
    client.set_actions_variable("acme", "fleetmarshal", "BILLING_ENABLED", "false")
    assert calls[1][0] == "PATCH"
    try:
        transport_error = RestGitHubClient("ghp_testtokenvalue", transport=lambda *args: (401, {"message": "bad ghp_testtokenvalue"}))
        transport_error.set_actions_variable("acme", "fleetmarshal", "AWS_REGION", "us-east-1")
    except GitHubError as exc:
        assert "ghp_" not in str(exc)


def test_disconnect_deletes_only_the_installer_role_and_signs_the_report():
    with mock_aws():
        iam = boto3.client("iam", region_name="us-east-1")
        iam.create_role(
            RoleName="FleetMarshalInstaller",
            AssumeRolePolicyDocument=json.dumps({
                "Version": "2012-10-17",
                "Statement": [{
                    "Effect": "Allow",
                    "Principal": {"AWS": PRINCIPAL},
                    "Action": "sts:AssumeRole",
                }],
            }),
        )
        iam.put_role_policy(
            RoleName="FleetMarshalInstaller",
            PolicyName="inline",
            PolicyDocument=json.dumps({
                "Version": "2012-10-17",
                "Statement": [{"Effect": "Allow", "Action": "iam:GetRole", "Resource": "*"}],
            }),
        )
        caller = "arn:aws:iam::123456789012:user/admin"
        deleted = delete_installer_role(iam, "FleetMarshalInstaller", caller_arn=caller)
        assert deleted["status"] == "deleted"
        with pytest.raises(ClientError):
            iam.get_role(RoleName="FleetMarshalInstaller")
        again = delete_installer_role(iam, "FleetMarshalInstaller", caller_arn=caller)
        assert again["status"] == "absent"

    with pytest.raises(RoleDeleteError):
        validate_installer_role_name("fleetmarshal-github-deploy")
    with pytest.raises(RoleDeleteError):
        delete_installer_role(
            None,
            "FleetMarshalInstaller",
            caller_arn="arn:aws:sts::123456789012:assumed-role/FleetMarshalInstaller/session",
        )

    key = generate_signing_key()
    report = build_report(
        generated_at="2026-01-01T00:00:00Z",
        account="123456789012",
        region_name="us-east-1",
        removed=[{"type": "iam-role", "name": "FleetMarshalInstaller", "status": "deleted"}],
        retained=retained_customer_resources(
            deploy_role_arn=DEPLOY_ROLE,
            state_bucket="acme-fleetmarshal-state",
            kms_key_arn=KMS_KEY,
            repository="acme/fleetmarshal",
        ),
    )
    envelope = sign_report(report, key)
    assert verify_signed_report(envelope)
    assert envelope["report"]["githubAccessRemaining"] is False
    assert any(item["type"] == "s3-bucket" for item in envelope["report"]["retained"])
    tampered = json.loads(json.dumps(envelope))
    tampered["report"]["removed"][0]["status"] = "absent"
    assert verify_signed_report(tampered) is False


def test_shell_delete_script_refuses_the_deploy_role_and_deletes_the_installer(tmp_path):
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "aws"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        "open(os.environ['CALLS'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "cmd = ' '.join(sys.argv[1:])\n"
        "if 'get-caller-identity' in cmd:\n"
        "    print('arn:aws:iam::123456789012:user/admin')\n"
        "elif 'list-attached-role-policies' in cmd:\n"
        "    print('arn:aws:iam::123456789012:policy/fleetmarshal-installer')\n"
        "elif 'list-role-policies' in cmd or 'list-instance-profiles-for-role' in cmd:\n"
        "    print('None')\n"
        "elif 'get-role' in cmd:\n"
        "    print('ok')\n"
        "sys.exit(0)\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}", "CALLS": str(calls)}
    script = str(ROOT / "installer" / "disconnect" / "delete_installer_role.sh")
    refused = subprocess.run(
        ["bash", script],
        env={**env, "INSTALLER_ROLE_NAME": "fleetmarshal-github-deploy"},
        capture_output=True,
        text=True,
    )
    assert refused.returncode != 0
    deleted = subprocess.run(
        ["bash", script],
        env={**env, "INSTALLER_ROLE_NAME": "FleetMarshalInstaller"},
        capture_output=True,
        text=True,
        check=True,
    )
    assert "deleted FleetMarshalInstaller" in deleted.stdout
    log = calls.read_text()
    assert "detach-role-policy" in log
    assert "delete-role" in log
    assert log.index("detach-role-policy") < log.index("delete-role --role-name FleetMarshalInstaller")


def test_public_tree_omits_hosted_orchestration(tmp_path):
    dest = tmp_path / "public-installer"
    subprocess.run(
        ["bash", str(ROOT / "installer" / "scripts" / "export_public_tree.sh"), str(dest)],
        check=True,
    )
    assert not (dest / "hosted").exists()
    assert (dest / "bootstrap" / "fleetmarshal-account-bootstrap.json").is_file()
    assert (dest / "README.md").is_file()
    for path in (ROOT / "installer").rglob("*.py"):
        if "hosted" in path.parts:
            continue
        text = path.read_text()
        assert "installer.hosted" not in text


def test_handoff_reuses_the_shared_installation_token():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    from installer.handoff.github import installation_client

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")
    calls = []

    def request(method, path, token, body=None):
        calls.append((method, path, token, body))
        if path == "/app/installations/42/access_tokens":
            assert token.count(".") == 2
            return {"token": "ghs_installationtoken"}
        return {}

    client = installation_client("42", app_id="12345", private_key=pem, request=request)
    client.set_actions_variable("acme", "fleetmarshal", "BILLING_ENABLED", "false")
    assert calls[0][0] == "POST"
    assert calls[0][1] == "/app/installations/42/access_tokens"
    assert calls[1][2] == "ghs_installationtoken"
    assert calls[1][3]["name"] == "BILLING_ENABLED"
    assert calls[1][3]["value"] == "false"


def test_ssm_check_skips_stripe_and_google_when_those_features_are_off(tmp_path):
    calls = tmp_path / "calls.txt"
    fake = tmp_path / "aws"
    fake.write_text(
        "#!/bin/sh\n"
        "echo \"$@\" >> \"$CALLS\"\n"
        "exit 0\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = {
        **os.environ,
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "CALLS": str(calls),
        "AWS_REGION": "us-east-1",
        "BILLING_ENABLED": "false",
        "ENABLE_GOOGLE_IDP": "false",
    }
    subprocess.run(["bash", str(ROOT / "infra" / "scripts" / "check_ssm_prereqs.sh")], env=env, check=True)
    text = calls.read_text()
    assert "policy-callback-token" in text
    assert "stripe" not in text
    assert "google" not in text


def test_export_tfvars_maps_billing_off(tmp_path):
    script = str(ROOT / "infra" / "scripts" / "export_tfvars.sh")
    env = {**os.environ, "AWS_REGION": "us-east-1", "BILLING_ENABLED": "false", "ENABLE_GOOGLE_IDP": "false"}
    completed = subprocess.run(
        ["bash", "-c", f'source "{script}"; printf "%s %s" "$TF_VAR_enable_billing" "$TF_VAR_enable_google_idp"'],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert completed.stdout == "false false"
    unset = subprocess.run(
        ["bash", "-c", f'source "{script}"; printf "%s" "${{TF_VAR_enable_billing-unset}}"'],
        env={**os.environ, "AWS_REGION": "us-east-1"},
        check=True,
        capture_output=True,
        text=True,
    )
    assert unset.stdout == "unset"


def test_export_tfvars_maps_edge_inputs():
    script = str(ROOT / "infra" / "scripts" / "export_tfvars.sh")
    env = {
        **os.environ,
        "AWS_REGION": "us-east-1",
        "DOMAIN_NAME": "example.com",
        "FRONTEND_HOSTNAME": "app.example.com",
        "API_HOSTNAME": "api.example.com",
        "ENABLE_SES_DOMAIN": "true",
        "ENABLE_WAF": "true",
        "WAF_RATE_LIMIT": "2000",
        "ENABLE_SES_MAIL_FROM": "false",
    }
    completed = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{script}"; printf "%s %s %s %s %s %s" '
            '"$TF_VAR_domain_name" "$TF_VAR_frontend_hostname" "$TF_VAR_api_hostname" '
            '"$TF_VAR_enable_ses_domain" "$TF_VAR_enable_waf" "$TF_VAR_enable_ses_mail_from"',
        ],
        env=env,
        check=True,
        capture_output=True,
        text=True,
    )
    assert completed.stdout == "example.com app.example.com api.example.com true true false"
    unset = subprocess.run(
        [
            "bash",
            "-c",
            f'source "{script}"; printf "%s %s" "${{TF_VAR_enable_waf-unset}}" "${{TF_VAR_domain_name-unset}}"',
        ],
        env={**os.environ, "AWS_REGION": "us-east-1"},
        check=True,
        capture_output=True,
        text=True,
    )
    assert unset.stdout == "unset unset"


@mock_aws
def test_verify_reads_bucket_configuration_not_objects():
    iam = boto3.client("iam", region_name="us-east-1")
    s3 = boto3.client("s3", region_name="us-east-1")
    iam.create_role(
        RoleName="fleetmarshal-github-deploy",
        AssumeRolePolicyDocument=json.dumps({
            "Version": "2012-10-17",
            "Statement": [{"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}],
        }),
    )
    s3.create_bucket(Bucket="acme-fleetmarshal-state")
    s3.put_bucket_versioning(
        Bucket="acme-fleetmarshal-state",
        VersioningConfiguration={"Status": "Enabled"},
    )
    s3.put_bucket_encryption(
        Bucket="acme-fleetmarshal-state",
        ServerSideEncryptionConfiguration={
            "Rules": [{
                "ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": KMS_KEY},
            }],
        },
    )
    result = verify_bootstrap(
        iam,
        s3,
        deploy_role_name="fleetmarshal-github-deploy",
        state_bucket="acme-fleetmarshal-state",
    )
    assert result["versioning"] == "Enabled"
    assert result["encryption"] == "aws:kms"
    assert result["deployRoleArn"].endswith(":role/fleetmarshal-github-deploy")


def test_billing_handlers_refuse_when_billing_is_off(monkeypatch):
    monkeypatch.setenv("BILLING_ENABLED", "false")
    import billing
    import billing_webhook
    import report_usage

    status = billing.get_billing_status({}, None)
    assert status["statusCode"] == 404
    assert json.loads(status["body"])["code"] == "BILLING_DISABLED"
    webhook = billing_webhook.handler({"body": "{}", "headers": {}}, None)
    assert webhook["statusCode"] == 404
    assert report_usage.handler({}, None)["billing"] == "disabled"


@mock_aws
def test_new_connection_defaults_to_read_only_and_blocks_writes(aws_mock, monkeypatch):
    import connections
    import remediation
    import common.utils as utils

    connections.dynamodb = aws_mock
    connections.connections_table = aws_mock.Table("fleetmarshal-connections-test")
    utils.users_table = aws_mock.Table("fleetmarshal-users-test")
    utils.tenants_table = aws_mock.Table("fleetmarshal-tenants-test")
    remediation.dynamodb = aws_mock
    monkeypatch.delenv("BILLING_ENABLED", raising=False)

    seed_user(aws_mock, email="admin@test.com", tenant_id="t-123", role="Admin")
    seed_tenant(aws_mock, tenant_id="t-123", name="Acme", tier="pro")
    with patch.object(connections, "_validate_connection", return_value=("o-test123", False)):
        created = connections.create(make_api_event(
            body={
                "name": "Acme",
                "roleArn": "arn:aws:iam::123456789012:role/FleetMarshal",
                "externalId": "ext-abc",
            },
            email="admin@test.com",
        ), None)
    assert created["statusCode"] == 201
    body = json.loads(created["body"])
    assert body["accessMode"] == "read-only"

    seed_connection(aws_mock, conn_id="conn-ro", tenant_id="t-123", accessMode="read-only")
    denied = remediation.remediate(make_api_event(
        body={"connectionId": "conn-ro", "settingId": "storage-1"},
        email="admin@test.com",
    ), None)
    assert denied["statusCode"] == 403
    assert json.loads(denied["body"])["code"] == "READ_ONLY_CONNECTION"

    updated = connections.update(make_api_event(
        path_params={"id": body["id"]},
        body={"accessMode": "manage"},
        email="admin@test.com",
    ), None)
    assert updated["statusCode"] == 200
    assert json.loads(updated["body"])["accessMode"] == "manage"


def test_policy_apply_blocks_a_read_only_connection(monkeypatch):
    import policy

    monkeypatch.setattr(
        policy,
        "_load_authorized_connection",
        lambda *args, **kwargs: (
            {"role": "Admin", "tenantId": "t-123", "email": "admin@test.com"},
            {"id": "c", "accessMode": "read-only", "orgId": "o-abc1234567"},
            None,
        ),
    )
    result = policy.apply_policy({
        "body": json.dumps({
            "connectionId": "c",
            "orgId": "o-abc1234567",
            "settings": {"storage-1": True},
        }),
    }, None)
    assert result["statusCode"] == 403
    assert json.loads(result["body"])["code"] == "READ_ONLY_CONNECTION"


@mock_aws
def test_billing_off_does_not_apply_the_tier_gate(aws_mock, monkeypatch):
    import remediation
    import common.utils as utils

    monkeypatch.setenv("BILLING_ENABLED", "false")
    utils.users_table = aws_mock.Table("fleetmarshal-users-test")
    utils.tenants_table = aws_mock.Table("fleetmarshal-tenants-test")
    remediation.dynamodb = aws_mock
    seed_user(aws_mock, email="admin@test.com", tenant_id="t-trial", role="Admin")
    seed_tenant(aws_mock, tenant_id="t-trial", name="Trial", tier="free_trial")
    seed_connection(aws_mock, conn_id="conn-1", tenant_id="t-trial")
    result = remediation.remediate(make_api_event(
        body={"connectionId": "conn-1", "settingId": "storage-1"},
        email="admin@test.com",
    ), None)
    body = json.loads(result["body"])
    assert body.get("upgradeRequired") is not True
    assert body.get("code") != "READ_ONLY_CONNECTION"
