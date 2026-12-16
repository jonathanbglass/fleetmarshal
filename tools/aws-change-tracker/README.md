# AWS change tracker

This directory is maintainer tooling for the public FleetMarshal repository. It watches AWS for changes that could become security checks and files one digest issue per run. Self-hosted deploys leave this directory unused. It is not wired into `infra/`, the installer, bootstrap, or `fleetmarshal.yaml`.

Design notes are in GitHub issue 43.

## What a run does

1. Reads four AWS sources and keeps only what is new since the cursor.
2. Sends a capped batch to Grok, which drops region launches, instance types, pricing, and other noise.
3. Sends what remains to Grok again, along with the check catalog derived from this repo (`backend/data/settings.json`, `CONTROLS` in `backend/common/policy_automation.py`, and the setting ids registered in `backend/common/scanners.py`).
4. Drops any draft whose source URL is missing, was not attached by the collector, or does not resolve on `docs.aws.amazon.com`, `aws.amazon.com`, or `github.com`.
5. Searches open and closed issues, plus the previous digest, and skips fingerprints that already appear.
6. Writes one digest. A live run files a single issue labeled `auto-generated` and `enhancement-candidate`. A dry-run writes the same markdown as a workflow artifact and a job summary.

The fingerprint on each checklist line looks like `fmct:securityhub:S3.1`. Re-running on the same UTC day updates that day's digest.

## Sources and cursor

| Source | What is new |
| --- | --- |
| botocore service models | Security-relevant services, operations, parameters, and deprecations between two release tags |
| Security Hub control reference | Control ids added to or removed from the official reference page |
| Config managed rules | Rule names added to or removed from the official managed-rules page |
| What's New RSS | Items published after the cursor. The first run uses a 14 day lookback |

The cursor is one GitHub issue labeled `aws-change-tracker-state`. A live run updates it after the digest is filed. A dry-run reads it and leaves it in place. The workflow token has `contents: read`, so the cursor is an issue rather than a commit on a branch. An Actions cache can be evicted, which would skip or repeat a window.

The first live run stores the current Security Hub and Config catalogs and does not propose those existing controls. The first botocore diff is the latest tag against the tag before it. Later runs diff the stored tag to the latest tag.

Each run sends at most 25 items to the models (override with `AWS_CHANGE_TRACKER_MAX_ITEMS`). Higher-scored overflow stays in `pending` on the state issue and is drained next run. Overflow with no security keyword is marked seen so a noisy week does not fill the queue.

If a source fails to download, its cursor stays where it was. If a model returns unusable JSON, the run fails and the cursor stays where it was.

## Models, tokens, and cost

Both passes call the xAI OpenAI-compatible API at `https://api.x.ai/v1/chat/completions`. Both default to `grok-4.20-0309-non-reasoning`, the same model id other FleetMarshal generators use. Either pass can be pointed at another Grok model id with a repository variable.

The current xAI model catalog (checked December 2026) lists `grok-4.20-0309-non-reasoning` and newer Grok 4.3 through 4.7 models. Those newer ids are the same price or higher. `grok-4-fast` is not in that catalog, so pass 1 stays on `grok-4.20-0309-non-reasoning` rather than a model id the API may reject. Set `AWS_CHANGE_TRACKER_PASS1_MODEL` if you later have a cheaper Grok id.

| Variable | Default |
| --- | --- |
| `AWS_CHANGE_TRACKER_PASS1_MODEL` | `grok-4.20-0309-non-reasoning` |
| `AWS_CHANGE_TRACKER_PASS2_MODEL` | `grok-4.20-0309-non-reasoning` |
| Secret region | `AWS_CHANGE_TRACKER_REGION`, then `AWS_REGION`, then `us-east-1` |
| `AWS_CHANGE_TRACKER_PASS1_MAX_TOKENS` | `1024` output tokens |
| `AWS_CHANGE_TRACKER_PASS2_MAX_TOKENS` | `2048` output tokens |
| `AWS_CHANGE_TRACKER_LOOKBACK_DAYS` | `14` |
| `AWS_CHANGE_TRACKER_SECRET_ID` | `fleetmarshal/aws-change-tracker-xai` |

The log line starts with `estimated_cost_usd=` and is copied into the digest. The estimate uses the xAI list price for `grok-4.20-0309-non-reasoning` on standard context (under 200K tokens): $1.25 per million input tokens and $2.50 per million output tokens. It does not assume the $0.20 cached-input rate. The aliases `grok-4.20-non-reasoning` and `grok-4.20-non-reasoning-latest` use the same rates. Any other model id logs token counts and `unpriced`.

At the default caps a full weekly run is about $0.08. A month in which every run fills the cap is about $0.35. A quiet month is usually under $0.15.

## Schedule

`.github/workflows/aws-change-tracker.yml` runs Mondays at 13:17 UTC, and on `workflow_dispatch`.

- The scheduled job exits immediately unless the repository variable `AWS_CHANGE_TRACKER_ENABLED` is `true`.
- `workflow_dispatch` input `dry_run` defaults to true.
- A scheduled run also stays in dry-run unless `AWS_CHANGE_TRACKER_DRY_RUN` is exactly `false`.

Dry-run still calls xAI. It writes `aws-change-tracker-out/digest.md`, `cost.txt`, and `state-next.json` as the artifact `aws-change-tracker-digest`, and it does not open or update the digest issue or the cursor.

Workflow permissions are `contents: read`, `issues: write`, `actions: write` (the artifact), and `id-token: write` (GitHub OIDC). The xAI API key is not stored in GitHub. The job assumes a role, reads one Secrets Manager secret, masks the value with `::add-mask::`, and passes it to the process as `XAI_API_KEY`.

## Tools account

`infra/` in this directory is a separate OpenTofu module. Apply it in the production tools account that holds the key. The deploy workflows do not apply it.

The module creates:

- A Secrets Manager secret named `fleetmarshal/aws-change-tracker-xai`. Terraform creates the secret. You set the value after apply. The value is the raw API key, one line, not a JSON object.
- An IAM role that GitHub Actions in this repository can assume from `main` via `.github/workflows/aws-change-tracker.yml`.
- A policy that allows only `secretsmanager:GetSecretValue` on that secret. When `kms_key_arn` is set, the secret uses that customer-managed key and the role also gets `kms:Decrypt` on that key, only when the call comes through Secrets Manager. With the AWS managed key, leave `kms_key_arn` empty. `GetSecretValue` is enough.

`create_oidc_provider` defaults to false. Leave it false when the tools account already has the GitHub OIDC provider.

Example ARNs use `ACCOUNT_ID` as a placeholder for the tools account:

- `arn:aws:iam::ACCOUNT_ID:role/FleetMarshalAwsChangeTracker`
- `arn:aws:secretsmanager:us-east-1:ACCOUNT_ID:secret:fleetmarshal/aws-change-tracker-xai`

```bash
cd tools/aws-change-tracker/infra
tofu init
tofu apply -var 'github_repository=your-org/fleetmarshal' -var 'aws_region=us-east-1'
```

Use this repository's owner and name. Copy `role_arn` into the GitHub variable `AWS_CHANGE_TRACKER_ROLE_ARN`.

Then store the key. Replace the placeholder with the real key in your shell. Do not commit it.

```bash
aws secretsmanager put-secret-value \
  --secret-id fleetmarshal/aws-change-tracker-xai \
  --secret-string 'YOUR_XAI_API_KEY' \
  --region us-east-1
```

State for this module is local. Do not commit `terraform.tfstate`.

## Enable it

1. Apply this module in the tools account with `github_repository` set to this repo (`owner/name`) and `aws_region` set to the secret's region.
2. Put the xAI API key in the secret with `put-secret-value`, as above.
3. If the tools account has no GitHub OIDC provider, apply again with `-var create_oidc_provider=true`.
4. Set Actions variables:
   - `AWS_CHANGE_TRACKER_ROLE_ARN` to the `role_arn` output
   - `AWS_CHANGE_TRACKER_REGION` to the secret's region when it should differ from `AWS_REGION`
   - `AWS_CHANGE_TRACKER_SECRET_ID` only when the secret name differs from `fleetmarshal/aws-change-tracker-xai`
   - `AWS_CHANGE_TRACKER_ENABLED` = `true` so the weekly cron runs
5. Run the workflow from the Actions tab once and leave dry-run on. Read the artifact and the job summary.
6. Set `AWS_CHANGE_TRACKER_DRY_RUN` to `false` when the digest should be filed.

Optional variables: `AWS_CHANGE_TRACKER_PASS1_MODEL`, `AWS_CHANGE_TRACKER_PASS2_MODEL`, `AWS_CHANGE_TRACKER_MAX_ITEMS`, `AWS_CHANGE_TRACKER_PASS1_MAX_TOKENS`, `AWS_CHANGE_TRACKER_PASS2_MAX_TOKENS`, `AWS_CHANGE_TRACKER_LOOKBACK_DAYS`.

## Tests

From this directory, with no AWS credentials and no model calls:

```bash
python3 -m pytest tests/
```

Parsing, diffing, dedupe, digest formatting, catalog loading, the cursor, and both model passes are covered with fixtures and a fake xAI transport.

## Local dry-run shape

The command below is what the workflow runs after it has exported `XAI_API_KEY`. It needs network access to AWS docs, the What's New feed, GitHub, and `api.x.ai` before it can draft candidates.

```bash
python3 -m aws_change_tracker --repo-root ../.. --output-dir /tmp/aws-change-tracker-out --dry-run true
```
