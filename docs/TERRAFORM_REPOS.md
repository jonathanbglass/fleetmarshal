# Connect a Terraform or OpenTofu repository

FleetMarshal can read a GitHub repository that already holds your Terraform or OpenTofu code, describe the CI that runs it, and open a pull request with workflows FleetMarshal understands.

The pull request is the review. FleetMarshal commits only on a `fleetmarshal/*` branch. It does not push to the default branch, and it does not delete or disable Jenkins, GitHub Actions, Atlantis, Terraform Cloud, or any other CI that is already in the repository.

GitHub is the only host that can be connected in this version. Files for GitLab CI, Bitbucket Pipelines, Azure Pipelines, Jenkins, Atlantis, Spacelift, env0, and Scalr are detected when they are in the connected GitHub repository. FleetMarshal does not run those systems.

## Connect

An admin calls `POST /terraform-repos` or uses **Terraform** in the app.

| Field | Required | Meaning |
| --- | --- | --- |
| `repo` | yes | `owner/name` |
| `branch` | no | Branch to read. Default `main`. |
| `mode` | yes | `coexist` or `adopt` |
| `roots` | no | Directory paths to keep. Omit this to use every discovered root. |
| `stateBucket` | for adopt, when a root is not already on S3 | S3 bucket in your account. FleetMarshal does not create it. |
| `stateRegion` | with the bucket | Region of that bucket, such as `us-east-1`. |
| `lockTable` | for adopt | DynamoDB lock table in your account. |
| `installationId` | no | GitHub App installation id. Digits only. |
| `files` | no | Path-to-text snapshot. Used by tests and by offline runs that cannot call GitHub. |
| `tfcToken` | no | One-time Terraform Cloud or Terraform Enterprise token. It is not stored. |

The same routes exist for list, get, update, delete, rediscover, and propose:

- `GET /terraform-repos`
- `GET /terraform-repos/{id}`
- `PUT /terraform-repos/{id}`
- `DELETE /terraform-repos/{id}`
- `POST /terraform-repos/{id}/discover`
- `POST /terraform-repos/{id}/propose`

`propose` accepts `dryRun: true` and then returns the file list and contents without opening a pull request. Without `dryRun`, it opens the pull request.

Viewers can list and read. Admins connect, discover, propose, and disconnect. Disconnect deletes the FleetMarshal record only.

## Credentials

Reads and pull requests use a GitHub App installation token when `installationId` is set and `GITHUB_APP_ID` plus SSM `GITHUB_APP_PRIVATE_KEY_SSM_KEY` (default `/fleetmarshal/github-app-private-key`) are configured. Otherwise FleetMarshal uses the platform token in SSM `/fleetmarshal/github-pat`, the same parameter as the policies repository.

Install the GitHub App on the repositories you want FleetMarshal to read. A fine-grained token needs contents and pull requests on those repositories. The App private key is not created by OpenTofu. Create the SecureString yourself before you set `github_app_id`.

## What detection reads

The scan looks for Terraform roots (a directory with `.tf` files and a backend or `cloud` block), Terragrunt modules, and these CI files:

- `.github/workflows`
- `Jenkinsfile`
- `.gitlab-ci.yml`
- `bitbucket-pipelines.yml`
- `azure-pipelines.yml`
- `atlantis.yaml`
- Spacelift, env0, and Scalr config
- `terragrunt.hcl`
- `cloud` blocks, `backend "remote"`, and `tfe` provider resources

The result is one model, `fleetmarshal.pipeline/v1`, stored on the connection and written to `fleetmarshal/pipeline.json` in the pull request. It records roots, the tool (Terraform, OpenTofu, or Terragrunt), version pins, triggers, approval gates, variable and secret **names**, policy checks, and dependencies. Secret values from tfvars, CI files, or the Terraform Cloud API are not kept.

Directories with `.tf` files and no backend are candidates. Pass them in `roots` if you still want them planned.

## Terraform Cloud

When a root uses HCP Terraform or Terraform Enterprise, FleetMarshal fills the model from these sources, in order:

1. The Terraform Cloud API, when you pass `tfcToken` for that request. The token is not written to DynamoDB or the pull request.
2. `tfe` provider resources in the repository.
3. Workspace names and tags on `cloud` and `backend "remote"` blocks.
4. Questions in `pipeline.tfc.interview` for what those sources do not say (variable sets, Sentinel, run tasks, agent pools, account, region, version pin).

A proposed S3 backend is added under `fleetmarshal/proposed-backend/` when the root is not already on S3. The workflow copies that file in the runner. Your committed backend stays until you change it. Copying state (`terraform state pull`, then `terraform init -migrate-state`, then an empty plan, while the old workspace still exists) is documented in the pull request and is not run from FleetMarshal. That cutover is left to you.

## Modes

**Coexist.** Existing CI keeps planning and applying. The pull request adds `fleetmarshal/pipeline.json`, a README, and a read-only drift workflow when every selected root already uses an S3 backend. Drift runs `plan -detailed-exitcode` and does not apply. Roots that still use Terraform Cloud do not get a drift workflow, because that plan would need the old backend's credentials.

**Adopt.** The pull request adds three GitHub Actions workflows next to the CI you already have:

- Plan on pull request, comment the plan, and save the plan object in your state bucket at `fleetmarshal-plans/<root>/<pull-request-head-sha>.tfplan`.
- Apply when that pull request is merged, has the label `fleetmarshal-apply`, and a reviewer approves the GitHub environment `fleetmarshal-apply`. Apply downloads that plan object and runs `terraform apply tfplan`. It does not create a new plan. If the object is missing, apply fails.
- A weekly drift plan that does not apply. If the detected CI has a single cron, that cron is used.

Create the `fleetmarshal-apply` environment and add required reviewers before you use the label. Do not add the label on the proposal pull request until an S3 plan is empty. During that period both pipelines can plan. Compare them, then turn the old CI off yourself.

Workflows assume `vars.FLEETMARSHAL_PIPELINE_ROLE_ARN` with GitHub OIDC. They do not contain an account id or a long-lived key. Set `TERRAFORM_VERSION`, `OPENTOFU_VERSION`, or `TERRAGRUNT_VERSION` when a root has no exact pin.

## State

Reused S3 backends keep the bucket, key, and region already in the root. Other backends get a proposed key `fleetmarshal/<root>/terraform.tfstate` in the bucket you named, with `encrypt = true`. The lock table is the one you named, or the `dynamodb_table` already on a reused backend.

FleetMarshal does not create the bucket or the table, and it does not scope the pipeline role to one state prefix. Plan and apply share the role you put in the repository variable. Least-privilege state access is still yours to add. Treat state as secret. Do not commit `*.tfstate`.

## Not in this version

- Running plan or apply inside FleetMarshal. The generated workflows run in your GitHub repository.
- GitLab or Bitbucket as the connected host.
- A diff between the old CI plan and the FleetMarshal plan.
- Translating Sentinel to OPA or conftest. The policy set is named in the model and left for you.
- Loading secret values from SSM or Secrets Manager. The workflows name the variables and tell you to export `TF_VAR_<name>`.
- Module registry credentials, per-root OIDC roles, and a state-migration script.
- Disabling the previous CI. That stays a manual step after the plans match.
