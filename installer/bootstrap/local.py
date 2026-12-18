"""One-command bootstrap for an account you already administer.

Deploys the account CloudFormation template (state bucket, S3 lock lifecycle,
GitHub OIDC provider, and deploy role), then sets the GitHub Actions variables
the deploy workflows read. Re-running updates the same stack and overwrites
the same variables. Billing stays off.

The deploy workflows do not read GitHub Actions secrets. This command does
not set any.
"""
import json
import subprocess  # passed through as the command runner; callers pass a fixed argv list  # nosec B404
import sys
from pathlib import Path

from botocore.exceptions import ClientError

from installer.bootstrap.render import TEMPLATE_PATH
from installer.config import load_config, summary
from installer.handoff.plan import plan_handoff
from installer.validate import InputError, account_id, bucket_name, github_name, region, role_name

REPO_ROOT = Path(__file__).resolve().parents[2]
ACCOUNT_GITHUB_VARIABLES = (
    "AWS_DEPLOY_ROLE_ARN",
    "TF_STATE_BUCKET",
    "TF_STATE_KMS_KEY_ARN",
    "WORKFLOW_LOG_KMS_KEY_ARN",
)

STACK_NAME = "FleetMarshal-AccountBootstrap"
CALLBACK_PARAMETER = "/fleetmarshal/policy-callback-token"
DEPLOY_ROLE_NAME = "fleetmarshal-github-deploy"
TEMPLATE_BODY_LIMIT = 51200
OIDC_SUFFIX = "oidc-provider/token.actions.githubusercontent.com"

BUSY_STATUSES = {
    "CREATE_IN_PROGRESS",
    "UPDATE_IN_PROGRESS",
    "DELETE_IN_PROGRESS",
    "UPDATE_COMPLETE_CLEANUP_IN_PROGRESS",
    "ROLLBACK_IN_PROGRESS",
    "UPDATE_ROLLBACK_IN_PROGRESS",
}
FAILED_CREATE_STATUSES = {"ROLLBACK_COMPLETE", "ROLLBACK_FAILED", "CREATE_FAILED"}


def template_body():
    """Compact JSON. The pretty file is over CloudFormation's 51200-byte body limit."""
    body = json.dumps(json.loads(TEMPLATE_PATH.read_text()), separators=(",", ":"))
    if len(body.encode("utf-8")) > TEMPLATE_BODY_LIMIT:
        raise InputError(
            "The bootstrap template is larger than the CloudFormation template body limit."
        )
    return body


def default_state_bucket(account):
    return bucket_name(f"fleetmarshal-tf-state-{account_id(account)}", "state bucket")


def access_logs_bucket(state_bucket):
    return bucket_name(f"{state_bucket}-logs", "access logs bucket")


def resolve_state_bucket(requested, existing_parameters, account):
    existing = (existing_parameters or {}).get("StateBucketName", "")
    if existing and requested and requested != existing:
        raise InputError(
            f"Stack already uses state bucket {existing}. Refusing to switch it to {requested}."
        )
    if existing and not requested:
        return existing
    if requested:
        return bucket_name(requested, "state bucket")
    return default_state_bucket(account)


def resolve_create_oidc(explicit, oidc_exists, existing_value):
    """Keep a stack's current choice. On first create, reuse a provider that is already there."""
    if explicit in ("true", "false"):
        if explicit == "true" and oidc_exists and existing_value != "true":
            raise InputError(
                "This account already has a GitHub OIDC provider. Re-run with --create-oidc false."
            )
        return explicit
    if existing_value in ("true", "false"):
        return existing_value
    return "false" if oidc_exists else "true"


def stack_parameter_map(stack):
    if not stack:
        return {}
    return {
        item["ParameterKey"]: item.get("ParameterValue", "")
        for item in stack.get("Parameters", [])
    }


def plan_bootstrap(
    *,
    account,
    region_name,
    github_owner,
    github_repo_name,
    state_bucket,
    create_oidc,
    state_object_key="fleetmarshal/terraform.tfstate",
    deploy_role_name=DEPLOY_ROLE_NAME,
    stack_name=STACK_NAME,
    access_logs=None,
):
    owner = github_name(github_owner, "GitHub owner")
    repo = github_name(github_repo_name, "GitHub repository")
    bucket = bucket_name(state_bucket, "state bucket")
    logs = access_logs_bucket(bucket) if not access_logs else bucket_name(access_logs, "access logs bucket")
    if create_oidc not in ("true", "false"):
        raise InputError("--create-oidc must be true or false")
    role = role_name(deploy_role_name, "deploy role")
    # Validate the names the handoff will publish. The KMS ARN is a stack output.
    handoff = plan_handoff(
        github_owner=owner,
        github_repo=repo,
        deploy_role_arn=f"arn:aws:iam::{account_id(account)}:role/{role}",
        state_bucket=bucket,
        region_name=region(region_name),
        kms_key_arn=(
            f"arn:aws:kms:{region(region_name)}:{account_id(account)}:"
            "key/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        ),
        state_object_key=state_object_key,
    )
    parameters = {
        "GitHubOrg": owner,
        "GitHubRepo": repo,
        "StateBucketName": bucket,
        "AccessLogsBucketName": logs,
        "StateKey": handoff["variables"]["TF_STATE_KEY"],
        "DeployRoleName": role,
        "CreateOidcProvider": create_oidc,
        "CreateInstallerRole": "false",
        "InstallerRoleName": "FleetMarshalInstaller",
        "InstallerPrincipalArn": "",
        "ExternalId": "",
    }
    variables = dict(handoff["variables"])
    variables["TF_STATE_KMS_KEY_ARN"] = "<stack output StateKmsKeyArn>"
    variables["WORKFLOW_LOG_KMS_KEY_ARN"] = "<stack output WorkflowLogKmsKeyArn>"
    return {
        "stackName": stack_name,
        "region": handoff["variables"]["AWS_REGION"],
        "account": account_id(account),
        "parameters": parameters,
        "capabilities": ["CAPABILITY_NAMED_IAM"],
        "owner": owner,
        "repo": repo,
        "repository": handoff["fullName"],
        "variables": variables,
        "secrets": [],
        "secretsNote": (
            "Deploy workflows assume the OIDC role and do not read GitHub Actions secrets. "
            "This command does not set secrets."
        ),
        "callbackParameter": CALLBACK_PARAMETER,
        "githubVariables": list(ACCOUNT_GITHUB_VARIABLES),
        "lock": {
            "mode": "opentofu-s3-lockfile",
            "object": f"{handoff['variables']['TF_STATE_KEY']}.tflock",
        },
    }


def apply_bootstrap(plan, aws, gh, *, dry_run=False):
    names = plan.get("githubVariables") or list(ACCOUNT_GITHUB_VARIABLES)
    commands = [
        ["gh", "variable", "set", name, "--repo", plan["repository"]]
        for name in names
    ]
    preview = {
        "dryRun": True,
        "stackName": plan["stackName"],
        "region": plan["region"],
        "parameters": plan["parameters"],
        "lock": plan["lock"],
        "variables": {name: plan["variables"][name] for name in names},
        "commands": commands,
        "secrets": [],
        "secretsNote": plan["secretsNote"],
        "callbackParameter": plan["callbackParameter"],
    }
    if dry_run:
        return preview

    body = template_body()
    change = aws.deploy(plan["stackName"], body, plan["parameters"], plan["capabilities"])
    outputs = aws.outputs(plan["stackName"])
    handoff = plan_handoff(
        github_owner=plan["owner"],
        github_repo=plan["repo"],
        deploy_role_arn=outputs["DeployRoleArn"],
        state_bucket=outputs["StateBucketName"],
        region_name=outputs.get("Region") or plan["region"],
        kms_key_arn=outputs["StateKmsKeyArn"],
        state_object_key=outputs.get("StateKey") or plan["parameters"]["StateKey"],
    )
    account_variables = {}
    for name in names:
        if name == "WORKFLOW_LOG_KMS_KEY_ARN":
            account_variables[name] = outputs["WorkflowLogKmsKeyArn"]
            continue
        account_variables[name] = handoff["variables"][name]
    for name, value in account_variables.items():
        gh.set_variable(plan["repository"], name, value)
    callback = aws.ensure_callback_token(plan["callbackParameter"])
    return {
        "dryRun": False,
        "change": change,
        "stackName": plan["stackName"],
        "region": plan["region"],
        "lock": plan["lock"],
        "variables": account_variables,
        "secrets": [],
        "secretsNote": plan["secretsNote"],
        "callbackParameter": callback,
        "commands": commands,
    }


def _prompt(label, default=""):
    if not sys.stdin.isatty():
        hint = f" Default is {default}." if default else ""
        raise InputError(f"Missing {label}.{hint} Pass the flag, or run this in a terminal.")
    shown = f" [{default}]" if default else ""
    answer = input(f"{label}{shown}: ").strip()
    return answer or default


def _confirm(message):
    if not sys.stdin.isatty():
        raise InputError(f"{message} Re-run with --yes to skip this prompt.")
    answer = input(f"{message} [y/N]: ").strip().lower()
    return answer in {"y", "yes"}


def detect_github_repo(run):
    result = run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "-q", ".nameWithOwner"],
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        return "", ""
    text = (result.stdout or "").strip()
    if "/" not in text:
        return "", ""
    owner, repo = text.split("/", 1)
    return owner, repo


def command(argv=None, *, aws_factory=None, gh=None, prompt=None, confirm=None, detect_repo=None, run=None):
    """Parse flags, discover the account, and apply or print the plan."""
    import argparse

    parser = argparse.ArgumentParser(
        prog="installer bootstrap",
        description=(
            "Create or update the state bucket, S3 lock lifecycle, GitHub OIDC deploy role, "
            "and the GitHub Actions variables for this repository. Idempotent. "
            "Pass --dry-run to print the plan."
        ),
    )
    parser.add_argument("--region", default="")
    parser.add_argument("--github-org", default="")
    parser.add_argument("--github-repo", default="")
    parser.add_argument("--state-bucket", default="")
    parser.add_argument("--state-key", default="")
    parser.add_argument("--stack-name", default=STACK_NAME)
    parser.add_argument("--create-oidc", default="", choices=("", "true", "false"))
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--config", default="")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    ask = prompt or _prompt
    ok = confirm or _confirm
    config_path = Path(args.config) if args.config else REPO_ROOT / "fleetmarshal.yaml"
    config = load_config(config_path)
    region_name = region(args.region or str(config.get("region") or "") or ask("AWS region", "us-east-1"))
    factory = aws_factory or (lambda chosen: BotoAccount(__import__("boto3").Session(), chosen))
    aws = factory(region_name)
    account = aws.account_id()
    current = aws.stack(args.stack_name)
    existing = stack_parameter_map(current)
    owner = args.github_org
    repo_name = args.github_repo
    if not owner or not repo_name:
        detected_owner, detected_repo = (detect_repo or (lambda: detect_github_repo(run or subprocess.run)))()
        owner = owner or detected_owner
        repo_name = repo_name or detected_repo
    owner = owner or ask("GitHub owner")
    repo_name = repo_name or ask("GitHub repository")
    bucket = resolve_state_bucket(args.state_bucket, existing, account)
    create_oidc = resolve_create_oidc(
        args.create_oidc,
        aws.oidc_provider_exists(),
        existing.get("CreateOidcProvider", ""),
    )
    planned = plan_bootstrap(
        account=account,
        region_name=region_name,
        github_owner=owner,
        github_repo_name=repo_name,
        state_bucket=bucket,
        create_oidc=create_oidc,
        state_object_key=args.state_key or str(config.get("state_key") or "") or existing.get("StateKey") or "fleetmarshal/terraform.tfstate",
        stack_name=args.stack_name,
        access_logs=existing.get("AccessLogsBucketName") or None,
    )
    if not args.dry_run and not args.yes:
        if not ok(f"Create or update stack {args.stack_name} in {region_name}"):
            raise InputError("Cancelled.")
    github = gh if gh is not None else GhCli(run)
    result = apply_bootstrap(planned, aws, github, dry_run=args.dry_run)
    logs_cfg = config.get("logs") or {}
    result["workflowLogs"] = {
        "archiveEnabled": bool(logs_cfg.get("archive_enabled", False)),
        "note": (
            "Bootstrap creates the workflow log KMS key and does not create the log bucket. "
            "OpenTofu creates that bucket on the apply after logs.archive_enabled is true. "
            "Until the bucket exists, the archive job warns and skips."
        ),
    }
    result["config"] = summary(config)
    result["configFile"] = str(config_path) if config_path.is_file() else ""
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return result


class GhCli:
    """Sets Actions variables with `gh`. Values go on stdin, not argv."""

    def __init__(self, run=None):
        self._run = run or subprocess.run

    def set_variable(self, repository, name, value):
        result = self._run(
            ["gh", "variable", "set", name, "--repo", repository],
            input=value if str(value).endswith("\n") else f"{value}\n",
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or "gh failed").strip()
            raise InputError(f"gh variable set {name} failed: {detail}")


class BotoAccount:
    def __init__(self, session, region_name):
        self.region = region(region_name)
        self.sts = session.client("sts", region_name=self.region)
        self.iam = session.client("iam", region_name=self.region)
        self.cfn = session.client("cloudformation", region_name=self.region)
        self.ssm = session.client("ssm", region_name=self.region)

    def account_id(self):
        return account_id(self.sts.get_caller_identity()["Account"])

    def oidc_provider_exists(self):
        providers = self.iam.list_open_id_connect_providers().get("OpenIDConnectProviderList", [])
        return any(item.get("Arn", "").endswith(OIDC_SUFFIX) for item in providers)

    def stack(self, name):
        try:
            found = self.cfn.describe_stacks(StackName=name)["Stacks"]
        except ClientError as exc:
            message = exc.response["Error"].get("Message", "")
            code = exc.response["Error"].get("Code", "")
            if code == "ValidationError" and "does not exist" in message:
                return None
            raise
        current = found[0]
        status = current.get("StackStatus", "")
        if status in BUSY_STATUSES:
            raise InputError(f"Stack {name} is {status}. Wait for it to finish, then re-run.")
        if status in FAILED_CREATE_STATUSES:
            raise InputError(
                f"Stack {name} is {status}. Delete it, then re-run: "
                f"aws cloudformation delete-stack --stack-name {name} --region {self.region}"
            )
        return current

    def deploy(self, name, template_body_text, parameters, capabilities):
        params = [
            {"ParameterKey": key, "ParameterValue": value}
            for key, value in parameters.items()
        ]
        existing = self.stack(name)
        if existing is None:
            self.cfn.create_stack(
                StackName=name,
                TemplateBody=template_body_text,
                Parameters=params,
                Capabilities=capabilities,
            )
            self.cfn.get_waiter("stack_create_complete").wait(StackName=name)
            return "created"
        try:
            self.cfn.update_stack(
                StackName=name,
                TemplateBody=template_body_text,
                Parameters=params,
                Capabilities=capabilities,
            )
        except ClientError as exc:
            message = exc.response["Error"].get("Message", "")
            if "No updates are to be performed" in message:
                return "unchanged"
            raise
        self.cfn.get_waiter("stack_update_complete").wait(StackName=name)
        return "updated"

    def outputs(self, name):
        current = self.stack(name)
        if current is None:
            raise InputError(f"Stack {name} has no outputs.")
        return {item["OutputKey"]: item["OutputValue"] for item in current.get("Outputs", [])}

    def ensure_callback_token(self, name=CALLBACK_PARAMETER):
        try:
            self.ssm.get_parameter(Name=name)
            return "present"
        except ClientError as exc:
            if exc.response["Error"].get("Code") != "ParameterNotFound":
                raise
        import secrets
        self.ssm.put_parameter(
            Name=name,
            Type="SecureString",
            Value=secrets.token_hex(32),
            Overwrite=False,
        )
        return "created"
