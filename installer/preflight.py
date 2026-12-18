"""Checks to run before apply. Each failure says what to change. Warnings do not stop apply."""
import os
import re
import sys
from pathlib import Path

from botocore.exceptions import ClientError

from installer.config import (
    WORKFLOW_LOG_BUCKET_PREFIX,
    WORKFLOW_LOG_KEY_ALIAS,
    load_config,
    workflow_log_bucket,
    workflow_log_enabled,
)
from installer.validate import InputError, region as valid_region

REPO_ROOT = Path(__file__).resolve().parents[1]
TOFU_PIN = REPO_ROOT / "infra" / ".opentofu-version"
CALLBACK_PARAMETER = "/fleetmarshal/policy-callback-token"


def _result(name, status, message):
    return {"name": name, "status": status, "message": message}


def ok(name, message):
    return _result(name, "ok", message)


def fail(name, message):
    return _result(name, "fail", message)


def skip(name, message):
    return _result(name, "skip", message)


def warn(name, message):
    return _result(name, "warn", message)


def check_python(version_info=None):
    info = version_info or sys.version_info
    found = f"{info[0]}.{info[1]}.{info[2]}"
    if info < (3, 11):
        return fail(
            "python",
            f"Python {found} is too old. Install Python 3.11 or newer and re-run preflight.",
        )
    return ok("python", f"Python {found}")


def check_tofu(run, pin_text):
    pin = pin_text.strip()
    result = run(["tofu", "version"])
    if result.returncode != 0:
        return fail(
            "opentofu",
            f"OpenTofu is not installed. Install {pin} (infra/.opentofu-version) and re-run preflight.",
        )
    text = f"{result.stdout or ''}{result.stderr or ''}"
    match = re.search(r"(\d+\.\d+\.\d+)", text)
    found = match.group(1) if match else ""
    if found != pin:
        return fail(
            "opentofu",
            f"OpenTofu {found or 'unknown'} does not match {pin}. Install the pinned version and re-run preflight.",
        )
    return ok("opentofu", f"OpenTofu {found}")


def check_aws_cli(run):
    result = run(["aws", "--version"])
    text = f"{result.stdout or ''}{result.stderr or ''}"
    if result.returncode != 0 or "aws-cli/" not in text:
        return fail(
            "aws-cli",
            "AWS CLI v2 is missing. Install it, configure an IAM admin, and re-run preflight.",
        )
    if "aws-cli/1." in text:
        return fail("aws-cli", "AWS CLI v1 is installed. Install AWS CLI v2 and re-run preflight.")
    return ok("aws-cli", text.strip().splitlines()[0])


def check_gh(run, in_actions):
    version = run(["gh", "--version"])
    if version.returncode != 0:
        return fail("gh", "GitHub CLI is missing. Install gh and run gh auth login, then re-run preflight.")
    if in_actions:
        return skip("gh", "GitHub Actions uses OIDC. gh auth on the runner is not required.")
    status = run(["gh", "auth", "status"])
    if status.returncode != 0:
        return fail("gh", "gh is not logged in. Run gh auth login, then re-run preflight.")
    return ok("gh", "gh is logged in")


def check_config(data, env_region):
    if not data:
        return fail(
            "config",
            "fleetmarshal.yaml is missing or empty. Restore it from the repository. Bootstrap and the deploy workflows read it.",
        )
    try:
        configured = valid_region(str(data.get("region") or ""))
    except InputError:
        return fail(
            "region",
            "fleetmarshal.yaml region is missing or not a region name. Set region, for example us-east-1.",
        )
    if not isinstance(data.get("billing", False), bool):
        return fail("config", "fleetmarshal.yaml billing must be true or false.")
    if env_region and env_region != configured:
        return fail(
            "region",
            f"AWS_REGION is {env_region} but fleetmarshal.yaml region is {configured}. Make them the same and re-run preflight.",
        )
    return ok("region", f"region {configured}")


def check_credentials(sts):
    try:
        identity = sts.get_caller_identity()
    except Exception as exc:
        return fail(
            "credentials",
            f"AWS credentials failed ({exc.__class__.__name__}). "
            "Configure an IAM admin in the platform account and re-run preflight. Do not use the root user.",
        )
    account = identity.get("Account", "")
    arn = identity.get("Arn", "")
    if not account or not arn:
        return fail("credentials", "STS returned no caller identity. Configure the AWS CLI and re-run preflight.")
    return ok("credentials", f"caller {arn}")


def check_state_bucket(s3, bucket, bucket_region):
    if not bucket:
        return fail(
            "state-bucket",
            "TF_STATE_BUCKET is unset. Run bash scripts/bootstrap.sh --yes, then re-run preflight.",
        )
    try:
        location = s3.get_bucket_location(Bucket=bucket)
    except ClientError as exc:
        code = exc.response["Error"].get("Code", "")
        if code in {"NoSuchBucket", "404", "NotFound"}:
            return fail(
                "state-bucket",
                f"State bucket {bucket} does not exist. Run bash scripts/bootstrap.sh --yes.",
            )
        return fail(
            "state-bucket",
            f"Cannot read state bucket {bucket} ({code}). Use the credentials that ran bootstrap.",
        )
    constraint = location.get("LocationConstraint") or "us-east-1"
    if constraint != bucket_region:
        return fail(
            "state-bucket",
            f"State bucket {bucket} is in {constraint}, but the config region is {bucket_region}. "
            "Use one region for the bucket and fleetmarshal.yaml.",
        )
    return ok("state-bucket", f"{bucket} in {constraint}")


def check_callback_parameter(ssm, name=CALLBACK_PARAMETER):
    try:
        ssm.get_parameter(Name=name)
    except ClientError as exc:
        code = exc.response["Error"].get("Code", "")
        if code == "ParameterNotFound":
            return fail(
                "callback-token",
                f"SSM parameter {name} is missing. Run bash scripts/bootstrap.sh --yes. It creates the parameter and does not print the value.",
            )
        return fail("callback-token", f"Cannot read {name} ({code}). Check IAM ssm:GetParameter on /fleetmarshal/*.")
    return ok("callback-token", f"{name} exists")


def check_zone(route53, data):
    # local.manage_zone in infra/locals.tf is domain_name set and route53_zone_id
    # empty. That apply creates the zone. dns.zone_id reuses a zone and does not create one.
    dns = data.get("dns") or {}
    domain = (dns.get("domain_name") or "").strip().rstrip(".").lower()
    zone_id = (dns.get("zone_id") or "").strip()
    frontend = (dns.get("frontend_hostname") or "").strip()
    api_host = (dns.get("api_hostname") or "").strip()
    if not domain and not zone_id and not frontend and not api_host:
        return skip(
            "zone",
            "DNS is off in fleetmarshal.yaml. The first deploy uses the CloudFront hostname. "
            "Set the registrar name servers only after you turn dns.domain_name on.",
        )
    if not domain and not zone_id:
        return fail(
            "zone",
            "dns.frontend_hostname or dns.api_hostname is set, but dns.domain_name and dns.zone_id are empty. "
            "Set dns.domain_name so apply creates the zone, or set dns.zone_id to a zone that already exists.",
        )
    try:
        if zone_id:
            response = route53.get_hosted_zone(Id=zone_id)
            zone = response["HostedZone"]
            name_servers = response.get("DelegationSet", {}).get("NameServers", [])
        else:
            zones = route53.list_hosted_zones_by_name(DNSName=domain, MaxItems="1").get("HostedZones", [])
            match = next(
                (item for item in zones if item.get("Name", "").rstrip(".").lower() == domain),
                None,
            )
            if match is None:
                return warn(
                    "zone",
                    f"No Route 53 hosted zone for {domain} yet. dns.zone_id is empty, so apply creates the zone. "
                    "After apply, set the route53_name_servers output at the registrar. OpenTofu cannot change the registrar.",
                )
            zone = match
            name_servers = route53.get_hosted_zone(Id=zone["Id"]).get("DelegationSet", {}).get("NameServers", [])
    except ClientError as exc:
        code = exc.response["Error"].get("Code", "")
        if zone_id and code in {"NoSuchHostedZone", "HostedZoneNotFound"}:
            return fail(
                "zone",
                f"Hosted zone {zone_id} does not exist. dns.zone_id tells OpenTofu to reuse a zone, and apply does not create one. "
                "Use an existing zone id, or clear dns.zone_id and set dns.domain_name so apply creates the zone.",
            )
        return fail(
            "zone",
            f"Route 53 lookup failed ({code}). Confirm the zone id and that this principal can get hosted zones.",
        )
    if not name_servers:
        return fail(
            "zone",
            f"Hosted zone {zone.get('Name', zone_id)} has no name servers. Recreate the public zone, then set those name servers at the registrar.",
        )
    listed = ", ".join(name_servers)
    return ok(
        "zone",
        f"Hosted zone {zone.get('Name', zone_id).rstrip('.')} name servers: {listed}. "
        "Set these at the registrar if they are not already. OpenTofu cannot change the registrar.",
    )


def check_ses(ses, sesv2, data):
    ses_config = data.get("ses") or {}
    if not ses_config.get("enabled"):
        return skip(
            "ses",
            "ses.enabled is false. No mail identity is required. "
            "Request SES production access in the console before sending to unverified addresses.",
        )
    domain = (ses_config.get("domain") or (data.get("dns") or {}).get("domain_name") or "").strip().rstrip(".").lower()
    if not domain:
        return fail(
            "ses",
            "ses.enabled is true but ses.domain is empty. Set ses.domain or dns.domain_name, or turn ses.enabled off.",
        )
    try:
        attrs = ses.get_identity_verification_attributes(Identities=[domain])
        status = attrs.get("VerificationAttributes", {}).get(domain, {}).get("VerificationStatus", "")
        account = sesv2.get_account()
    except ClientError as exc:
        code = exc.response["Error"].get("Code", "")
        return fail("ses", f"SES lookup for {domain} failed ({code}). Check ses:GetIdentityVerificationAttributes in this region.")
    notes = []
    if status != "Success":
        state = "not created yet" if not status else f"not verified ({status})"
        notes.append(
            f"SES identity {domain} is {state}. Apply creates the identity and the verification records. "
            "Mail waits until verification is Success."
        )
    if not account.get("ProductionAccessEnabled"):
        notes.append(
            "The account is still in the SES sandbox. Request production access in the SES console for this region. "
            "Until it is approved, mail only reaches verified addresses. A first apply can proceed."
        )
    if notes:
        return warn("ses", " ".join(notes))
    return ok("ses", f"{domain} is verified and production access is enabled")


def _whole_days(override, fallback):
    chosen = override if str(override or "").strip() else fallback
    if isinstance(chosen, bool):
        return None
    if isinstance(chosen, int):
        return chosen
    text = str(chosen).strip()
    if text.isdigit():
        return int(text)
    return None


def check_workflow_logs(data, env, sts, s3, kms):
    valid, enabled = workflow_log_enabled(data, env)
    if not valid:
        return fail("workflow-logs", enabled)
    if not enabled:
        return skip(
            "workflow-logs",
            "logs.archive_enabled is false. Deploy logs stay in GitHub. "
            "Re-run bash scripts/bootstrap.sh --yes, set logs.archive_enabled to true, then apply. "
            "The archive job skips until the bucket exists.",
        )
    logs = data.get("logs") or {}
    transition = _whole_days(env.get("LOG_ARCHIVE_TRANSITION_DAYS"), logs.get("transition_days", 90))
    expiry = _whole_days(env.get("LOG_ARCHIVE_EXPIRY_DAYS"), logs.get("expiry_days", 365))
    if transition is None or expiry is None or transition < 1 or expiry <= transition:
        return fail(
            "workflow-logs",
            "logs.transition_days must be at least 1 and logs.expiry_days must be greater than it.",
        )
    explicit = str(env.get("LOG_ARCHIVE_BUCKET") or logs.get("bucket") or "").strip()
    if explicit and not explicit.startswith(WORKFLOW_LOG_BUCKET_PREFIX):
        return fail(
            "workflow-logs",
            f"Log bucket {explicit} must start with {WORKFLOW_LOG_BUCKET_PREFIX} "
            "so the deploy role policy matches it.",
        )
    try:
        account = sts.get_caller_identity().get("Account", "")
    except Exception as exc:
        return fail("workflow-logs", f"Cannot read the account id ({exc.__class__.__name__}).")
    bucket = workflow_log_bucket(account, explicit)
    try:
        kms.describe_key(KeyId=WORKFLOW_LOG_KEY_ALIAS)
    except ClientError as exc:
        code = exc.response["Error"].get("Code", "")
        return fail(
            "workflow-logs",
            f"KMS alias {WORKFLOW_LOG_KEY_ALIAS} is not usable ({code}). "
            "Re-run bash scripts/bootstrap.sh --yes. It creates the key and grants the deploy role "
            "kms:Encrypt and kms:GenerateDataKey on it, without kms:Decrypt.",
        )
    try:
        s3.get_bucket_location(Bucket=bucket)
    except ClientError as exc:
        code = exc.response["Error"].get("Code", "")
        if code in {"NoSuchBucket", "404", "NotFound"}:
            return warn(
                "workflow-logs",
                f"Log bucket {bucket} does not exist yet. Apply creates it. "
                "The archive job warns and skips until the bucket exists.",
            )
        return fail(
            "workflow-logs",
            f"Cannot read log bucket {bucket} ({code}). Re-run bash scripts/bootstrap.sh --yes "
            "so the deploy role can manage fleetmarshal-workflow-logs-* buckets.",
        )
    return ok("workflow-logs", f"{bucket} exists. Archive uploads use s3:PutObject only.")


def run_preflight(data, *, env, run, aws, in_actions=False):
    """aws provides sts, s3, ssm, route53, ses, sesv2, and kms. run(argv) returns an object with returncode, stdout, stderr."""
    configured_region = str(data.get("region") or "")
    checks = [
        check_python(),
        check_tofu(run, (TOFU_PIN.read_text() if TOFU_PIN.is_file() else "1.13.11")),
        check_aws_cli(run),
        check_gh(run, in_actions),
        check_config(data, env.get("AWS_REGION", "")),
        check_credentials(aws.sts),
        check_state_bucket(
            aws.s3,
            env.get("TF_STATE_BUCKET", ""),
            configured_region or env.get("AWS_REGION") or "us-east-1",
        ),
        check_callback_parameter(aws.ssm),
        check_zone(aws.route53, data),
        check_ses(aws.ses, aws.sesv2, data),
        check_workflow_logs(data, env, aws.sts, aws.s3, aws.kms),
    ]
    if data.get("billing") is True:
        checks.append(fail(
            "billing",
            "billing is true. Create the Stripe SSM parameters before apply, or set billing: false in fleetmarshal.yaml.",
        ))
    else:
        checks.append(ok("billing", "billing is off. Stripe parameters are not required."))
    return checks


def format_report(checks):
    lines = [f"{item['status']:4}  {item['name']:16}  {item['message']}" for item in checks]
    failed = [item for item in checks if item["status"] == "fail"]
    warnings = [item for item in checks if item["status"] == "warn"]
    if failed:
        lines.append(f"{len(failed)} check(s) failed.")
    elif warnings:
        noun = "warning" if len(warnings) == 1 else "warnings"
        lines.append(f"preflight passed with {len(warnings)} {noun}.")
    else:
        lines.append("preflight passed.")
    return "\n".join(lines) + "\n"


class Completed:
    def __init__(self, returncode, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def command(argv=None):
    import argparse
    import subprocess  # version checks pass a fixed argv list and shell is not used  # nosec B404

    parser = argparse.ArgumentParser(
        prog="installer preflight",
        description="Check credentials, config, the zone, SES, and tool versions before apply.",
    )
    parser.add_argument("--config", default="")
    args = parser.parse_args(argv)
    path = Path(args.config) if args.config else REPO_ROOT / "fleetmarshal.yaml"
    data = load_config(path) if path.is_file() else {}
    if not path.is_file():
        data = {}

    class SessionAws:
        def __init__(self):
            import boto3
            chosen = os.environ.get("AWS_REGION") or str(data.get("region") or "us-east-1")
            session = boto3.Session(region_name=chosen)
            self.sts = session.client("sts", region_name=chosen)
            self.s3 = session.client("s3", region_name=chosen)
            self.ssm = session.client("ssm", region_name=chosen)
            self.route53 = session.client("route53")
            self.ses = session.client("ses", region_name=chosen)
            self.sesv2 = session.client("sesv2", region_name=chosen)
            self.kms = session.client("kms", region_name=chosen)

    def run(cmd):
        try:
            completed = subprocess.run(cmd, capture_output=True, text=True)  # noqa: S603 - argv lists are tofu, aws, and gh version checks  # nosec B603
        except FileNotFoundError:
            return Completed(127, "", f"{cmd[0]} not found")
        return completed

    checks = run_preflight(
        data,
        env=os.environ,
        run=run,
        aws=SessionAws(),
        in_actions=os.environ.get("GITHUB_ACTIONS") == "true",
    )
    sys.stdout.write(format_report(checks))
    if any(item["status"] == "fail" for item in checks):
        raise SystemExit(1)
