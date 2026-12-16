"""Command line for bootstrap, handoff, and disconnect.

Tokens and the signing key are environment variables:
  GITHUB_INSTALLATION_ID (uses the shared GitHub App in backend/github_repo.py)
  FLEETMARSHAL_GITHUB_TOKEN (fallback when no installation id is set)
  FLEETMARSHAL_INSTALLER_EXTERNAL_ID
  FLEETMARSHAL_HANDOFF_SIGNING_KEY
"""
import argparse
import json
import os
import sys

from installer.bootstrap.local import command as bootstrap_command
from installer.preflight import command as preflight_command
from installer.smoke import command as smoke_command
from installer.validate import InputError
from installer.bootstrap.quick_create import quick_create_url
from installer.bootstrap.render import write_templates
from installer.disconnect.aws import delete_installer_role
from installer.disconnect.report import (
    build_report,
    generate_signing_key,
    retained_customer_resources,
    sign_report,
    utc_now,
)
from installer.handoff.apply import apply_handoff
from installer.handoff.github import client_from_environment
from installer.handoff.plan import plan_handoff
from installer.verify import verify_bootstrap


def _env(name):
    value = os.environ.get(name, "")
    if not value.strip():
        raise SystemExit(f"{name} is not set")
    return value


def _cmd_preflight(args):
    argv = ["--config", args.config] if args.config else []
    preflight_command(argv)


def _cmd_smoke(args):
    argv = ["--allow-skip"] if args.allow_skip else []
    smoke_command(argv)


def _cmd_bootstrap(args):
    argv = []
    if args.region:
        argv.extend(["--region", args.region])
    if args.github_org:
        argv.extend(["--github-org", args.github_org])
    if args.github_repo:
        argv.extend(["--github-repo", args.github_repo])
    if args.state_bucket:
        argv.extend(["--state-bucket", args.state_bucket])
    if args.state_key:
        argv.extend(["--state-key", args.state_key])
    if args.stack_name:
        argv.extend(["--stack-name", args.stack_name])
    if args.create_oidc:
        argv.extend(["--create-oidc", args.create_oidc])
    if args.yes:
        argv.append("--yes")
    if args.config:
        argv.extend(["--config", args.config])
    if args.dry_run:
        argv.append("--dry-run")
    try:
        bootstrap_command(argv)
    except InputError as exc:
        raise SystemExit(str(exc)) from exc


def _cmd_render(_args):
    paths = write_templates()
    for path in paths:
        print(path)


def _cmd_quick_create(args):
    url = quick_create_url(
        region_name=args.region,
        template_url=args.template_url,
        github_org=args.github_org,
        github_repo=args.github_repo,
        state_bucket=args.state_bucket,
        access_logs_bucket=args.access_logs_bucket or None,
        installer_principal_arn=args.installer_principal_arn,
        external_id_value=args.external_id or os.environ.get("FLEETMARSHAL_INSTALLER_EXTERNAL_ID", ""),
        create_oidc=args.create_oidc,
        create_installer_role=args.create_installer_role,
    )
    print(url)


def _cmd_handoff(args):
    plan = plan_handoff(
        github_owner=args.github_org,
        github_repo=args.github_repo,
        deploy_role_arn=args.deploy_role_arn,
        state_bucket=args.state_bucket,
        region_name=args.region,
        kms_key_arn=args.kms_key_arn,
        template_repository=args.template or "",
    )
    result = apply_handoff(client_from_environment(), plan)
    print(json.dumps(result, indent=2))


def _cmd_verify(args):
    import boto3

    external = os.environ.get("FLEETMARSHAL_INSTALLER_EXTERNAL_ID", "")
    if args.role_arn:
        if not external:
            raise SystemExit("FLEETMARSHAL_INSTALLER_EXTERNAL_ID is not set")
        sts = boto3.client("sts", region_name=args.region)
        assumed = sts.assume_role(
            RoleArn=args.role_arn,
            RoleSessionName="fleetmarshal-verify",
            ExternalId=external,
        )
        creds = assumed["Credentials"]
        session = boto3.Session(
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
            region_name=args.region,
        )
    else:
        session = boto3.Session(region_name=args.region)
    result = verify_bootstrap(
        session.client("iam"),
        session.client("s3"),
        deploy_role_name=args.deploy_role_name,
        state_bucket=args.state_bucket,
    )
    print(json.dumps(result, indent=2))


def _cmd_disconnect(args):
    import boto3

    session = boto3.Session(region_name=args.region)
    identity = session.client("sts").get_caller_identity()
    record = delete_installer_role(
        session.client("iam"),
        args.role_name,
        caller_arn=identity["Arn"],
    )
    removed = [record]
    removed.append({"type": "github-installation", "status": "not_used"})
    report = build_report(
        generated_at=utc_now(),
        account=identity["Account"],
        region_name=args.region,
        removed=removed,
        retained=retained_customer_resources(
            deploy_role_arn=args.deploy_role_arn,
            state_bucket=args.state_bucket,
            kms_key_arn=args.kms_key_arn,
            repository=f"{args.github_org}/{args.github_repo}",
        ),
    )
    signed = sign_report(report, _env("FLEETMARSHAL_HANDOFF_SIGNING_KEY"))
    destination = args.output or "fleetmarshal-disconnect-report.json"
    with open(destination, "w", encoding="utf-8") as handle:
        json.dump(signed, handle, indent=2)
        handle.write("\n")
    print(destination)


def _cmd_signing_key(_args):
    sys.stdout.write(generate_signing_key())


def main(argv=None):
    parser = argparse.ArgumentParser(prog="installer")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("render").set_defaults(func=_cmd_render)
    preflight = sub.add_parser("preflight", description="Check credentials, config, the zone, SES, and tool versions before apply.")
    preflight.add_argument("--config", default="")
    preflight.set_defaults(func=_cmd_preflight)
    smoke = sub.add_parser("smoke", description="Check the site, the API, auth, and a scan after deploy.")
    smoke.add_argument("--allow-skip", action="store_true")
    smoke.set_defaults(func=_cmd_smoke)

    bootstrap = sub.add_parser(
        "bootstrap",
        description=(
            "Create or update the state bucket, S3 lock, GitHub OIDC deploy role, "
            "and Actions variables. Idempotent. --dry-run prints the plan."
        ),
    )
    bootstrap.add_argument("--region", default="", help="AWS region. Prompted when omitted in a terminal.")
    bootstrap.add_argument("--github-org", default="", help="GitHub owner. Detected with gh when omitted.")
    bootstrap.add_argument("--github-repo", default="", help="GitHub repository. Detected with gh when omitted.")
    bootstrap.add_argument("--state-bucket", default="", help="State bucket. Defaults to fleetmarshal-tf-state-<account>.")
    bootstrap.add_argument("--state-key", default="", help="State object key. Default fleetmarshal/terraform.tfstate.")
    bootstrap.add_argument("--stack-name", default="", help="CloudFormation stack name. Default FleetMarshal-AccountBootstrap.")
    bootstrap.add_argument(
        "--create-oidc",
        default="",
        choices=("true", "false"),
        help="Create the GitHub OIDC provider. Default reuses a provider that already exists.",
    )
    bootstrap.add_argument("--config", default="", help="Config file. Default fleetmarshal.yaml.")
    bootstrap.add_argument("--yes", action="store_true", help="Skip the confirmation prompt.")
    bootstrap.add_argument("--dry-run", action="store_true", help="Print the plan. Do not change AWS or GitHub.")
    bootstrap.set_defaults(func=_cmd_bootstrap)
    sub.add_parser("generate-signing-key").set_defaults(func=_cmd_signing_key)

    quick = sub.add_parser("quick-create")
    quick.add_argument("--region", required=True)
    quick.add_argument("--template-url", required=True)
    quick.add_argument("--github-org", required=True)
    quick.add_argument("--github-repo", required=True)
    quick.add_argument("--state-bucket", required=True)
    quick.add_argument("--access-logs-bucket")
    quick.add_argument("--installer-principal-arn", default="")
    quick.add_argument("--external-id", default="")
    quick.add_argument("--create-oidc", default="true", choices=("true", "false"))
    quick.add_argument("--create-installer-role", default="true", choices=("true", "false"))
    quick.set_defaults(func=_cmd_quick_create)

    handoff = sub.add_parser("handoff")
    handoff.add_argument("--github-org", required=True)
    handoff.add_argument("--github-repo", required=True)
    handoff.add_argument("--deploy-role-arn", required=True)
    handoff.add_argument("--state-bucket", required=True)
    handoff.add_argument("--region", required=True)
    handoff.add_argument("--kms-key-arn", required=True)
    handoff.add_argument("--template", default="")
    handoff.set_defaults(func=_cmd_handoff)

    verify = sub.add_parser("verify")
    verify.add_argument("--region", required=True)
    verify.add_argument("--state-bucket", required=True)
    verify.add_argument("--deploy-role-name", default="fleetmarshal-github-deploy")
    verify.add_argument("--role-arn", default="")
    verify.set_defaults(func=_cmd_verify)

    disconnect = sub.add_parser("disconnect")
    disconnect.add_argument("--region", required=True)
    disconnect.add_argument("--role-name", default="FleetMarshalInstaller")
    disconnect.add_argument("--deploy-role-arn", required=True)
    disconnect.add_argument("--state-bucket", required=True)
    disconnect.add_argument("--kms-key-arn", required=True)
    disconnect.add_argument("--github-org", required=True)
    disconnect.add_argument("--github-repo", required=True)
    disconnect.add_argument("--output", default="")
    disconnect.set_defaults(func=_cmd_disconnect)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
