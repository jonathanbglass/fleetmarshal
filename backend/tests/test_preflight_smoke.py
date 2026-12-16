"""Preflight fails with a next step. Smoke checks the site, API, auth, and a scan."""
import sys
from pathlib import Path

from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from installer.preflight import Completed, run_preflight  # noqa: E402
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
    def __init__(self, *, bucket_region="us-east-1", ses_status="Success", production=False, zone=True):
        self.sts = self
        self.s3 = self
        self.ssm = self
        self.route53 = self
        self.ses = self
        self.sesv2 = self
        self.bucket_region = bucket_region
        self.ses_status = ses_status
        self.production = production
        self.zone = zone

    def get_caller_identity(self):
        return {"Account": "123456789012", "Arn": "arn:aws:iam::123456789012:role/admin"}

    def get_bucket_location(self, Bucket):
        if Bucket == "missing-bucket":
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

    def get_identity_verification_attributes(self, Identities):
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
    assert all(item["status"] != "fail" for item in checks)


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


def test_preflight_ses_sandbox_says_to_request_production_access():
    checks = run_preflight(
        _config(ses={"enabled": True, "domain": "app.example.com"}),
        env={"AWS_REGION": "us-east-1", "TF_STATE_BUCKET": "acme-fleetmarshal-state"},
        run=_tools(),
        aws=FakeAws(ses_status="Success", production=False),
    )
    ses = _by_name(checks)["ses"]
    assert ses["status"] == "fail"
    assert "production access" in ses["message"]
    assert "sandbox" in ses["message"]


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
            "connection_id": "",
        },
    )
    scan = _by_name(checks)["scan"]
    assert scan["status"] == "fail"
    assert "SMOKE_CONNECTION_ID" in scan["message"]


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
