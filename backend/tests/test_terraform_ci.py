"""Detection and GitHub Actions generation for a connected Terraform repository."""

import json
import textwrap

import pytest

from terraform_ci import (
    PipelineError,
    analyze,
    fetch_tfc,
    generate,
    parse_hcl_blocks,
    proposal_text,
)


SECRET = "super-secret-value-should-not-leak"
ACCOUNT = "123456789012"

STATE = {
    "bucket": "example-tf-state",
    "region": "us-east-1",
    "lockTable": "example-tf-locks",
}


def _tree():
    raw = {
        "infra/network/backend.tf": '''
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
        ''',
        "infra/network/main.tf": f'''
            provider "aws" {{
              region              = "us-west-2"
              allowed_account_ids = ["{ACCOUNT}"]
            }}
            # brace in a comment should not open a block {{
            variable "db_password" {{
              default = "{SECRET}"
            }}
            locals {{
              note = "braces {{ stay }} inside a string"
            }}
        ''',
        "infra/network/terraform.tfvars": f'''
            environment = "prod"
            db_password = "{SECRET}"
        ''',
        "infra/network/.terraform/providers/hidden.tf": '''
            terraform { backend "s3" { bucket = "hidden" key = "x" region = "us-east-1" } }
        ''',
        "modules/vpc/main.tf": 'variable "cidr" { default = "10.0.0.0/16" }\n',
        ".github/workflows/terraform.yml": '''
            name: terraform
            on:
              pull_request:
              push:
                branches: [main]
              schedule:
                - cron: "15 4 * * 1"
            jobs:
              plan:
                environment: production
                defaults:
                  run:
                    working-directory: infra/network
                steps:
                  - run: terraform plan
                    env:
                      TF_VAR_db_password: ${{ secrets.DB_PASSWORD }}
        ''',
        "Jenkinsfile": '''
            pipeline {
              triggers { cron('H 4 * * *') }
              stages { stage('plan') { steps { sh 'terraform plan' } } }
            }
        ''',
        ".gitlab-ci.yml": '''
            plan:
              rules:
                - if: $CI_PIPELINE_SOURCE == "merge_request_event"
              script:
                - terraform plan
              when: manual
        ''',
        "atlantis.yaml": '''
            version: 3
            projects:
              - name: network
                dir: infra/network
                terraform_version: 1.6.6
            workflows:
              default:
                plan:
                  steps: [plan]
        ''',
        "live/app/terragrunt.hcl": '''
            dependency "network" {
              config_path = "../../infra/network"
            }
            terraform {
              source = "../modules/app"
            }
        ''',
        "live/app/main.tf": '''
            terraform {
              backend "s3" {
                bucket = "example-tf-state"
                key    = "app/terraform.tfstate"
                region = "us-east-1"
              }
            }
        ''',
        "cloud/main.tf": '''
            terraform {
              cloud {
                organization = "example-org"
                workspaces { name = "cloud-net" }
              }
            }
            provider "aws" {
              region = "eu-west-1"
            }
        ''',
        "tfe/workspaces.tf": '''
            provider "tfe" {
              hostname = "tfe.example.com"
            }
            resource "tfe_workspace" "cloud" {
              name              = "from-tfe"
              organization      = "example-org"
              working_directory = "cloud"
              terraform_version = "1.7.5"
            }
            resource "tfe_variable" "token" {
              key          = "api_token"
              value        = "%s"
              sensitive    = true
              workspace_id = tfe_workspace.cloud.id
            }
            resource "tfe_policy_set" "guard" {
              name = "org-guard"
              kind = "sentinel"
            }
            resource "tfe_variable_set" "shared" {
              name = "shared-vars"
            }
            resource "tfe_run_trigger" "after_network" {
              workspace_id  = tfe_workspace.cloud.id
              sourceable_id = tfe_workspace.missing.id
            }
            resource "tfe_workspace" "ghost" {
              name              = "ghost"
              organization      = "example-org"
              working_directory = "does/not/exist"
            }
        ''' % SECRET,
        "bitbucket-pipelines.yml": "image: atlassian/default-image:3\npipelines:\n  default:\n    - step:\n        script:\n          - echo hello\n",
        "azure-pipelines.yml": "trigger:\n  - main\npool:\n  vmImage: ubuntu-latest\nsteps:\n  - script: echo hi\n",
        "env0.yml": "version: 1\n",
        ".spacelift/config.yml": "version: 1\nstacks:\n  - name: network\n    path: infra/network\n",
        ".scalr/scalr.yml": "workspaces: []\n",
    }
    return {path: textwrap.dedent(content).lstrip("\n") for path, content in raw.items()}


def test_hcl_ignores_braces_in_strings_comments_and_heredocs():
    text = '''
        resource "example" "one" {
          note = "brace { inside }"
          # comment with a brace {
          script = <<-EOT
            echo "{"
          EOT
          count = 1
        }
    '''
    blocks = parse_hcl_blocks(text)
    assert len(blocks) == 1
    assert blocks[0][0] == 'resource "example" "one"'
    assert 'count = 1' in blocks[0][1]


def test_detects_roots_ci_and_keeps_secret_values_out_of_the_model():
    model = analyze(
        _tree(),
        repo="example-org/infra",
        branch="main",
        mode="adopt",
        state=STATE,
    )
    by_path = {root["path"]: root for root in model["roots"]}
    network = by_path["infra/network"]
    assert network["version"] == "1.6.6"
    assert network["backend"]["type"] == "s3"
    assert network["statePlan"] == "reuse"
    assert network["accounts"] == [ACCOUNT]
    assert network["regions"] == ["us-west-2"]
    assert "pull_request" in network["triggers"]
    assert "push" in network["triggers"]
    assert network["approvals"] is True
    assert any(item["name"] == "db_password" and item["sensitive"] for item in network["variables"])
    assert any(item["name"] == "environment" and item["source"].startswith("tfvars:") for item in network["variables"])
    assert any(item["name"] == "DB_PASSWORD" for item in network["secrets"])

    app = by_path["live/app"]
    assert app["tool"] == "terragrunt"
    assert app["dependsOn"] == ["infra/network"]
    assert app["statePlan"] == "reuse"
    assert app["state"]["lockTable"] == "example-tf-locks"

    cloud = by_path["cloud"]
    assert cloud["backend"]["type"] == "cloud"
    assert cloud["backend"]["workspace"] == "from-tfe"
    assert cloud["version"] == "1.7.5"
    assert cloud["statePlan"] == "propose"
    assert cloud["migration"] == "tfc"
    assert any(item["name"] == "api_token" and item["sensitive"] for item in cloud["variables"])
    assert any(check["kind"] == "sentinel" and check["name"] == "org-guard" for check in cloud["policyChecks"])

    kinds = {engine["kind"] for engine in model["engines"]}
    assert {
        "github_actions", "jenkins", "gitlab_ci", "atlantis", "bitbucket_pipelines",
        "azure_pipelines", "env0", "spacelift", "scalr", "terragrunt", "tfc_cloud", "tfe_provider",
    } <= kinds
    bitbucket = next(engine for engine in model["engines"] if engine["kind"] == "bitbucket_pipelines")
    assert bitbucket["runsTerraform"] is False

    assert "modules/vpc" in model["candidates"]
    assert ".terraform/" not in json.dumps(model["roots"])
    blob = json.dumps(model)
    assert SECRET not in blob
    assert any("ghost" in note and "does/not/exist" in note for note in model["undetermined"])


def test_tfc_api_overrides_file_sources_and_drops_values():
    api = {
        "reachable": True,
        "hostname": "tfe.example.com",
        "organization": "example-org",
        "workspaces": [{
            "name": "from-api",
            "organization": "example-org",
            "workingDirectory": "cloud",
            "terraformVersion": "1.8.2",
            "variables": [
                {"name": "api_token", "sensitive": True, "value": SECRET},
                {"name": "environment", "sensitive": False, "value": "prod"},
            ],
        }],
        "policySets": [{"name": "from-api", "kind": "sentinel"}],
    }
    model = analyze(_tree(), repo="example-org/infra", branch="main", mode="adopt", state=STATE, tfc_api=api)
    cloud = next(root for root in model["roots"] if root["path"] == "cloud")
    assert cloud["version"] == "1.8.2"
    assert cloud["versionSource"] == "tfc_api"
    assert cloud["backend"]["hostname"] == "tfe.example.com"
    assert cloud["backend"]["workspace"] == "from-api"
    assert model["tfc"]["reachable"] is True
    assert "tfc_api" in model["tfc"]["sourcesUsed"]
    assert SECRET not in json.dumps(model)
    names = {item["name"] for item in cloud["variables"]}
    assert "api_token" in names
    assert "environment" in names


def test_tfc_api_miss_still_uses_the_provider_and_cloud_block():
    model = analyze(
        _tree(),
        repo="example-org/infra",
        branch="main",
        mode="coexist",
        state=STATE,
        tfc_api={"reachable": False, "reason": "no token"},
    )
    assert model["tfc"]["reachable"] is False
    assert any("Terraform Cloud API" in note for note in model["tfc"]["interview"])
    cloud = next(root for root in model["roots"] if root["path"] == "cloud")
    assert cloud["name"] == "from-tfe"


def test_fetch_tfc_strips_values_and_reports_http_failure():
    def getter(url, token):
        assert token == "not-stored"
        if url.endswith("/vars"):
            return {"data": [{"attributes": {"key": "api_token", "value": SECRET, "sensitive": True}}]}
        if "policy-sets" in url:
            raise RuntimeError("denied")
        return {"data": [{
            "id": "ws-abc",
            "attributes": {
                "name": "cloud-net",
                "working-directory": "cloud",
                "terraform-version": "1.6.6",
            },
        }]}

    report = fetch_tfc("app.terraform.io", "example-org", "not-stored", getter)
    assert report["reachable"] is True
    assert report["workspaces"][0]["variables"] == [
        {"name": "api_token", "sensitive": True, "category": None}
    ]
    assert SECRET not in json.dumps(report)
    assert report["policySets"] is None

    def down(url, token):
        raise RuntimeError("down")

    missed = fetch_tfc("app.terraform.io", "example-org", "token", down)
    assert missed["reachable"] is False
    assert "token" not in missed["reason"]


def test_generate_adopt_workflows_plan_approve_and_apply_the_saved_plan():
    model = analyze(_tree(), repo="example-org/infra", branch="main", mode="adopt", state=STATE)
    files = generate(model)
    plan = files[".github/workflows/fleetmarshal-plan.yml"]
    apply = files[".github/workflows/fleetmarshal-apply.yml"]
    drift = files[".github/workflows/fleetmarshal-drift.yml"]
    backend = files["fleetmarshal/proposed-backend/cloud/backend.tf"]

    assert "id-token: write" in plan
    assert "role-to-assume: ${{ vars.FLEETMARSHAL_PIPELINE_ROLE_ARN }}" in plan
    assert "pull_request:" in plan
    assert "terraform plan -input=false -lock-timeout=5m -out=tfplan" in plan
    assert "aws s3 cp" in plan
    assert "example-tf-state" in plan
    assert "gh pr comment" in plan
    assert ".github/workflows/terraform.yml (github_actions)" in plan
    assert "Jenkinsfile (jenkins)" in plan

    assert "types: [closed]" in apply
    assert "fleetmarshal-apply" in apply
    assert "terraform apply -input=false -lock-timeout=5m tfplan" in apply
    assert "-auto-approve" not in apply
    assert "github.event.pull_request.head.sha" in apply

    assert "detailed-exitcode" in drift
    assert "-lock=false" in drift
    assert "terraform apply" not in drift
    assert "tofu apply" not in drift
    assert "terragrunt apply" not in drift
    assert "cron: '15 4 * * 1'" in drift

    assert 'backend "s3"' in backend
    assert "encrypt        = true" in backend
    assert "does not copy" in backend or "State migration" in backend
    assert ACCOUNT not in plan
    assert ACCOUNT not in apply
    assert ACCOUNT not in backend
    assert SECRET not in json.dumps(files)
    assert "needs: [plan_infra_network]" in plan

    title, body = proposal_text(model, sorted(files))
    assert "adopt" in title
    assert "deletes them" in body.lower()
    assert "fleetmarshal-apply" in body


def test_generate_coexist_leaves_apply_off_and_skips_drift_for_cloud_backends():
    model = analyze(_tree(), repo="example-org/infra", branch="main", mode="coexist", state=STATE)
    files = generate(model)
    assert ".github/workflows/fleetmarshal-apply.yml" not in files
    assert ".github/workflows/fleetmarshal-plan.yml" not in files
    assert ".github/workflows/fleetmarshal-drift.yml" not in files
    assert "Coexist" in files["fleetmarshal/README.md"]

    s3_only = {
        "infra/network/backend.tf": _tree()["infra/network/backend.tf"],
        "infra/network/main.tf": _tree()["infra/network/main.tf"],
        ".github/workflows/terraform.yml": _tree()[".github/workflows/terraform.yml"],
    }
    model = analyze(s3_only, repo="example-org/infra", branch="main", mode="coexist", state=STATE)
    files = generate(model)
    assert ".github/workflows/fleetmarshal-drift.yml" in files
    assert "apply" not in files


def test_adopt_refuses_to_generate_without_a_lock_table():
    files = {
        "main.tf": textwrap.dedent('''
            terraform {
              cloud {
                organization = "example-org"
                workspaces { name = "app" }
              }
            }
        ''').lstrip("\n"),
    }
    model = analyze(
        files,
        repo="example-org/infra",
        branch="main",
        mode="adopt",
        state={"bucket": "example-tf-state", "region": "us-east-1"},
    )
    with pytest.raises(PipelineError, match="lock table"):
        generate(model)


def test_selected_root_must_exist_and_opentofu_is_detected():
    files = {
        path: textwrap.dedent(content).lstrip("\n")
        for path, content in {
            "stack/main.tf": '''
                terraform {
                  required_version = ">= 1.5.0"
                  backend "remote" {
                    hostname     = "tfe.example.com"
                    organization = "example-org"
                    workspaces { name = "stack" }
                  }
                }
            ''',
            ".github/workflows/tofu.yml": '''
                name: tofu
                on:
                  workflow_dispatch:
                jobs:
                  plan:
                    steps:
                      - uses: opentofu/setup-opentofu@v1
                      - working-directory: stack
                      - run: tofu plan
            ''',
        }.items()
    }
    model = analyze(
        files,
        repo="example-org/infra",
        branch="main",
        mode="adopt",
        state=STATE,
        selected_roots=["stack"],
    )
    root = model["roots"][0]
    assert root["tool"] == "opentofu"
    assert root["backend"]["type"] == "remote"
    assert root["version"] is None
    assert "manual" in root["triggers"]
    files_out = generate(model)
    assert "opentofu/setup-opentofu" in files_out[".github/workflows/fleetmarshal-plan.yml"]
    with pytest.raises(PipelineError, match="unknown Terraform root"):
        analyze(files, repo="example-org/infra", branch="main", mode="adopt", state=STATE, selected_roots=["missing"])
