"""One-command bootstrap: plan, dry-run, and idempotent apply."""
import stat
import sys
from pathlib import Path

import pytest
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from installer.bootstrap.local import (
    BotoAccount,
    apply_bootstrap,
    command,
    plan_bootstrap,
    resolve_create_oidc,
    resolve_state_bucket,
    template_body,
)
from installer.validate import InputError

ACCOUNT = "123456789012"
KMS = f"arn:aws:kms:us-east-1:{ACCOUNT}:key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
LOG_KMS = f"arn:aws:kms:us-east-1:{ACCOUNT}:key/bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
ROLE = f"arn:aws:iam::{ACCOUNT}:role/fleetmarshal-github-deploy"


class MemoryAws:
    def __init__(self, oidc=False, stack=None):
        self.oidc = oidc
        self._stack = stack
        self.deployed = []
        self.tokens = []

    def account_id(self):
        return ACCOUNT

    def oidc_provider_exists(self):
        return self.oidc

    def stack(self, name):
        return self._stack

    def deploy(self, name, body, parameters, capabilities):
        self.deployed.append({
            "name": name,
            "body": body,
            "parameters": parameters,
            "capabilities": capabilities,
        })
        return "created"

    def outputs(self, name):
        bucket = "acme-fleetmarshal-state"
        if self.deployed:
            bucket = self.deployed[-1]["parameters"]["StateBucketName"]
        return {
            "DeployRoleArn": ROLE,
            "StateBucketName": bucket,
            "StateKmsKeyArn": KMS,
            "WorkflowLogKmsKeyArn": LOG_KMS,
            "StateKey": "fleetmarshal/terraform.tfstate",
            "Region": "us-east-1",
        }

    def ensure_callback_token(self, name):
        self.tokens.append(name)
        return "created"


class MemoryGh:
    def __init__(self):
        self.variables = {}

    def set_variable(self, repository, name, value):
        self.variables[(repository, name)] = value


def test_template_body_fits_a_cloudformation_request():
    body = template_body()
    assert len(body.encode("utf-8")) <= 51200
    assert "FleetMarshal-SecurityAudit" not in body
    assert "fleetmarshal-github-deploy" in body


def test_plan_keeps_billing_off_and_skips_the_installer_role():
    plan = plan_bootstrap(
        account=ACCOUNT,
        region_name="us-east-1",
        github_owner="acme",
        github_repo_name="fleetmarshal",
        state_bucket="acme-fleetmarshal-state",
        create_oidc="false",
    )
    assert plan["parameters"]["CreateInstallerRole"] == "false"
    assert plan["parameters"]["CreateOidcProvider"] == "false"
    assert plan["parameters"]["ExternalId"] == ""
    assert plan["variables"]["BILLING_ENABLED"] == "false"
    assert plan["variables"]["ENABLE_GOOGLE_IDP"] == "false"
    assert plan["lock"]["object"] == "fleetmarshal/terraform.tfstate.tflock"
    assert plan["secrets"] == []
    assert "does not set secrets" in plan["secretsNote"]


def test_first_create_reuses_an_existing_oidc_provider():
    assert resolve_create_oidc("", oidc_exists=True, existing_value="") == "false"
    assert resolve_create_oidc("", oidc_exists=False, existing_value="") == "true"
    assert resolve_create_oidc("", oidc_exists=True, existing_value="true") == "true"
    with pytest.raises(InputError, match="already has a GitHub OIDC provider"):
        resolve_create_oidc("true", oidc_exists=True, existing_value="")


def test_existing_stack_bucket_is_kept():
    existing = {"StateBucketName": "acme-fleetmarshal-state"}
    assert resolve_state_bucket("", existing, ACCOUNT) == "acme-fleetmarshal-state"
    with pytest.raises(InputError, match="Refusing to switch"):
        resolve_state_bucket("other-fleetmarshal-state", existing, ACCOUNT)
    assert resolve_state_bucket("", {}, ACCOUNT) == f"fleetmarshal-tf-state-{ACCOUNT}"


def test_dry_run_does_not_deploy_or_set_variables():
    aws = MemoryAws(oidc=True)
    gh = MemoryGh()
    result = command(
        [
            "--dry-run",
            "--region", "us-east-1",
            "--github-org", "acme",
            "--github-repo", "fleetmarshal",
            "--state-bucket", "acme-fleetmarshal-state",
        ],
        aws_factory=lambda region_name: aws,
        gh=gh,
        confirm=lambda message: False,
    )
    assert result["dryRun"] is True
    assert result["parameters"]["CreateOidcProvider"] == "false"
    assert result["parameters"]["CreateInstallerRole"] == "false"
    assert result["secrets"] == []
    assert aws.deployed == []
    assert gh.variables == {}
    assert ["gh", "variable", "set", "AWS_DEPLOY_ROLE_ARN", "--repo", "acme/fleetmarshal"] in result["commands"]
    assert ["gh", "variable", "set", "TF_STATE_BUCKET", "--repo", "acme/fleetmarshal"] in result["commands"]
    assert ["gh", "variable", "set", "TF_STATE_KMS_KEY_ARN", "--repo", "acme/fleetmarshal"] in result["commands"]
    assert ["gh", "variable", "set", "WORKFLOW_LOG_KMS_KEY_ARN", "--repo", "acme/fleetmarshal"] in result["commands"]
    assert "warns and skips" in result["workflowLogs"]["note"]
    assert result["workflowLogs"]["archiveEnabled"] is False
    assert result["config"]["logs"] is False
    assert all(cmd[3] != "BILLING_ENABLED" for cmd in result["commands"])
    assert result["config"]["billing"] is False
    assert result["config"]["waf"] is False
    assert result["config"]["ses"] is False
    assert result["config"]["landingZone"] is False
    assert result["config"]["dns"] is False
    assert all("secret" not in cmd for cmd in result["commands"])


def test_apply_sets_variables_and_no_secrets():
    aws = MemoryAws()
    gh = MemoryGh()
    result = command(
        [
            "--yes",
            "--region", "us-east-1",
            "--github-org", "acme",
            "--github-repo", "fleetmarshal",
            "--state-bucket", "acme-fleetmarshal-state",
        ],
        aws_factory=lambda region_name: aws,
        gh=gh,
        confirm=lambda message: False,
    )
    assert result["dryRun"] is False
    assert result["change"] == "created"
    assert result["secrets"] == []
    assert "BILLING_ENABLED" not in result["variables"]
    assert result["variables"]["AWS_DEPLOY_ROLE_ARN"] == ROLE
    assert result["variables"]["TF_STATE_KMS_KEY_ARN"] == KMS
    assert result["variables"]["WORKFLOW_LOG_KMS_KEY_ARN"] == LOG_KMS
    assert "BILLING_ENABLED" not in gh.variables
    assert gh.variables[("acme/fleetmarshal", "TF_STATE_BUCKET")] == "acme-fleetmarshal-state"
    assert aws.tokens == ["/fleetmarshal/policy-callback-token"]
    assert "CAPABILITY_NAMED_IAM" in aws.deployed[0]["capabilities"]
    assert "GitHubOidcProvider" in aws.deployed[0]["body"] or "CreateOidcProvider" in aws.deployed[0]["body"]


def test_second_apply_reports_unchanged(monkeypatch):
    plan = plan_bootstrap(
        account=ACCOUNT,
        region_name="us-east-1",
        github_owner="acme",
        github_repo_name="fleetmarshal",
        state_bucket="acme-fleetmarshal-state",
        create_oidc="true",
    )

    class Unchanged(MemoryAws):
        def deploy(self, name, body, parameters, capabilities):
            return "unchanged"

    aws = Unchanged()
    gh = MemoryGh()
    result = apply_bootstrap(plan, aws, gh, dry_run=False)
    assert result["change"] == "unchanged"
    assert "ENABLE_GOOGLE_IDP" not in gh.variables
    assert gh.variables[("acme/fleetmarshal", "AWS_DEPLOY_ROLE_ARN")] == ROLE


def test_cancel_does_not_deploy():
    aws = MemoryAws()
    with pytest.raises(InputError, match="Cancelled"):
        command(
            [
                "--region", "us-east-1",
                "--github-org", "acme",
                "--github-repo", "fleetmarshal",
                "--state-bucket", "acme-fleetmarshal-state",
            ],
            aws_factory=lambda region_name: aws,
            gh=MemoryGh(),
            confirm=lambda message: False,
        )
    assert aws.deployed == []


def test_omitted_region_comes_from_the_config_file():
    aws = MemoryAws()
    result = command(
        [
            "--dry-run",
            "--github-org", "acme",
            "--github-repo", "fleetmarshal",
            "--state-bucket", "acme-fleetmarshal-state",
        ],
        aws_factory=lambda region_name: aws,
        gh=MemoryGh(),
    )
    assert result["region"] == "us-east-1"
    assert result["config"]["billing"] is False
    assert aws.deployed == []


def test_missing_github_owner_fails_without_a_terminal():
    aws = MemoryAws()
    with pytest.raises(InputError, match="GitHub owner"):
        command(
            ["--region", "us-east-1", "--dry-run"],
            aws_factory=lambda region_name: aws,
            detect_repo=lambda: ("", ""),
        )


def test_boto_update_with_no_changes_is_success():
    class Session:
        def client(self, name, region_name=None):
            return object()

    account = BotoAccount(Session(), "us-east-1")

    class Cfn:
        def describe_stacks(self, StackName):
            return {"Stacks": [{"StackStatus": "UPDATE_COMPLETE", "Parameters": [], "Outputs": []}]}

        def update_stack(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "ValidationError", "Message": "No updates are to be performed."}},
                "UpdateStack",
            )

    account.cfn = Cfn()
    assert account.deploy("FleetMarshal-AccountBootstrap", "{}", {}, ["CAPABILITY_NAMED_IAM"]) == "unchanged"


def test_failed_stack_tells_you_to_delete_it():
    class Session:
        def client(self, name, region_name=None):
            return object()

    account = BotoAccount(Session(), "us-west-2")

    class Cfn:
        def describe_stacks(self, StackName):
            return {"Stacks": [{"StackStatus": "ROLLBACK_COMPLETE", "Parameters": []}]}

    account.cfn = Cfn()
    with pytest.raises(InputError, match="delete-stack"):
        account.stack("FleetMarshal-AccountBootstrap")


def test_bootstrap_entrypoints_call_the_module():
    script = (ROOT / "scripts" / "bootstrap.sh").read_text()
    makefile = (ROOT / "Makefile").read_text()
    assert "python3 -m installer bootstrap" in script
    assert "python3 -m installer bootstrap" in makefile
    mode = (ROOT / "scripts" / "bootstrap.sh").stat().st_mode
    assert mode & stat.S_IXUSR
