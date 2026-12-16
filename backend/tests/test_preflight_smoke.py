"""Preflight fails with a next step. Smoke checks the site, API, auth, and a scan."""
import sys
from pathlib import Path

from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from installer.cognito_srp import AwsSrp, format_timestamp  # noqa: E402
from installer.preflight import Completed, format_report, run_preflight  # noqa: E402
from installer.smoke import command as smoke_command  # noqa: E402
from installer.smoke import run_smoke  # noqa: E402


def _run(responses):
    def run(cmd):
        key = tuple(cmd)
        if key not in responses:
            return Completed(127, "", f"{cmd[0]} not found")
        return responses[key]
    return run


def _tools():
    return _run({
        ("tofu", "version"): Completed(0, "OpenTofu v1.13.11\n"),
        ("aws", "--version"): Completed(0, "aws-cli/2.15.0 Python/3.11.0 Linux\n"),
        ("gh", "--version"): Completed(0, "gh version 2.40.0\n"),
        ("gh", "auth", "status"): Completed(0, "logged in\n"),
    })


class FakeAws:
    def __init__(
        self,
        *,
        bucket_region="us-east-1",
        ses_status="Success",
        production=False,
        zone=True,
        ses_error="",
        log_key_missing=False,
        log_bucket_missing=False,
    ):
        self.sts = self
        self.s3 = self
        self.ssm = self
        self.route53 = self
        self.ses = self
        self.sesv2 = self
        self.kms = self
        self.bucket_region = bucket_region
        self.ses_status = ses_status
        self.production = production
        self.zone = zone
        self.ses_error = ses_error
        self.log_key_missing = log_key_missing
        self.log_bucket_missing = log_bucket_missing

    def get_caller_identity(self):
        return {"Account": "123456789012", "Arn": "arn:aws:iam::123456789012:role/admin"}

    def describe_key(self, KeyId):
        if self.log_key_missing or KeyId != "alias/fleetmarshal-workflow-logs":
            raise ClientError({"Error": {"Code": "NotFoundException", "Message": "no"}}, "DescribeKey")
        return {"KeyMetadata": {"KeyId": "workflow-log-key"}}

    def get_bucket_location(self, Bucket):
        if Bucket == "missing-bucket" or (
            self.log_bucket_missing and str(Bucket).startswith("fleetmarshal-workflow-logs-")
        ):
            raise ClientError({"Error": {"Code": "NoSuchBucket", "Message": "no"}}, "GetBucketLocation")
        constraint = None if self.bucket_region == "us-east-1" else self.bucket_region
        return {"LocationConstraint": constraint}

    def get_parameter(self, Name):
        return {"Parameter": {"Name": Name}}

    def get_hosted_zone(self, Id):
        if not self.zone:
            raise ClientError({"Error": {"Code": "NoSuchHostedZone", "Message": "no"}}, "GetHostedZone")
        return {
            "HostedZone": {"Name": "app.example.com.", "Id": Id},
            "DelegationSet": {"NameServers": ["ns-1.example.net", "ns-2.example.net"]},
        }

    def list_hosted_zones_by_name(self, DNSName, MaxItems="1"):
        if not self.zone:
            return {"HostedZones": []}
        name = DNSName if str(DNSName).endswith(".") else f"{DNSName}."
        return {"HostedZones": [{"Name": name, "Id": "/hostedzone/Z0000000000000000000A"}]}

    def get_identity_verification_attributes(self, Identities):
        if self.ses_error:
            raise ClientError({"Error": {"Code": self.ses_error, "Message": "no"}}, "GetIdentityVerificationAttributes")
        if not self.ses_status:
            return {"VerificationAttributes": {}}
        return {"VerificationAttributes": {Identities[0]: {"VerificationStatus": self.ses_status}}}

    def get_account(self):
        return {"ProductionAccessEnabled": self.production}


def _config(**overrides):
    data = {
        "region": "us-east-1",
        "billing": False,
        "google_idp": False,
        "dns": {},
        "ses": {"enabled": False},
        "waf": {"enabled": False},
        "landing_zone": {"enabled": False},
    }
    data.update(overrides)
    return data


def _by_name(checks):
    return {item["name"]: item for item in checks}


def test_preflight_passes_for_the_self_host_defaults():
    checks = run_preflight(
        _config(),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(),
    )
    named = _by_name(checks)
    assert named["credentials"]["status"] == "ok"
    assert named["region"]["status"] == "ok"
    assert named["zone"]["status"] == "skip"
    assert named["ses"]["status"] == "skip"
    assert named["billing"]["status"] == "ok"
    assert named["opentofu"]["status"] == "ok"
    assert named["workflow-logs"]["status"] == "skip"
    assert all(item["status"] != "fail" for item in checks)


def test_preflight_missing_log_bucket_warns_when_archiving_is_on():
    checks = run_preflight(
        _config(logs={"archive_enabled": True, "transition_days": 90, "expiry_days": 365}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(log_bucket_missing=True),
    )
    item = _by_name(checks)["workflow-logs"]
    assert item["status"] == "warn"
    assert "fleetmarshal-workflow-logs-123456789012" in item["message"]
    assert "does not exist yet" in item["message"]
    assert all(check["status"] != "fail" for check in checks)


def test_preflight_log_archive_override_wins_over_yaml():
    checks = run_preflight(
        _config(),
        env={
            "AWS_REGION": "us-east-1",
            "TF_STATE_BUCKET": "acme-fleetmarshal-state",
            "LOG_ARCHIVE_ENABLED": "true",
        },
        run=_tools(),
        aws=FakeAws(log_bucket_missing=True),
    )
    assert _by_name(checks)["workflow-logs"]["status"] == "warn"


def test_preflight_missing_log_key_points_at_bootstrap():
    checks = run_preflight(
        _config(logs={"archive_enabled": True}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(log_key_missing=True),
    )
    item = _by_name(checks)["workflow-logs"]
    assert item["status"] == "fail"
    assert "bootstrap.sh" in item["message"]
    assert "kms:Decrypt" in item["message"]


def test_preflight_region_mismatch_says_which_values_differ():
    checks = run_preflight(
        _config(),
        env={"AWS_REGION": "eu-west-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(),
    )
    region = _by_name(checks)["region"]
    assert region["status"] == "fail"
    assert "eu-west-1" in region["message"]
    assert "us-east-1" in region["message"]


def test_preflight_missing_bucket_points_at_bootstrap():
    checks = run_preflight(
        _config(),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "missing-bucket"},
        run=_tools(),
        aws=FakeAws(),
    )
    bucket = _by_name(checks)["state-bucket"]
    assert bucket["status"] == "fail"
    assert "bootstrap.sh" in bucket["message"]


def test_preflight_ses_sandbox_warns_so_the_first_apply_can_proceed():
    checks = run_preflight(
        _config(ses={"enabled": True, "domain": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(ses_status="Success", production=False),
    )
    ses = _by_name(checks)["ses"]
    assert ses["status"] == "warn"
    assert "production access" in ses["message"]
    assert "sandbox" in ses["message"]
    assert all(item["status"] != "fail" for item in checks)
    assert "preflight passed with 1 warning." in format_report(checks)


def test_preflight_ses_missing_identity_warns_because_apply_creates_it():
    checks = run_preflight(
        _config(ses={"enabled": True, "domain": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(ses_status=None, production=True),
    )
    ses = _by_name(checks)["ses"]
    assert ses["status"] == "warn"
    assert "not created yet" in ses["message"]
    assert "app.example.com" in ses["message"]
    assert all(item["status"] != "fail" for item in checks)


def test_preflight_ses_warns_for_a_missing_identity_and_the_sandbox():
    checks = run_preflight(
        _config(ses={"enabled": True, "domain": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(ses_status="", production=False),
    )
    ses = _by_name(checks)["ses"]
    assert ses["status"] == "warn"
    assert "not created yet" in ses["message"]
    assert "sandbox" in ses["message"]
    assert all(item["status"] != "fail" for item in checks)


def test_preflight_ses_without_a_domain_fails():
    checks = run_preflight(
        _config(ses={"enabled": True, "domain": ""}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(),
    )
    ses = _by_name(checks)["ses"]
    assert ses["status"] == "fail"
    assert "ses.domain" in ses["message"]


def test_preflight_ses_access_denied_still_fails():
    checks = run_preflight(
        _config(ses={"enabled": True, "domain": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(ses_error="AccessDenied"),
    )
    ses = _by_name(checks)["ses"]
    assert ses["status"] == "fail"
    assert "AccessDenied" in ses["message"]


def test_preflight_wrong_tofu_version_names_the_pin():
    checks = run_preflight(
        _config(),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_run({
            ("tofu", "version"): Completed(0, "OpenTofu v1.6.0\n"),
            ("aws", "--version"): Completed(0, "aws-cli/2.15.0\n"),
            ("gh", "--version"): Completed(0, "gh version 2.40.0\n"),
            ("gh", "auth", "status"): Completed(0, ""),
        }),
        aws=FakeAws(),
    )
    tofu = _by_name(checks)["opentofu"]
    assert tofu["status"] == "fail"
    assert "1.13.11" in tofu["message"]
    assert "1.6.0" in tofu["message"]


def test_preflight_missing_zone_warns_when_apply_creates_it():
    checks = run_preflight(
        _config(dns={"domain_name": "app.example.com", "zone_id": ""}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(zone=False),
    )
    zone = _by_name(checks)["zone"]
    assert zone["status"] == "warn"
    assert "app.example.com" in zone["message"]
    assert "apply creates the zone" in zone["message"]
    assert all(item["status"] != "fail" for item in checks)


def test_preflight_missing_zone_id_fails():
    checks = run_preflight(
        _config(dns={"zone_id": "Z0000000000000000000A", "domain_name": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(zone=False),
    )
    zone = _by_name(checks)["zone"]
    assert zone["status"] == "fail"
    assert "Z0000000000000000000A" in zone["message"]
    assert "does not exist" in zone["message"]


def test_preflight_hostname_without_a_zone_source_fails():
    checks = run_preflight(
        _config(dns={"api_hostname": "api.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(),
    )
    zone = _by_name(checks)["zone"]
    assert zone["status"] == "fail"
    assert "dns.domain_name" in zone["message"]


def test_preflight_existing_domain_zone_lists_name_servers():
    checks = run_preflight(
        _config(dns={"domain_name": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(zone=True),
    )
    zone = _by_name(checks)["zone"]
    assert zone["status"] == "ok"
    assert "ns-1.example.net" in zone["message"]


def test_preflight_verified_ses_with_production_access_is_ok():
    checks = run_preflight(
        _config(ses={"enabled": True, "domain": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(ses_status="Success", production=True),
    )
    assert _by_name(checks)["ses"]["status"] == "ok"


def test_preflight_zone_lists_name_servers():
    checks = run_preflight(
        _config(dns={"zone_id": "Z0000000000000000000A", "domain_name": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(),
    )
    zone = _by_name(checks)["zone"]
    assert zone["status"] == "ok"
    assert "ns-1.example.net" in zone["message"]
    assert "registrar" in zone["message"]


class FakeCognito:
    def __init__(self, token="token-1"):
        self.token = token
        self.calls = 0

    def sign_in(self, username, password, client_id):
        self.calls += 1
        assert password == "secret-value"
        return self.token


def test_smoke_covers_site_api_auth_and_scan():
    seen = []

    def get(url, headers=None):
        seen.append(("GET", url, headers))
        if url.endswith("/profile"):
            assert headers["Authorization"] == "token-1"
            return 200, '{"email":"smoke@example.com"}'
        if "resolve-idp" in url:
            return 200, '{"ssoEnabled": false}'
        return 200, "<html><title>FleetMarshal</title></html>"

    def post(url, headers=None, body=None):
        seen.append(("POST", url, headers))
        assert url.endswith("/scan/conn-1")
        assert headers["Authorization"] == "token-1"
        return 202, '{"jobId":"job-1"}'

    checks = run_smoke(get, post, FakeCognito(), {
        "app_url": "https://app.example.com",
        "api_url": "https://api.example.com/prod",
        "username": "smoke@example.com",
        "password": "secret-value",
        "client_id": "client",
        "user_pool_id": "us-east-1_Example",
        "connection_id": "conn-1",
    })
    named = _by_name(checks)
    assert named["site"]["status"] == "ok"
    assert named["api"]["status"] == "ok"
    assert named["auth"]["status"] == "ok"
    assert named["scan"]["status"] == "ok"
    assert "secret-value" not in named["auth"]["message"]


def test_smoke_missing_connection_says_how_to_set_it():
    def get(url, headers=None):
        if "resolve-idp" in url:
            return 200, '{"ssoEnabled": false}'
        if url.endswith("/profile"):
            return 200, "{}"
        return 200, "<html>FleetMarshal</html>"

    checks = run_smoke(
        get,
        lambda *args, **kwargs: (500, "no"),
        FakeCognito(),
        {
            "app_url": "https://app.example.com",
            "api_url": "https://api.example.com/prod",
            "username": "smoke@example.com",
            "password": "secret-value",
            "client_id": "client",
            "user_pool_id": "us-east-1_Example",
            "connection_id": "",
        },
    )
    scan = _by_name(checks)["scan"]
    assert scan["status"] == "fail"
    assert "SMOKE_CONNECTION_ID" in scan["message"]


def test_smoke_missing_pool_id_asks_for_srp_settings():
    def get(url, headers=None):
        if "resolve-idp" in url:
            return 200, '{"ssoEnabled": false}'
        return 200, "<html>FleetMarshal</html>"

    checks = run_smoke(
        get,
        lambda *args, **kwargs: (202, "{}"),
        FakeCognito(),
        {
            "app_url": "https://app.example.com",
            "api_url": "https://api.example.com/prod",
            "username": "smoke@example.com",
            "password": "secret-value",
            "client_id": "client",
            "user_pool_id": "",
            "connection_id": "conn-1",
        },
    )
    auth = _by_name(checks)["auth"]
    assert auth["status"] == "fail"
    assert "SMOKE_USER_POOL_ID" in auth["message"]
    assert "USER_SRP_AUTH" in auth["message"]
    assert "USER_PASSWORD_AUTH" not in auth["message"]
    assert "secret-value" not in auth["message"]


def test_smoke_allow_skip_when_the_url_is_unset(capsys, monkeypatch):
    monkeypatch.delenv("SMOKE_APP_URL", raising=False)
    smoke_command(["--allow-skip"])
    assert "smoke skipped" in capsys.readouterr().out


def test_workflows_run_preflight_and_keep_smoke_optional():
    backend = (ROOT / ".github/workflows/deploy-backend.yml").read_text()
    frontend = (ROOT / ".github/workflows/deploy-frontend.yml").read_text()
    assert "python3 -m installer preflight" in backend
    assert "python3 -m installer preflight" in frontend
    assert "python3 -m installer smoke" in frontend
    assert "vars.SMOKE_APP_URL" in frontend
    assert "secrets.SMOKE_PASSWORD" in frontend
    smoke_job = frontend.split("\n  smoke:", 1)[1]
    assert "workflow_dispatch" in smoke_job
    assert "SMOKE_USER_POOL_ID" in smoke_job
    assert "USER_PASSWORD_AUTH" not in frontend
    assert (
        "(github.event_name == 'workflow_dispatch' || (github.event_name == 'push' && github.ref == 'refs/heads/main')) && vars.SMOKE_APP_URL != ''"
        in smoke_job
    )


def test_srp_rejects_a_pool_id_without_the_region_prefix():
    from installer.cognito_srp import SrpAuthError

    try:
        AwsSrp("smoke@example.com", "secret-value", "not-a-pool", "client", None)
    except SrpAuthError as exc:
        assert exc.response["Error"]["Code"] == "InvalidUserPoolId"
    else:
        raise AssertionError("expected SrpAuthError")


def test_smoke_signs_in_with_srp_and_does_not_send_the_password():
    import base64
    import datetime

    seen = []
    # Built here so the fixture is the words "secret-block", not a random-looking literal.
    secret_block = base64.b64encode(b"secret-block").decode("ascii")

    class FakeIdp:
        def initiate_auth(self, **kwargs):
            seen.append(kwargs)
            return {
                "ChallengeName": "PASSWORD_VERIFIER",
                "ChallengeParameters": {
                    "USER_ID_FOR_SRP": "user-1",
                    "USERNAME": "user-1",
                    "SALT": "a1b2c3d4e5f60718",
                    "SRP_B": "c3" * 64,
                    "SECRET_BLOCK": secret_block,
                },
            }

        def respond_to_auth_challenge(self, **kwargs):
            seen.append(kwargs)
            return {"AuthenticationResult": {"IdToken": "token-srp"}}

    moment = datetime.datetime(2026, 12, 16, 3, 26, 0)
    token = AwsSrp(
        "smoke@example.com",
        "secret-value",
        "us-east-1_Example",
        "client",
        FakeIdp(),
        small_a=123456789,
        now=moment,
    ).authenticate()
    assert token == "token-srp"
    started = seen[0]
    assert started["AuthFlow"] == "USER_SRP_AUTH"
    assert "PASSWORD" not in started["AuthParameters"]
    assert started["AuthParameters"]["USERNAME"] == "smoke@example.com"
    assert "secret-value" not in str(started)
    claim = seen[1]["ChallengeResponses"]
    assert seen[1]["ChallengeName"] == "PASSWORD_VERIFIER"
    assert claim["TIMESTAMP"] == format_timestamp(moment)
    assert claim["USERNAME"] == "user-1"
    assert claim["PASSWORD_CLAIM_SECRET_BLOCK"] == secret_block
    assert "secret-value" not in str(claim)
    # HMAC bytes for small_a=123456789, salt a1b2c3d4e5f60718, SRP_B c3*64,
    # secret block "secret-block", pool us-east-1_Example, user-1, timestamp above.
    # Matches an independent BigInt implementation of the same SRP steps.
    assert list(base64.b64decode(claim["PASSWORD_CLAIM_SIGNATURE"])) == [
        181, 127, 79, 207, 209, 140, 114, 237, 76, 200, 243, 135,
        61, 16, 165, 13, 74, 158, 26, 50, 173, 168, 168, 71,
        240, 14, 74, 127, 45, 135, 101, 195,
    ]
    assert started["AuthParameters"]["SRP_A"].startswith("4f03")
