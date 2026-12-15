# FleetMarshal infrastructure

OpenTofu configures the API, Lambdas, DynamoDB, Cognito, schedules, alarms, and the SPA bucket and CloudFront distribution. There is no Serverless Framework account and no `SERVERLESS_ACCESS_KEY`.

Resource names stay `<service>-<stage>-<function>` (default `fleetmarshal-dev-<function>`). Lambda environment variable names match the previous stack. Values that used to be account-specific (addresses, callback URLs, the Stripe Price id, extra Lambda ARNs) are variables. See `terraform.tfvars.example`.

## Layout

| Path | Purpose |
| --- | --- |
| `catalog.json` | Function handlers, routes, schedules. The local API runner reads this file. |
| `backend.hcl.example` | S3 backend settings. Copy and pass with `-backend-config`. |
| `bootstrap/` | One-time state bucket (versioning, AES256, public access block, lock-file lifecycle). Local state. |
| `scripts/package_lambda.sh` | Zip handlers plus non-boto3 requirements. |
| `cloudfront/` | SPA router and security-header CloudFront Functions. |

`versions.tf` sets `encrypt = true` and `use_lockfile = true`. Bucket, key, and region are not in the repo. Pass them at init:

```bash
tofu init -input=false \
  -backend-config="bucket=YOUR_TF_STATE_BUCKET" \
  -backend-config="key=fleetmarshal/terraform.tfstate" \
  -backend-config="region=us-east-1" \
  -backend-config="encrypt=true" \
  -backend-config="use_lockfile=true"
```

## Bootstrap the state bucket

Use credentials that can create an S3 bucket. This is separate from the GitHub deploy role.

```bash
cd infra/bootstrap
tofu init -input=false
tofu apply -input=false -var='state_bucket_name=YOUR_TF_STATE_BUCKET'
```

Keep `terraform.tfstate` from this directory somewhere safe (it is gitignored). The bucket has versioning so a bad apply can be recovered. Native S3 locking writes `<key>.tflock` next to the state object. Noncurrent lock versions expire after 7 days. Noncurrent state versions expire after 90 days.

## Deploy

```bash
cd backend && npm run package
cd ../infra
cp terraform.tfvars.example terraform.tfvars   # edit placeholders
tofu init -backend-config=backend.hcl
tofu plan
tofu apply
```

Required SSM parameters before plan (names are variables; these are the defaults):

- `/fleetmarshal/google-client-id`
- `/fleetmarshal/google-client-secret`
- `/fleetmarshal/policy-callback-token`
- `/fleetmarshal/google-client-id` and `/fleetmarshal/google-client-secret`, unless `ENABLE_GOOGLE_IDP=false`
- `/fleetmarshal/stripe-secret-key`, `/fleetmarshal/stripe-publishable-key`, and `/fleetmarshal/stripe-webhook-secret`, unless `BILLING_ENABLED=false`

`ENABLE_GOOGLE_IDP=false` sets `enable_google_idp` and skips the Google parameters. `BILLING_ENABLED=false` sets `enable_billing` and skips the Stripe parameters. Unset, both stay on.

Cognito sends mail through SES when `ses_from_email` is a verified identity in the same account. Leave it empty to use Cognito's built-in sender. The management-role template URL is the frontend bucket object `cf/fleetmarshal-mgmt-role.yaml`, which the frontend build publishes from `frontend/public/cf/`.

Outputs used by the frontend workflow:

- `user_pool_id`
- `user_pool_client_id`
- `cognito_domain`
- `service_endpoint`
- `frontend_bucket_name`
- `cloudfront_distribution_id`

## Local API

`serverless offline` is gone. From `backend/`:

```bash
python3 local_api.py
```

That listens on `http://127.0.0.1:3000`, sets `IS_OFFLINE=true`, and routes the catalog to the Python handlers. The Vite dev server defaults `VITE_API_URL` to that port. Handlers with an offline branch read the JSON mock files. Handlers without one still call AWS.

## GitHub Actions

`deploy-backend.yml` and `deploy-frontend.yml` assume `vars.AWS_DEPLOY_ROLE_ARN` with `aws-actions/configure-aws-credentials` and run OpenTofu. They skip on pull requests and on pushes to `main` when that variable or `vars.TF_STATE_BUCKET` is unset, and when the SSM parameters above are missing. `workflow_dispatch` fails instead of skipping. Pull requests plan. Pushes to `main` apply. The frontend workflow reads OpenTofu outputs, then syncs `frontend/dist` and invalidates CloudFront.

List variables (`COGNITO_CALLBACK_URLS`, `COGNITO_LOGOUT_URLS`, `FRONTEND_ALIASES`, `EXTRA_LAMBDA_INVOKE_ARNS`) must be JSON arrays when set as repository variables.

Create or update the role `fleetmarshal-github-deploy` with:

- `docs/github-oidc-deploy-role-trust.json` (replace `YOUR_ACCOUNT_ID`, `YOUR_GITHUB_ORG`, `YOUR_GITHUB_REPO`)
- `docs/github-oidc-deploy-role-policy.json` (replace `YOUR_TF_STATE_BUCKET`)

The policy assumes the name prefix `fleetmarshal-`. Cognito is scoped to `userpool/*` in the account because pool ARNs do not include the pool name. CloudFront distribution and origin-access-control APIs are on `*` because those APIs do not accept a distribution ARN for every call. `logs:DescribeLogGroups` is also on `*` because the read API requires it. Nothing in the policy is `iam:*`, `s3:*`, or `AdministratorAccess`.

Delete the `SERVERLESS_ACCESS_KEY` repository secret after the first successful OpenTofu apply. It is unused.

## Existing CloudFormation stack

`tofu apply` creates resources. It does not adopt the `fleetmarshal-dev` stack by itself. DynamoDB tables and the Cognito user pool hold data. Deleting that stack deletes them unless you retain and import first.

For a new account, apply is enough.

For the current account, import stateful resources before the first apply, then stop using Serverless so CloudFormation does not fight OpenTofu over the same names. Example (real ids come from AWS, not from this repo):

```bash
tofu import 'aws_dynamodb_table.this["users"]' fleetmarshal-users-dev
tofu import 'aws_cognito_user_pool.this' 'us-east-1_EXAMPLE'
tofu import 'module.api_lambda["getProfile"].aws_lambda_function.this' fleetmarshal-dev-getProfile
```

The post-confirmation function is `module.trigger_lambda["postConfirmation"].aws_lambda_function.this`. Every other function is `module.api_lambda["<name>"].aws_lambda_function.this`. Log groups live at `module.api_lambda["<name>"].aws_cloudwatch_log_group.this` (and the same path under `trigger_lambda`).

If a name already exists and is not imported, apply fails with `ResourceConflictException` or `EntityAlreadyExists`. Do not delete the CloudFormation stack until tables and the user pool are in OpenTofu state or explicitly retained. Recreating tables drops tenant data.

The previous SPA distribution is not in this configuration until you import it or cut DNS over to `cloudfront_domain_name`. `infrastructure/cloudfront-edge-functions.yaml` remains only for that older distribution.

Set production callback URLs, `ses_from_email`, `app_url`, `sender_email`, `platform_admin_emails`, `stripe_price_id`, `policies_repo`, and `cloudauditor_account_id` before apply. Defaults are empty or localhost, so an apply with the example file does not copy the previous production values.
