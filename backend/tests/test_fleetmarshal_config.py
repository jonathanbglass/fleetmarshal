"""fleetmarshal.yaml is the self-host config. GitHub variables override it."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from installer.config import load_config, parse_config, shell_assignments, summary  # noqa: E402


def test_committed_config_is_the_self_host_default():
    data = load_config(ROOT / "fleetmarshal.yaml")
    values = dict(shell_assignments(data))
    assert data["region"] == "us-east-1"
    assert data["billing"] is False
    assert values["BILLING_ENABLED"] == "false"
    assert values["ENABLE_GOOGLE_IDP"] == "false"
    assert values["ENABLE_WAF"] == "false"
    assert values["ENABLE_SES_DOMAIN"] == "false"
    assert values["LANDING_ZONE_ENABLED"] == "false"
    assert values["LOG_ARCHIVE_ENABLED"] == "false"
    assert values["LOG_ARCHIVE_TRANSITION_DAYS"] == "90"
    assert values["LOG_ARCHIVE_EXPIRY_DAYS"] == "365"
    assert values["LOG_ARCHIVE_OBJECT_LOCK"] == "false"
    assert values["LOG_ARCHIVE_OBJECT_LOCK_DAYS"] == "365"
    assert "LOG_ARCHIVE_BUCKET" not in values
    assert values["AWS_REGION"] == "us-east-1"
    assert "DOMAIN_NAME" not in values
    assert "SES_FROM_EMAIL" not in values
    assert "example.com" not in (ROOT / "fleetmarshal.yaml").read_text()
    overview = summary(data)
    assert overview["dns"] is False
    assert overview["landingZone"] is False
    assert overview["logs"] is False


def test_parser_keeps_comments_and_nested_values():
    data = parse_config(
        """
        # comment
        region: eu-west-1
        billing: true
        dns:
          domain_name: "app.example.com"
          zone_id: ""
        waf:
          enabled: false
          rate_limit: 1500
        """
    )
    assert data["region"] == "eu-west-1"
    assert data["billing"] is True
    assert data["dns"]["domain_name"] == "app.example.com"
    assert data["dns"]["zone_id"] == ""
    assert data["waf"]["rate_limit"] == 1500
    values = dict(shell_assignments(data))
    assert values["DOMAIN_NAME"] == "app.example.com"
    assert "ROUTE53_ZONE_ID" not in values
    assert values["WAF_RATE_LIMIT"] == "1500"
    assert values["ENABLE_WAF"] == "false"


def test_shell_loader_fills_empty_settings_and_keeps_github_overrides():
    loader = ROOT / "infra" / "scripts" / "load_fleetmarshal_config.sh"
    exporter = ROOT / "infra" / "scripts" / "export_tfvars.sh"
    script = f"""
set -euo pipefail
source "{loader}"
source "{exporter}"
printf 'billing=%s\\n' "$TF_VAR_enable_billing"
printf 'region=%s\\n' "$TF_VAR_aws_region"
printf 'waf=%s\\n' "$TF_VAR_enable_waf"
printf 'logs=%s\\n' "$TF_VAR_enable_workflow_log_archive"
printf 'transition=%s\\n' "$TF_VAR_workflow_log_transition_days"
"""
    filled = subprocess.run(["bash", "-c", script], cwd=ROOT, check=True, capture_output=True, text=True)
    assert "billing=false" in filled.stdout
    assert "region=us-east-1" in filled.stdout
    assert "waf=false" in filled.stdout
    assert "logs=false" in filled.stdout
    assert "transition=90" in filled.stdout

    override = subprocess.run(
        ["bash", "-c", "export BILLING_ENABLED=true; export AWS_REGION=eu-west-1; export LOG_ARCHIVE_ENABLED=true\n" + script],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "billing=true" in override.stdout
    assert "region=eu-west-1" in override.stdout
    assert "logs=true" in override.stdout


def test_workflows_load_the_config_before_credentials_and_tofu():
    for relative in (
        ".github/workflows/deploy-backend.yml",
        ".github/workflows/deploy-frontend.yml",
        ".github/workflows/installer-disconnect.yml",
        ".github/workflows/archive-workflow-logs.yml",
    ):
        text = (ROOT / relative).read_text()
        assert "source infra/scripts/load_fleetmarshal_config.sh" in text
        assert text.index("load_fleetmarshal_config.sh") < text.index("aws-region:")
