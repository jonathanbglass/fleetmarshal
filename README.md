# FleetMarshal

FleetMarshal helps a team run security and account governance across more than one AWS Organization. You connect each organization's management account with a cross-account IAM role. FleetMarshal scans the accounts, shows a compliance score, and can remediate settings. Remediation is either a Lambda job in this repository or a GitHub Actions Terraform pipeline in a separate policies repository.

The hosted instance that used to run this code has been shut down. This repository is the application you deploy yourself.

## Quickstart

About 30 minutes once the AWS account exists and the CLI is logged in. Creating the account and turning on root MFA happen before that, in the AWS console. This repository cannot do either one.

### Manual steps this repo cannot do

- **Account signup.** Create the AWS account in the AWS console.
- **Root MFA.** Turn on multi-factor authentication for the root user, then use an IAM admin user or role for the CLI. Do not bootstrap with the root user.
- **Name-server delegation.** Leave DNS off for the first deploy (`dns` in `fleetmarshal.yaml` stays empty). When you later set `dns.domain_name`, the registrar must use the `route53_name_servers` output. OpenTofu cannot change the registrar.
- **SES production access.** Leave `ses.enabled` false until you want mail to addresses you have not verified. Request production access in the SES console for the deploy region. OpenTofu cannot submit that request. Until it is approved, SES delivers only to verified identities.

You need the AWS CLI v2, the GitHub CLI (`gh`), Git, and Python 3.11 or newer on the machine that runs bootstrap. Node and OpenTofu run in GitHub Actions, so the laptop does not need them for this path.

### 1. Create your repository from the template

On GitHub, open this repository and choose **Use this template**, then **Create a new repository**. The owner of this repository turns that button on in the repository settings. These docs do not change that setting or the repository's visibility.

If the button is not shown yet, clone the repository instead. On the new repository, enable GitHub Actions if GitHub asks you to.

### 2. Bootstrap the account

Check out your repository. `aws` should be a principal that can create CloudFormation, IAM, S3, and KMS in the account that will run FleetMarshal. `gh auth login` should be the owner of the new repository.

```bash
bash scripts/bootstrap.sh --yes
```

That creates the state bucket, the S3 lock file lifecycle, the workflow log KMS key, the GitHub OIDC deploy role, and the deploy policy. It sets four Actions variables: `AWS_DEPLOY_ROLE_ARN`, `TF_STATE_BUCKET`, `TF_STATE_KMS_KEY_ARN`, and `WORKFLOW_LOG_KMS_KEY_ARN`. Region, billing, DNS, SES, WAF, the landing zone, and log archiving come from [`fleetmarshal.yaml`](fleetmarshal.yaml). Leave those features off for this first run. Log archiving stays off until you turn it on after this bootstrap. `--dry-run` prints the plan and does not write. Bootstrap does not create the log bucket, and it does not fail when that bucket is missing.

`bash scripts/preflight.sh` checks credentials, the region, `fleetmarshal.yaml`, the state bucket, the callback parameter, DNS, SES, and the tool versions. Each failure says what to change. A missing Route 53 zone is a warning when `dns.domain_name` is set and `dns.zone_id` is empty, because apply creates that zone. Preflight fails when `dns.zone_id` is set and that zone does not exist. With `ses.enabled` true, an identity that is not created or not verified yet, and an account still in the SES sandbox, are warnings so the first apply can create the identity. Preflight still fails when the SES domain is missing or SES cannot be queried. Warnings do not stop apply. The deploy workflows run the same check before apply.

### 3. Let GitHub Actions deploy

Commit and push to `main`, or run **Deploy Backend** and then **Deploy Frontend** from the Actions tab (`workflow_dispatch`). A push to `main` applies. The frontend workflow builds the site, uploads it, and invalidates CloudFront. You do not run `tofu apply` yourself.

The site hostname is the CloudFront domain printed by the frontend workflow. A custom hostname stays empty until you fill `dns` in `fleetmarshal.yaml` and delegate the name servers.

### 4. Sign in and connect an account

Open the site and create the first user. On Connections, deploy `FleetMarshalRole` from `infrastructure/fleetmarshal-mgmt-role.yaml`. Set `FleetMarshalAccountId` to the account that runs FleetMarshal and `ExternalId` to the value on the form. The role trust policy requires that external ID.

In an organization, also deploy `infrastructure/fleetmarshal-member-role.yaml` as a StackSet so member accounts get `FleetMarshal-SecurityRemediation`. An account that is not in an organization can still connect. FleetMarshal records it as `standalone-<account id>` and scans that one account.

Run a scan from the connection.

After the site is up, `bash scripts/smoke.sh` checks that the site loads, the API answers, Cognito sign-in works, and a scan starts for a connected test account. Put the password in `SMOKE_PASSWORD`. Also set `SMOKE_APP_URL`, `SMOKE_API_URL`, `SMOKE_USERNAME`, `SMOKE_CLIENT_ID`, `SMOKE_USER_POOL_ID`, and `SMOKE_CONNECTION_ID`. Sign-in uses `USER_SRP_AUTH`, the same SRP flow the production app client allows (`ALLOW_USER_SRP_AUTH` and `ALLOW_REFRESH_TOKEN_AUTH`, no client secret). The smoke user needs a permanent password and no MFA. On a push to `main`, and when you run the frontend workflow by hand (`workflow_dispatch`), the smoke test runs only when the repository variable `SMOKE_APP_URL` is set. It is skipped when that variable is unset. `SMOKE_PASSWORD` is a repository secret, not a variable.

Local development, variable tables, and the policies repository are below. They are not required for this deploy.

## What you can do

- Connect an AWS Organization with an IAM role and an external ID.
- Scan accounts for a catalog of security settings (IAM, storage, logging, monitoring, network, and organization policies). The catalog lives in `backend/common/policy_automation.py`.
- Preview impact, snapshot the previous state, remediate, and revert.
- Invite teammates and assign Admin, Viewer, or ReadOnly roles. Sign-in is Amazon Cognito (email and password, plus optional Google and SAML).
- Turn selected settings into Terraform and commit them to a policies repository. GitHub Actions in that repository plans on pull requests, applies on merge to the default branch, and runs a weekly drift check.
- Move member accounts from one organization into another with the in-app Migrate flow or the `tools/orgadopt` CLI. That flow can also generate Terraform `import` blocks for existing organizational units.
- Install a copy into an AWS account you own. The bootstrap template, repository handoff, and disconnect report are in [installer/README.md](installer/README.md). That copy sets billing off. A new organization connection is read-only until you opt into writes.

## Architecture

```
Browser
  |
  +-- React SPA (Vite) on S3 + CloudFront, or the Vite dev server
  |
  +-- API Gateway
        |
        +-- Python 3.11 Lambda functions (OpenTofu)
              |
              +-- DynamoDB (connections, scans, tenants, users, jobs, snapshots)
              |
              +-- STS AssumeRole into each customer's management account
                    |
                    +-- FleetMarshalRole, then member-account roles
              |
              +-- optional: GitHub API commit to the policies repository
                    |
                    +-- GitHub Actions: terraform plan, apply, weekly drift
                          |
                          +-- S3 remote state + DynamoDB lock table (you create these)
```

Long jobs (remediate, revert, impact, asset reports) return HTTP 202 with a `jobId`. Poll `GET /jobs/{jobId}`. The local API runner (`python3 backend/local_api.py`) runs that work inline.

There are two pipelines, and they do not share credentials:

| Pipeline | Repository | What it deploys |
| --- | --- | --- |
| Platform | this repo, `.github/workflows/deploy-backend.yml` and `deploy-frontend.yml` | The FleetMarshal API and SPA |
| Customer policies | `POLICIES_REPO` (default name `your-org/fleetmarshal-policies`) | Security controls in customer organizations |

The policies repository is required only for the GitOps path (`POST /policy/apply` and drift callbacks). Scanning and Lambda remediation work without it. If you publish this project, review that second repository on its own before you make it public. It is not part of this checkout.

## Using FleetMarshal for your own Terraform pipeline

You can use the policies workflow as a starting point for a private replacement for Terraform Cloud / HCP Terraform. What works today:

- One Terraform root per AWS organization, under `organizations/{orgId}/` in the policies repository.
- Remote state is declared as an S3 backend. `backend/policy_generator.py` writes `backend.tf` with a key of `orgs/{orgId}/terraform.tfstate`, `encrypt = true`, and a DynamoDB lock table name. The bucket and table are not created by this repository.
- GitHub Actions in the policies repository assume one OIDC role (`PIPELINE_ROLE_ARN`), run `terraform plan` on pull requests that touch `organizations/**`, comment the plan on the pull request, and run `terraform apply -auto-approve` when that change reaches the default branch.
- A weekly workflow runs `terraform plan -detailed-exitcode` and posts drift back to `POST /policy/callback`.
- `infrastructure/oidc/` is a Terraform module for the GitHub OIDC provider and the pipeline role. Its trust is the whole policies repository, on any ref.
- Org adoption can generate Terraform for existing organizational units, including `import` blocks, and optionally commit those files. It does not import account-level resources, and it does not run `terraform import`.

You can also connect a GitHub repository that already holds your own Terraform or OpenTofu code. FleetMarshal reads that repository, detects the CI that runs it, and opens a pull request with workflows it understands. The pull request is the review. FleetMarshal does not push to the default branch and does not delete or disable the CI that is already there. See [docs/TERRAFORM_REPOS.md](docs/TERRAFORM_REPOS.md).

What is not built yet: per-account state, customer-managed KMS keys, a created lock table or S3 lockfile, versioning and restore, access logs, least-privilege state policies, actually copying state off Terraform Cloud, running plan and apply inside FleetMarshal rather than in the generated GitHub Actions workflows, OPA translations of Sentinel, and alerts that do not depend on this API.

## Prerequisites

| Tool | Version used by this repo |
| --- | --- |
| Node.js | 24 (`.nvmrc` and CI). The frontend also runs on Node 22.12 or newer. |
| Python | 3.11, matching the Lambda runtime. Tests also pass on 3.12. |
| OpenTofu | 1.13 (`infra/.opentofu-version`). The policies workflows still install Terraform 1.7. |
| AWS CLI | v2, with credentials that can deploy CloudFormation, Lambda, DynamoDB, Cognito, IAM, and SES. |
| Terraform | 1.7, which is what the policies workflows install. The OIDC module allows 1.5 or newer. Generated organization stacks require 1.7 or newer and the AWS provider 5.54 or newer. |
| Git | For the policies repository, if you use the GitOps path. |

You also need:

- An AWS account for the FleetMarshal platform (the account that runs Lambda).
- One or more AWS Organizations. The management account of each organization gets `FleetMarshalRole`.
- SES in the deploy region if you send mail. `enable_ses_domain` verifies the domain from OpenTofu. Request production access in the SES console afterward. Until that request is approved, SES delivers only to verified identities.
- OpenTofu 1.13. There is no Serverless Framework account and no `SERVERLESS_ACCESS_KEY`.
- Optional: a Stripe account, a Google OAuth client, and a GitHub fine-grained token that can commit to the policies repository.

## Configuration

Self-host defaults live in [`fleetmarshal.yaml`](fleetmarshal.yaml): billing off, one region (`us-east-1`), and DNS, SES, WAF, the landing zone, and workflow log archiving off. The deploy workflows load that file. A non-empty GitHub Actions variable overrides the matching setting. Set `BILLING_ENABLED=true` or `ENABLE_GOOGLE_IDP=true` on the repository when this copy should keep those features on. The landing-zone toggle does not apply `infrastructure/landing-zone`; that module stays a separate run.

`logs.archive_enabled` is false so the first apply does not try to create the log bucket before bootstrap has added the deploy role permissions. After `bash scripts/bootstrap.sh --yes`, set `logs.archive_enabled` to true (or set the repository variable `LOG_ARCHIVE_ENABLED` to `true`) and apply. OpenTofu then creates `fleetmarshal-workflow-logs-<account id>`, encrypted with the bootstrap key `alias/fleetmarshal-workflow-logs`, versioned, private, and TLS-only. Current objects move to Glacier after `logs.transition_days` (90) and expire after `logs.expiry_days` (365). `logs.object_lock` stays false. Turning it on keeps objects for `logs.object_lock_days` under governance retention, and that bucket setting cannot be turned off later. `bash scripts/preflight.sh` warns, and does not fail, when archiving is on and the bucket is not there yet. The archive job does the same. Leave `logs.archive_enabled` true after the bucket exists. Turning it off drops the bucket from the OpenTofu configuration. A bucket that already holds objects is not deleted, and that apply fails until you turn archiving back on.

Bootstrap still has to set `AWS_DEPLOY_ROLE_ARN`, `TF_STATE_BUCKET`, `TF_STATE_KMS_KEY_ARN`, and `WORKFLOW_LOG_KMS_KEY_ARN`. Those are account-specific and are not in the file.

Set these before you deploy. Placeholders below are not real accounts.

### Frontend (`frontend/.env`, git-ignored)

| Variable | Purpose |
| --- | --- |
| `VITE_API_URL` | API base URL. Local default in code is `http://localhost:3000`. |
| `VITE_USER_POOL_ID` | Cognito user pool id, OpenTofu output `user_pool_id`. |
| `VITE_USER_POOL_CLIENT_ID` | Cognito app client id, output `user_pool_client_id`. |
| `VITE_COGNITO_DOMAIN` | Host only, no scheme. Output `cognito_domain`. |
| `VITE_FLEETMARSHAL_ACCOUNT_ID` | 12-digit account where FleetMarshal runs. Used in the trust policy and CloudFormation quick-create link. Default `000000000000`. |
| `VITE_MGMT_ROLE_TEMPLATE_URL` | HTTPS URL of `fleetmarshal-mgmt-role.yaml` after you publish `frontend/public/cf/`. Default `https://example.com/cf/fleetmarshal-mgmt-role.yaml`. |

### Backend deploy environment

| Variable | Purpose |
| --- | --- |
| `SENDER_EMAIL` | From address for SES (`sender_email`). Empty omits the variable. With `enable_ses_domain`, use an address at that domain. The functions pass it as the SES `Source`. |
| `SES_FROM_EMAIL` | From address for Cognito (`ses_from_email`). Empty uses Cognito's built-in sender. With `enable_ses_domain`, Cognito's `source_arn` is the domain identity (`identity/example.com`), and this address is the From header. Without that flag, `source_arn` stays `identity/<this address>`. |
| `APP_URL` | Public site URL used in email links. Default `http://localhost:5173`. |
| `COGNITO_CALLBACK_URLS` | JSON array of OAuth callbacks. Default is `http://localhost:5173/` only. |
| `COGNITO_LOGOUT_URLS` | JSON array of OAuth logout URLs. Same default. |
| `PLATFORM_ADMIN_EMAILS` | Comma-separated emails allowed to call platform admin APIs. Empty means nobody. |
| `DEMO_ADMIN_EMAILS` | Comma-separated emails allowed to set `isDemo` on a connection. Empty means nobody. The frontend build reads the same list as `VITE_DEMO_ADMIN_EMAILS`. |
| `ADMIN_NOTIFICATION_EMAIL` | Inbox for new-signup mail. Empty skips the mail. |
| `STRIPE_PRICE_ID` | Stripe Price id used when billing is enabled. Empty omits it. |
| `CLOUDAUDITOR_ACCOUNT_ID` | Account that hosts optional CloudAuditor Lambdas. Empty omits the variable. Invoke ARNs go in `EXTRA_LAMBDA_INVOKE_ARNS` (a JSON array). |
| `MGMT_ROLE_TEMPLATE_URL` | Set by OpenTofu to the SPA bucket object `cf/fleetmarshal-mgmt-role.yaml`. |
| `POLICIES_REPO` | `owner/name` of the policies repository. Default `your-org/fleetmarshal-policies`. |
| `POLICIES_BRANCH` | Branch to commit. Default `main`. |
| `FLEETMARSHAL_SECURITY_CONTACT_EMAIL` | Required only to remediate the SECURITY alternate contact. Scan works without it. |
| `CLOUDFRONT_DISTRIBUTION_ID` | Used by `infrastructure/deploy_edge_functions.py` and `scripts/update_cloudfront_spa.py`. |

Stripe keys, the Google OAuth client, and the policy callback token are not in the repository. Create these SSM parameters in the deploy region before `tofu apply`:

- `/fleetmarshal/stripe-secret-key` (SecureString)
- `/fleetmarshal/stripe-publishable-key` (SecureString)
- `/fleetmarshal/stripe-webhook-secret` (SecureString)
- `/fleetmarshal/google-client-id`
- `/fleetmarshal/google-client-secret` (SecureString)
- `/fleetmarshal/policy-callback-token` (SecureString)
- `/fleetmarshal/github-pat` (SecureString), only if you use the GitOps path or you connect a Terraform repository with that token instead of a GitHub App
- `/fleetmarshal/github-app-private-key` (SecureString), only if you set `github_app_id` and connect customer repositories through a GitHub App. The parameter is not created by OpenTofu.

### GitHub Actions (OIDC)

`.github/workflows/deploy-backend.yml` and `.github/workflows/deploy-frontend.yml` assume an IAM role with `aws-actions/configure-aws-credentials` (`role-to-assume`) and run OpenTofu. Each job sets `permissions: id-token: write`, `contents: read`, and `actions: write`. Pull requests plan. A push to `main` applies. The frontend workflow reads OpenTofu outputs, then syncs the SPA and invalidates CloudFront. When `logs.archive_enabled` is true, `.github/workflows/archive-workflow-logs.yml` runs after either deploy workflow completes, including a failed run, and uploads that run's logs. An in-job step cannot download the finished log of the job it is still in, so the follow-up workflow is what captures failures.

A new clone has no Actions variables and no secrets. Both deploy workflows then print that `AWS_DEPLOY_ROLE_ARN` or `TF_STATE_BUCKET` is unset, skip every AWS and OpenTofu step, and the job succeeds. They do not deploy. Set those two variables only after the deploy role and the state bucket exist. `ci.yml` runs tests and `tofu validate` and does not need AWS. `.github/workflows/installer-disconnect.yml` is `workflow_dispatch` only. If you run it while `AWS_DEPLOY_ROLE_ARN` is unset, it stops before calling AWS.

`infrastructure/oidc/` can create the account's GitHub OIDC provider and a separate pipeline role for the policies repository. An account allows one provider for `https://token.actions.githubusercontent.com`. Set `create_oidc_provider = false` when the account bootstrap stack, or anything else, already created that provider. The module then reads the existing provider. Point `AWS_DEPLOY_ROLE_ARN` at a platform deploy role for this repository. The pipeline role trusts the policies repository on any ref and can assume customer roles. It is the wrong role for these workflows.

The frontend workflow passes `VITE_FLEETMARSHAL_ACCOUNT_ID` and `VITE_MGMT_ROLE_TEMPLATE_URL` into the production build. Set the GitHub variables to override them. When they are unset, the account id comes from the deploy role and the template URL comes from the `frontend_url` output, `APP_URL`, or the CloudFront hostname, plus `/cf/fleetmarshal-mgmt-role.yaml`.

#### Repository variables

| Variable | Required | Purpose |
| --- | --- | --- |
| `AWS_DEPLOY_ROLE_ARN` | For any AWS step | Role ARN the workflows assume. When it is unset, both workflows skip the credential and deploy steps. The job succeeds. A push and a manual `workflow_dispatch` both skip. |
| `TF_STATE_BUCKET` | For any OpenTofu step | S3 bucket from `infra/bootstrap`. When it is unset, the workflows skip the same way. |
| `TF_STATE_KEY` | No | State object key. Default `fleetmarshal/terraform.tfstate`. |
| `AWS_REGION` | No | Region for credentials, the backend, and SSM. Default `us-east-1`. |
| `DOMAIN_NAME` | No | Hosted zone to create, such as `example.com`. Empty skips zone creation. |
| `ROUTE53_ZONE_ID` | No | Existing public hosted zone. Empty with `DOMAIN_NAME` creates a zone. Both empty leaves DNS outside OpenTofu. |
| `FRONTEND_HOSTNAME` | No | SPA name, such as `app.example.com`. Issues the us-east-1 certificate and points the name at CloudFront. |
| `API_HOSTNAME` | No | API name, such as `api.example.com`. Edge custom domain on the existing API. Empty keeps the execute-api URL. |
| `ENABLE_SES_DOMAIN` | No | `true` verifies an SES domain and writes the DNS records. Default `false`. |
| `SES_DOMAIN` | No | Domain identity, such as `example.com`. Empty uses the hosted zone name. |
| `ENABLE_SES_MAIL_FROM` | No | `false` skips the MAIL FROM records. Default is on when the domain is enabled. |
| `SES_MAIL_FROM_DOMAIN` | No | MAIL FROM hostname. Empty uses `mail.<ses domain>`. |
| `SES_WAIT_FOR_VERIFICATION` | No | `true` makes apply wait until SES verifies the domain. Use only when the zone is already delegated. |
| `ENABLE_WAF` | No | `true` attaches the CloudFront web ACL and the regional API web ACL. Default `false`. |
| `WAF_RATE_LIMIT` | No | Requests from one IP in five minutes. Default `2000`. |
| `LOG_ARCHIVE_ENABLED` | No | `true` archives deploy, plan, preflight, and smoke logs. Default `false` from `fleetmarshal.yaml`. A non-empty value overrides the file. |
| `LOG_ARCHIVE_BUCKET` | No | Log bucket name. Empty uses `fleetmarshal-workflow-logs-<account id>`. A custom name must start with `fleetmarshal-workflow-logs-`. |
| `LOG_ARCHIVE_TRANSITION_DAYS` | No | Days before objects move to Glacier. Default `90`. |
| `LOG_ARCHIVE_EXPIRY_DAYS` | No | Days before objects expire. Default `365`. Must be greater than the transition. |
| `LOG_ARCHIVE_OBJECT_LOCK` | No | `true` enables governance Object Lock. Default `false`. |
| `LOG_ARCHIVE_OBJECT_LOCK_DAYS` | No | Governance retention when object lock is on. Default `365`. |
| `WORKFLOW_LOG_KMS_KEY_ARN` | For archive uploads | Log key from bootstrap. Empty uses `alias/fleetmarshal-workflow-logs`. |

Delete `SERVERLESS_ACCESS_KEY` if it is still a repository secret. OpenTofu does not read it.

After the OIDC role is in use, delete the repository secrets `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_BACKEND_ACCESS_KEY_ID`, and `AWS_BACKEND_SECRET_ACCESS_KEY`.

The policies repository (not this one) expects `PIPELINE_ROLE_ARN`, `FLEETMARSHAL_API_URL`, and `CALLBACK_TOKEN`.

#### OIDC identity provider

In the platform account, open IAM and add an OpenID Connect provider when the account does not already have one:

- Provider URL: `https://token.actions.githubusercontent.com`
- Audience: `sts.amazonaws.com`

The console can fetch the thumbprint. `infrastructure/oidc/main.tf` records GitHub's thumbprint `6938fd4d98bab03faadb97b34396831e3780aea1` for the same provider.

#### Deploy role trust policy

Allow `sts:AssumeRoleWithWebIdentity` only for this repository's `main` branch. Replace `<owner>`, `<repo>`, and `000000000000`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "Federated": "arn:aws:iam::000000000000:oidc-provider/token.actions.githubusercontent.com"
      },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": {
          "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
          "token.actions.githubusercontent.com:sub": "repo:<owner>/<repo>:ref:refs/heads/main"
        }
      }
    }
  ]
}
```

Start a manual run from `main`. The OIDC subject for `workflow_dispatch` is the branch you select, and this trust allows only `refs/heads/main`.

Once `AWS_DEPLOY_ROLE_ARN` and `TF_STATE_BUCKET` are set, a push still skips when the SSM parameters in `infra/scripts/check_ssm_prereqs.sh` are missing. A manual run fails that check so a configured deploy does not skip a missing prerequisite.

#### Permissions the deploy role needs

OpenTofu calls AWS with this role. The example is [`docs/github-oidc-deploy-role-policy.json`](docs/github-oidc-deploy-role-policy.json). Replace `YOUR_TF_STATE_BUCKET` before you attach it. The name prefix is `fleetmarshal-`.

The example covers what `infra/` and the two workflows do:

- S3 state: list, get, put, and delete on `YOUR_TF_STATE_BUCKET` (the state object and the `.tflock` file). No delete-bucket.
- Workflow log bucket `fleetmarshal-workflow-logs-*`: create and configure the bucket. Object access on that bucket is `s3:PutObject` only. `s3:ListBucket` is included because S3 authorizes `HeadBucket` (the check OpenTofu uses to see the bucket) as that action. `s3:GetObject` and `s3:DeleteObject` are not granted, and the bucket policy denies them to `fleetmarshal-github-deploy`. `kms:Encrypt` and `kms:GenerateDataKey` are allowed on `alias/fleetmarshal-workflow-logs` when the call comes from S3. `kms:Decrypt` is not. `kms:DescribeKey` is allowed on that alias so OpenTofu can read the key id.
- SPA bucket `fleetmarshal-frontend-*`: create the bucket, encryption, versioning, policy, and object sync.
- Lambda functions named `fleetmarshal-*`: code, configuration, resource policies, and tags.
- The Lambda execution role `fleetmarshal-*-lambdaRole` and its inline policy, and `iam:PassRole` to `lambda.amazonaws.com` only.
- API Gateway REST APIs, and `iam:CreateServiceLinkedRole` for `ops.apigateway.amazonaws.com` the first time the account uses API Gateway.
- DynamoDB tables named `fleetmarshal-*`, including TTL.
- Cognito user pool, domain, app client, and Google identity provider. `cognito-idp:CreateUserPool` is on `*` because the pool id does not exist yet. Later calls are limited to `userpool/*`.
- EventBridge rules named `fleetmarshal-*` for the scheduled functions.
- CloudWatch Logs groups `/aws/lambda/fleetmarshal-*`, including retention put and delete. Retention is 30 days. `logs:DescribeLogGroups` is on `*` because that read API requires it.
- CloudWatch alarms named `fleetmarshal-*` for `scanWorker`, `remediateWorker`, and `billingWebhook`.
- `ssm:GetParameter` and `ssm:GetParameters` on `/fleetmarshal/*`.
- `kms:Decrypt` only when called via `ssm.*.amazonaws.com`, for SecureString parameters.
- CloudFront distribution and origin access control changes, plus `cloudfront:CreateInvalidation`. Distribution APIs that do not accept a distribution ARN are on `*`. Functions named `fleetmarshal-*` are scoped.

The example allows the Route 53 zone and records, ACM certificates (request on `*`, manage on `certificate/*`), the SES domain identity calls (`VerifyDomainIdentity`, DKIM, and MAIL FROM; those APIs are on `*`), WAFv2 web ACLs named `fleetmarshal-*`, and `iam:CreateServiceLinkedRole` for `email.cognito-idp.amazonaws.com` so Cognito can send through SES. It does not create an SNS topic, and it omits `ses:TagResource` because the domain identity resources are not tagged. `infrastructure/gh-actions-fleetmarshal-sns-policy.json` is the policy to add if you later attach an alarm topic. Log retention and the three alarms are already in the OpenTofu policy.

When `enable_ses_domain` is false and `ses_from_email` is set, Cognito still uses an identity you verified yourself (`identity/<address>`). When the flag is true, Cognito uses the domain identity this stack creates. See [infra/README.md](infra/README.md) for the variables and the two steps that stay manual: registrar name-server delegation, and SES production access in the console.

The functions then run as the Lambda execution role this deploy creates. That role is what calls STS `AssumeRole` into customer accounts.

The SPA CloudFront function in `infra/cloudfront/` fills the API origin from the API Gateway id at apply time. `infrastructure/cloudfront-functions/security-headers.js` is only for a distribution you still manage outside OpenTofu.

`docs/github-oidc-deploy-role-policy.json` uses `YOUR_TF_STATE_BUCKET` and name prefixes, not an account id. The older examples under `infrastructure/gh-actions-fleetmarshal-*.json` still use account `000000000000`. Replace that if you attach those files.

`FleetMarshalAccountId` on `infrastructure/fleetmarshal-mgmt-role.yaml` and `frontend/public/cf/fleetmarshal-mgmt-role.yaml` defaults to `000000000000`. Pass your platform account id when you deploy the stack.

## First-time setup

### 1. Install dependencies

```bash
cd backend
npm ci
python3 -m pip install -r requirements.txt
```

Optional virtualenv: `python3 -m venv venv`, then activate it and install the same requirements file. On Debian or Ubuntu the venv module needs the `python3-venv` package.

```bash
cd frontend
npm ci
```

Optional pre-commit hooks. These run gitleaks, ruff, bandit, and actionlint before each commit:

```bash
python3 -m pip install pre-commit
pre-commit install
```

GitHub Actions runs those checks, plus Trivy, pip-audit, and zizmor, on pull requests and on pushes to `main` (`.github/workflows/security.yml`).

### 2. Run the API and the UI locally

`python3 local_api.py` serves the API on port 3000 and sets `IS_OFFLINE`. Some handlers then read JSON files in `backend/` instead of DynamoDB. Handlers without that branch still call AWS, so those routes need real credentials or they fail.

```bash
cd backend
python3 local_api.py
```

In another shell:

```bash
cd frontend
cat > .env <<'EOF'
VITE_API_URL=http://localhost:3000
VITE_USER_POOL_ID=
VITE_USER_POOL_CLIENT_ID=
VITE_COGNITO_DOMAIN=
VITE_FLEETMARSHAL_ACCOUNT_ID=000000000000
VITE_MGMT_ROLE_TEMPLATE_URL=https://example.com/cf/fleetmarshal-mgmt-role.yaml
EOF
npm run dev
```

The UI is at `http://localhost:5173`. Public routes (`/`, `/login`, `/signup`, `/iam-setup`, `/privacy`) render without a user pool. Dashboard, Connections, and the other signed-in pages need a real Cognito pool. There is no mock login.

### 3. Deploy the platform

Use the [Quickstart](#quickstart). GitHub Actions applies OpenTofu and publishes the site. A laptop `tofu apply` is the same stack if you already have the state backend and credentials. Notes for that path are in [infra/README.md](infra/README.md).

The frontend workflow fills `VITE_FLEETMARSHAL_ACCOUNT_ID` and `VITE_MGMT_ROLE_TEMPLATE_URL` and uploads `frontend/public/cf/fleetmarshal-mgmt-role.yaml` with the rest of the site.

Edge functions, only when you change them:

```bash
export CLOUDFRONT_DISTRIBUTION_ID="YOUR_DISTRIBUTION_ID"
python3 infrastructure/deploy_edge_functions.py
```

### 4. Connect an organization

1. Deploy `infrastructure/fleetmarshal-mgmt-role.yaml` (same file as `frontend/public/cf/fleetmarshal-mgmt-role.yaml`) in the organization management account. Set `FleetMarshalAccountId` to the platform account and `ExternalId` to the value FleetMarshal shows on the connection form. Leave `EnableAdoption` false unless this organization will be a Master or Source for account migration.
2. Deploy `infrastructure/fleetmarshal-member-role.yaml` as a service-managed StackSet from that management account so member accounts get `FleetMarshal-SecurityRemediation`. Details are in `docs/IAM_SETUP.md` and `infrastructure/deploy_stackset.md`.
3. In the UI, add a connection with the management role ARN and the external ID, then run a scan.

Discover and findings only need read access on `FleetMarshalRole`. Creating a landing OU or moving accounts needs `EnableAdoption=true` on `FleetMarshal-MgmtRole` in both the Master and Source management accounts.

### 5. Optional: policy GitOps and remote state

1. Create a private Git repository from the policies layout the backend expects: `modules/`, `templates/`, and `organizations/{orgId}/`.
2. Create an S3 bucket and a DynamoDB lock table. `generate_backend_tf` in `backend/policy_generator.py` defaults the bucket name to `fleetmarshal-tf-state`, the table name to `fleetmarshal-tf-locks`, the region to `us-east-1`, and `encrypt = true`. Change those names in code or in the generated `backend.tf` if you use different ones. This repository does not create the bucket, the table, a KMS key, versioning, or access logs.
3. Apply `infrastructure/oidc/` in the platform account. Set `github_repo` to `owner/name` and `state_bucket` to the bucket you created.
4. In the policies repository, set `PIPELINE_ROLE_ARN` to the role output, plus `FLEETMARSHAL_API_URL` and `CALLBACK_TOKEN` (the same value as SSM `/fleetmarshal/policy-callback-token`).
5. Put a GitHub token in SSM `/fleetmarshal/github-pat` and set `POLICIES_REPO`.

Applying a cart in the UI commits `terraform.tfvars` and opens the policies pipeline. Per-account resources that the Terraform modules do not cover still run on the `applyPolicyWorker` Lambda.

## Tests

```bash
cd backend && python3 -m pytest tests/
cd frontend && npm test
cd frontend && npm run build
cd tools/aws-change-tracker && python3 -m pytest tests/
```

Scope pytest to `tests/`. A bare `pytest` from `backend/` can collect files that are not the suite.

## Project layout

```
backend/                 Python Lambdas, local API runner, pytest suite
frontend/                React SPA
infra/                   OpenTofu stack for the API, data, and SPA
installer/               Account bootstrap, repo handoff, and disconnect
infrastructure/          IAM templates, legacy CloudFront files, OIDC Terraform
tools/orgadopt/          CLI for organization-to-organization account moves
tools/aws-change-tracker/ Maintainer-only AWS change digest. Self-hosted deploys leave it unused.
docs/                    IAM, tenancy, adoption, and remediation notes
```

## License

FleetMarshal is licensed under the Apache License, Version 2.0. Copyright 2026 Jonathan Glass. See [LICENSE](LICENSE) for the terms and [NOTICE](NOTICE) for the copyright notice.

## Security

Do not commit `.env` files, Terraform state, `terraform.tfvars` with real values, or AWS account identifiers. `.gitignore` ignores `.env`, `*.tfstate`, and `*.tfvars`. If you find a credential, rotate it. This repository is one cleaned commit and does not include earlier development history. Pull requests and pushes to `main` run `.github/workflows/security.yml`.
