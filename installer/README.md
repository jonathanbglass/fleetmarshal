# Install FleetMarshal into an account you own

The short path is the [README quickstart](../README.md#quickstart): template the repository, run `bash scripts/bootstrap.sh --yes`, and let GitHub Actions deploy. This document is the bootstrap command, the console quick-create link, and disconnect.

This flow builds a copy of FleetMarshal in a dedicated AWS account and leaves you with the repository, the pipeline, and the state. Billing stays off on that copy.

Two layers:

| Path | What it does |
| --- | --- |
| This directory, except `hosted/` | Template, quick-create link, handoff CLI, disconnect CLI, signed report. Safe to publish. |
| `hosted/` | GitHub App token minting and the hosted orchestration. Drop it with `scripts/export_public_tree.sh`. |

Read a customer organization first with a **read-only** connection: launch `FleetMarshal-MgmtRole` with `EnableAdoption` unchecked. New connections default to `accessMode=read-only`, and write APIs refuse that mode. The product does not hold organization write access until you check Enable adoption and set the connection to `manage`.

## 1. Bootstrap the account

From a machine that already has administrator credentials for the account and `gh` authenticated to the repository:

```bash
bash scripts/bootstrap.sh --yes
```

The same command is `make bootstrap BOOTSTRAP_ARGS='--yes'` and `python3 -m installer bootstrap --yes`. It creates or updates CloudFormation stack `FleetMarshal-AccountBootstrap`: the state bucket, the KMS key, the OpenTofu S3 lock lifecycle (`<state key>.tflock`), the GitHub OIDC provider unless one already exists, and role `fleetmarshal-github-deploy` with the deploy policy. It does not create the temporary installer role.

It then sets four Actions variables with `gh variable set`: `AWS_DEPLOY_ROLE_ARN`, `TF_STATE_BUCKET`, `TF_STATE_KMS_KEY_ARN`, and `WORKFLOW_LOG_KMS_KEY_ARN`. Region, billing, Google sign-in, DNS, SES, WAF, the landing-zone toggle, and log archiving come from [`fleetmarshal.yaml`](../fleetmarshal.yaml). A non-empty GitHub variable still overrides the file. Log archiving stays off until `logs.archive_enabled` is true. Bootstrap creates the log KMS key and does not create the log bucket. The deploy workflows read no GitHub Actions secrets, so the command does not set any. It also creates SSM parameter `/fleetmarshal/policy-callback-token` when that parameter is missing, and it does not print the value.

Missing flags are prompted in a terminal. `--dry-run` prints the stack parameters and the `gh` commands without changing AWS or GitHub. Running it again is safe: an unchanged stack is left as-is, and `gh variable set` overwrites the same variables. Pass `--create-oidc false` when the account already has the GitHub OIDC provider and this stack did not create it.

The quick-create link below is the same template for someone who would rather launch it in the console.

The template `bootstrap/fleetmarshal-account-bootstrap.json` (the same file as `frontend/public/cf/fleetmarshal-account-bootstrap.json`) creates:

- A GitHub OIDC provider for `token.actions.githubusercontent.com`, unless you set `CreateOidcProvider=false` because the account already has one
- Role `fleetmarshal-github-deploy`, trusted only for `repo:ORG/REPO:ref:refs/heads/main`. Pull request workflows are not trusted. An existing stack keeps the previous trust until this template is applied again.
- A state bucket with a customer-managed KMS key, versioning, public access block, access logs, and lifecycle rules for old state versions (90 days) and OpenTofu lock objects (`<key>.tflock`, 7 days). Locking is OpenTofu's native S3 lock file (`use_lockfile`), which is what the deploy workflows already use
- Role `FleetMarshalInstaller`, trusted by one role ARN plus an external id. It can read the deploy role, the bucket configuration, and the key. It cannot read state objects. A deny blocks every other action

State, the key, the log bucket, the OIDC provider, and the deploy role are retained if the stack is deleted. The installer role is not.

Regenerate both template copies after a deploy-policy change:

```bash
python3 -m installer render
```

### Quick-create link

Host the template at an https URL CloudFormation can read, then:

```bash
export FLEETMARSHAL_INSTALLER_EXTERNAL_ID="$(openssl rand -hex 24)"
python3 -m installer quick-create \
  --region us-east-1 \
  --template-url https://your-template-host.example/fleetmarshal-account-bootstrap.json \
  --github-org YOUR_GITHUB_ORG \
  --github-repo YOUR_GITHUB_REPO \
  --state-bucket YOUR_STATE_BUCKET \
  --installer-principal-arn arn:aws:iam::YOUR_INSTALLER_ACCOUNT:role/YOUR_INSTALLER_ROLE
```

The external id is in the URL because CloudFormation has to receive it. Prefer the environment variable over `--external-id`. Open the printed URL in the account that will run FleetMarshal, and acknowledge IAM capabilities.

Without a public template URL, upload `bootstrap/fleetmarshal-account-bootstrap.json` in the CloudFormation console in that account. The SPA also serves the file at `/cf/fleetmarshal-account-bootstrap.json`, and `/self-host` builds the same link.

Set `CreateInstallerRole=false` when you are applying the template yourself and do not want a temporary role.

## 2. Hand off the repository

Dependencies: `pip install -r installer/requirements.txt` and `boto3` (already in `backend/requirements.txt`).

Create one SecureString before the first apply. Stripe and Google parameters are not required when the variables below are false.

```bash
aws ssm put-parameter \
  --name /fleetmarshal/policy-callback-token \
  --type SecureString \
  --value "$(openssl rand -hex 32)" \
  --region us-east-1
```

Point a template repository (a GitHub template of this repo) at the new account and dispatch the deploy workflows. Credentials are not arguments.

Use the same GitHub App as Terraform repository connect. Set `GITHUB_APP_ID` and `GITHUB_APP_PRIVATE_KEY` (or leave the key in SSM `/fleetmarshal/github-app-private-key`) and `GITHUB_INSTALLATION_ID`. `python3 -m installer handoff` then calls `backend/github_repo.py` to mint the installation token. That token must be allowed to create the repository, set Actions variables, and dispatch workflows. If no installation id is set, the command uses `FLEETMARSHAL_GITHUB_TOKEN` instead.

```bash
export FLEETMARSHAL_GITHUB_TOKEN=...
python3 -m installer handoff \
  --github-org YOUR_GITHUB_ORG \
  --github-repo YOUR_GITHUB_REPO \
  --deploy-role-arn arn:aws:iam::YOUR_ACCOUNT:role/fleetmarshal-github-deploy \
  --state-bucket YOUR_STATE_BUCKET \
  --region us-east-1 \
  --kms-key-arn arn:aws:kms:us-east-1:YOUR_ACCOUNT:key/YOUR_KEY_ID \
  --template YOUR_TEMPLATE_OWNER/YOUR_TEMPLATE_REPO
```

The command sets these repository variables and nothing else:

| Variable | Value |
| --- | --- |
| `AWS_DEPLOY_ROLE_ARN` | Deploy role from the stack |
| `AWS_REGION` | Stack region |
| `TF_STATE_BUCKET` | State bucket |
| `TF_STATE_KEY` | `fleetmarshal/terraform.tfstate` |
| `TF_STATE_KMS_KEY_ARN` | State key |
| `BILLING_ENABLED` | `false` |
| `ENABLE_GOOGLE_IDP` | `false` |

`deploy-backend.yml` and `deploy-frontend.yml` pass those into OpenTofu. `enable_billing=false` skips the Stripe parameters and sets `BILLING_ENABLED=false` on the functions. The SPA build sets `VITE_BILLING_ENABLED` from the same variable, which hides billing pages. With no template repository the command still creates the repository and the variables, and it does not dispatch until the workflows exist.

DNS, the issued certificate, the SES domain, and the web ACLs stay off after handoff. Set the variables in [infra/README.md](../infra/README.md) when you want a hostname. Two steps stay in the console and at the registrar: delegate `route53_name_servers` if OpenTofu created the zone, and request SES production access. OpenTofu cannot submit that request.

The hosted GitHub App path is `installer/hosted/`. It uses an installation token instead of a personal token, then calls the same handoff plan.

## 3. Disconnect

Disconnect removes the installer role and, on the hosted path, the GitHub App installation. It does not delete the state bucket, the KMS key, the deploy role, or the repository.

From an admin session in the account (or any principal allowed to delete `FleetMarshalInstaller`, including the deploy role), not from the installer role itself:

```bash
export FLEETMARSHAL_HANDOFF_SIGNING_KEY="$(python3 -m installer generate-signing-key)"
python3 -m installer disconnect \
  --region us-east-1 \
  --role-name FleetMarshalInstaller \
  --deploy-role-arn arn:aws:iam::YOUR_ACCOUNT:role/fleetmarshal-github-deploy \
  --state-bucket YOUR_STATE_BUCKET \
  --kms-key-arn arn:aws:kms:us-east-1:YOUR_ACCOUNT:key/YOUR_KEY_ID \
  --github-org YOUR_GITHUB_ORG \
  --github-repo YOUR_GITHUB_REPO
```

That writes `fleetmarshal-disconnect-report.json`. The report lists what was deleted and what was kept. The signature is Ed25519 over the canonical JSON. Keep the private key; the report contains the public key so anyone can verify it:

```python
from installer.disconnect.report import verify_signed_report
import json
print(verify_signed_report(json.load(open("fleetmarshal-disconnect-report.json"))))
```

The deploy role can delete the installer role and no other role. `.github/workflows/installer-disconnect.yml` is `workflow_dispatch` only. The hosted disconnect dispatches that workflow, then deletes the GitHub App installation, and signs the same report. The installer role is not asked to delete itself.

## Try it in a test account

Use an account with no production data. This repository's checks do not apply the template.

1. Create a GitHub repository and mark a copy of this repo as a template, or plan to push the source yourself.
2. Generate an external id and a signing key as above. Store them outside the repo.
3. Launch the bootstrap stack in the test account. Copy `DeployRoleArn`, `StateBucketName`, and `StateKmsKeyArn` from the outputs.
4. Create the policy-callback SSM parameter in that account and region.
5. Run `handoff` with those outputs. The first push or dispatch runs OpenTofu plan/apply only if `AWS_DEPLOY_ROLE_ARN` and `TF_STATE_BUCKET` are set. Billing stays off, so Stripe parameters are not required.
6. Open the app and confirm billing routes are absent and a read-only organization connection cannot remediate.
7. Run `disconnect` with admin credentials in the test account. Confirm the installer role is gone and the report verifies. The state bucket and deploy role remain.

## Public tree

```bash
bash installer/scripts/export_public_tree.sh /tmp/fleetmarshal-installer-public
```

`/tmp/fleetmarshal-installer-public/hosted` does not exist. Billing modules can stay in the application with the flag off. A later public cut can also drop `backend/billing.py`, `backend/billing_webhook.py`, `backend/report_usage.py`, and the billing routes in `infra/catalog.json` if you want them gone from the tree rather than disabled.
