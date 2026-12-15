"""HTTP API for connecting a Terraform repository and proposing a pipeline."""

import json
from unittest.mock import patch

from moto import mock_aws

from tests.conftest import make_api_event, seed_user

SECRET = "tfc-secret-value-should-not-be-stored"
TFVARS_SECRET = "tfvars-secret-value-should-not-leak"

S3_FILES = {
    "infra/network/backend.tf": """
terraform {
  required_version = "= 1.6.6"
  backend "s3" {
    bucket         = "example-tf-state"
    key            = "network/terraform.tfstate"
    region         = "us-east-1"
    dynamodb_table = "example-tf-locks"
    encrypt        = true
  }
}
""",
    "infra/network/terraform.tfvars": f'environment = "prod"\ndb_password = "{TFVARS_SECRET}"\n',
    ".github/workflows/terraform.yml": """
name: terraform
on:
  pull_request:
jobs:
  plan:
    defaults:
      run:
        working-directory: infra/network
    steps:
      - run: terraform plan
""",
}

CLOUD_FILES = {
    "cloud/main.tf": """
terraform {
  cloud {
    organization = "example-org"
    workspaces { name = "app" }
  }
}
""",
}


def _bind(aws_mock):
    import terraform_repos
    terraform_repos.dynamodb = aws_mock
    terraform_repos.TABLE_NAME = "fleetmarshal-terraform-repos-test"
    return terraform_repos


def _event(method, body=None, repo_id=None, action=None, email="admin@test.com"):
    resource = "/terraform-repos"
    path = "/terraform-repos"
    params = {}
    if repo_id:
        params = {"id": repo_id}
        resource = "/terraform-repos/{id}"
        path = f"/terraform-repos/{repo_id}"
        if action:
            resource = f"/terraform-repos/{{id}}/{action}"
            path = f"{path}/{action}"
    event = make_api_event(body=body, path_params=params, email=email)
    event["httpMethod"] = method
    event["path"] = path
    event["resource"] = resource
    return event


class TestConnect:
    @mock_aws
    def test_admin_connects_and_lists_only_their_tenant(self, aws_mock):
        repos = _bind(aws_mock)
        seed_user(aws_mock)
        seed_user(aws_mock, email="other@test.com", tenant_id="t-other")

        created = repos.http(_event("POST", body={
            "repo": "example-org/infra",
            "branch": "main",
            "mode": "coexist",
            "stateBucket": "example-tf-state",
            "stateRegion": "us-east-1",
            "lockTable": "example-tf-locks",
            "files": S3_FILES,
        }), None)
        assert created["statusCode"] == 201
        body = json.loads(created["body"])
        assert body["repo"] == "example-org/infra"
        assert body["status"] == "ready"
        assert body["pipeline"]["roots"][0]["path"] == "infra/network"
        assert TFVARS_SECRET not in created["body"]

        listed = json.loads(repos.http(_event("GET"), None)["body"])
        assert len(listed) == 1

        other = json.loads(repos.http(_event("GET", email="other@test.com"), None)["body"])
        assert other == []
        missing = repos.http(_event("GET", repo_id=body["id"], email="other@test.com"), None)
        assert missing["statusCode"] == 404

    @mock_aws
    def test_viewer_cannot_connect(self, aws_mock):
        repos = _bind(aws_mock)
        seed_user(aws_mock, role="Viewer")
        result = repos.http(_event("POST", body={
            "repo": "example-org/infra",
            "mode": "coexist",
            "files": S3_FILES,
        }), None)
        assert result["statusCode"] == 403

    @mock_aws
    def test_rejects_a_bad_repo_name_and_a_duplicate(self, aws_mock):
        repos = _bind(aws_mock)
        seed_user(aws_mock)
        bad = repos.http(_event("POST", body={"repo": "not a repo", "mode": "coexist"}), None)
        assert bad["statusCode"] == 400
        first = repos.http(_event("POST", body={
            "repo": "example-org/infra",
            "mode": "coexist",
            "files": S3_FILES,
        }), None)
        assert first["statusCode"] == 201
        again = repos.http(_event("POST", body={
            "repo": "example-org/infra",
            "mode": "adopt",
            "files": S3_FILES,
        }), None)
        assert again["statusCode"] == 409

    @mock_aws
    def test_tfc_token_is_not_stored(self, aws_mock):
        repos = _bind(aws_mock)
        seed_user(aws_mock)
        seen = {}

        def fake_fetch(hostname, organization, token, getter=None):
            seen["token"] = token
            return {
                "reachable": True,
                "hostname": hostname,
                "organization": organization,
                "workspaces": [{
                    "name": "from-api",
                    "organization": organization,
                    "workingDirectory": "cloud",
                    "terraformVersion": "1.6.6",
                    "variables": [{"name": "api_token", "sensitive": True}],
                }],
                "policySets": [],
            }

        with patch("terraform_repos.fetch_tfc", fake_fetch):
            created = repos.http(_event("POST", body={
                "repo": "example-org/infra",
                "mode": "coexist",
                "stateBucket": "example-tf-state",
                "stateRegion": "us-east-1",
                "lockTable": "example-tf-locks",
                "files": CLOUD_FILES,
                "tfcToken": SECRET,
            }), None)
        assert created["statusCode"] == 201
        assert seen["token"] == SECRET
        assert SECRET not in created["body"]
        body = json.loads(created["body"])
        assert body["pipeline"]["tfc"]["reachable"] is True
        assert body["pipeline"]["roots"][0]["name"] == "from-api"
        stored = repos.dynamodb.Table(repos.TABLE_NAME).get_item(Key={"id": body["id"]})["Item"]
        assert SECRET not in json.dumps(stored, default=str)


class TestPropose:
    @mock_aws
    def test_dry_run_does_not_open_a_pull_request(self, aws_mock):
        repos = _bind(aws_mock)
        seed_user(aws_mock)
        created = json.loads(repos.http(_event("POST", body={
            "repo": "example-org/infra",
            "mode": "adopt",
            "stateBucket": "example-tf-state",
            "stateRegion": "us-east-1",
            "lockTable": "example-tf-locks",
            "files": S3_FILES,
        }), None)["body"])
        with patch("terraform_repos.open_pull_request") as open_pr:
            result = repos.http(_event(
                "POST", repo_id=created["id"], action="propose",
                body={"dryRun": True, "files": S3_FILES},
            ), None)
        open_pr.assert_not_called()
        assert result["statusCode"] == 200
        body = json.loads(result["body"])
        contents = body["proposal"]["contents"]
        assert ".github/workflows/fleetmarshal-plan.yml" in contents
        assert ".github/workflows/fleetmarshal-apply.yml" in contents
        assert TFVARS_SECRET not in result["body"]
        assert "pullRequest" not in body["proposal"]

    @mock_aws
    def test_propose_opens_a_pull_request_on_a_new_branch(self, aws_mock):
        repos = _bind(aws_mock)
        seed_user(aws_mock)
        created = json.loads(repos.http(_event("POST", body={
            "repo": "example-org/infra",
            "mode": "adopt",
            "stateBucket": "example-tf-state",
            "stateRegion": "us-east-1",
            "lockTable": "example-tf-locks",
            "files": S3_FILES,
        }), None)["body"])

        def _open(repo, base, files, title, body, token):
            assert repo == "example-org/infra"
            assert base == "main"
            assert token == "pat"
            assert ".github/workflows/fleetmarshal-apply.yml" in files
            assert TFVARS_SECRET not in json.dumps(files)
            return {
                "branch": "fleetmarshal/propose-abc123",
                "prUrl": "https://github.com/example-org/infra/pull/4",
                "prNumber": 4,
                "commitSha": "abc123",
            }

        event = _event("POST", repo_id=created["id"], action="propose", body={"files": S3_FILES})
        with patch("terraform_repos.resolve_token", return_value="pat"), patch(
            "terraform_repos.open_pull_request", side_effect=_open
        ):
            result = repos.http(event, None)
        assert result["statusCode"] == 200
        body = json.loads(result["body"])
        assert body["status"] == "proposed"
        assert body["lastProposal"]["branch"].startswith("fleetmarshal/")
        assert body["proposal"]["pullRequest"]["prNumber"] == 4

    @mock_aws
    def test_disconnects(self, aws_mock):
        repos = _bind(aws_mock)
        seed_user(aws_mock)
        created = json.loads(repos.http(_event("POST", body={
            "repo": "example-org/infra",
            "mode": "coexist",
            "files": S3_FILES,
        }), None)["body"])
        event = _event("DELETE", repo_id=created["id"])
        result = repos.http(event, None)
        assert result["statusCode"] == 204
        listed = json.loads(repos.http(_event("GET"), None)["body"])
        assert listed == []
