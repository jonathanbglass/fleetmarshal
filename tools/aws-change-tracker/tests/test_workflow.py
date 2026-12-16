"""The workflow and the role module stay maintainer-only and narrowly scoped."""

from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
WORKFLOW = (REPO / ".github" / "workflows" / "aws-change-tracker.yml").read_text(encoding="utf-8")
ROLE = (REPO / "tools" / "aws-change-tracker" / "infra" / "main.tf").read_text(encoding="utf-8")


def test_workflow_is_gated_dry_run_and_least_privilege():
    assert "pull_request:" not in WORKFLOW
    assert "cron:" in WORKFLOW
    assert "AWS_CHANGE_TRACKER_ENABLED" in WORKFLOW
    assert "AWS_CHANGE_TRACKER_DRY_RUN" in WORKFLOW
    assert "dry_run:" in WORKFLOW
    assert "default: true" in WORKFLOW
    assert "contents: read" in WORKFLOW
    assert "contents: write" not in WORKFLOW
    assert "issues: write" in WORKFLOW
    assert "id-token: write" in WORKFLOW
    assert "actions: write" in WORKFLOW
    assert "grok-4.20-0309-non-reasoning" in WORKFLOW
    assert "amazon.nova" not in WORKFLOW
    assert "bedrock" not in WORKFLOW
    assert "::add-mask::" in WORKFLOW
    assert "secretsmanager get-secret-value" in WORKFLOW
    assert 'echo "$key"' not in WORKFLOW
    assert "echo $key" not in WORKFLOW


def test_role_module_can_only_read_the_one_secret():
    assert ROLE.count("secretsmanager:GetSecretValue") == 1
    assert "kms:Decrypt" in ROLE
    assert "bedrock" not in ROLE
    assert "s3:" not in ROLE
    assert "dynamodb:" not in ROLE
    assert "iam:PassRole" not in ROLE
    assert "aws_secretsmanager_secret" in ROLE
    assert "aws_iam_role" in ROLE
    assert "token.actions.githubusercontent.com" in ROLE
    assert 'Resource = "*"' not in ROLE
    assert "ACCOUNT_ID" in ROLE
