"""Deploy credentials are not available to pull_request runs."""
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from installer.bootstrap.render import render_template  # noqa: E402
WORKFLOWS = [
    REPO_ROOT / ".github" / "workflows" / "deploy-backend.yml",
    REPO_ROOT / ".github" / "workflows" / "deploy-frontend.yml",
]


def test_deploy_role_trust_is_main_only():
    template = render_template()
    statement = template["Resources"]["DeployRole"]["Properties"]["AssumeRolePolicyDocument"]["Statement"][0]
    subject = statement["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"]
    assert subject == {"Fn::Sub": "repo:${GitHubOrg}/${GitHubRepo}:ref:refs/heads/main"}
    assert "pull_request" not in json.dumps(statement)
    assert "StringLike" not in statement["Condition"]

    documented = json.loads((REPO_ROOT / "docs" / "github-oidc-deploy-role-trust.json").read_text())
    documented_sub = documented["Statement"][0]["Condition"]["StringEquals"][
        "token.actions.githubusercontent.com:sub"
    ]
    assert documented_sub == "repo:YOUR_GITHUB_ORG/YOUR_GITHUB_REPO:ref:refs/heads/main"
    assert "pull_request" not in json.dumps(documented)


def test_deploy_workflows_do_not_request_credentials_for_pull_requests():
    for path in WORKFLOWS:
        text = path.read_text()
        assert "\n  pull_request:" not in text
        lines = text.splitlines()
        guarded = False
        for index, line in enumerate(lines):
            if "role-to-assume: ${{ vars.AWS_DEPLOY_ROLE_ARN }}" not in line:
                continue
            window = "\n".join(lines[max(0, index - 6):index])
            assert "github.ref == 'refs/heads/main'" in window
            guarded = True
        assert guarded
        assert 'GITHUB_REF}" != "refs/heads/main"' in text
