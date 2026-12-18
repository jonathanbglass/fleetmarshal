# FleetMarshal infrastructure

OpenTofu configures the API, Lambdas, DynamoDB, Cognito, schedules, alarms, and the SPA bucket and CloudFront distribution. There is no Serverless Framework account and no `SERVERLESS_ACCESS_KEY`.

The Control Tower landing zone is a different root module, `infrastructure/landing-zone`, with its own state key. The app deploy workflows do not apply it. See that directory's README for the management-account prerequisites and the landing zone apply, which takes about an hour.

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

The management-role template URL is the frontend bucket object `cf/fleetmarshal-mgmt-role.yaml`, which the frontend build publishes from `frontend/public/cf/`.

## Domain, certificates, email, and WAF

Leave the variables in this section unset. The distribution then keeps the default CloudFront certificate, the API stays on its execute-api URL, Cognito keeps its built-in sender (or an SES identity you verified yourself), and nothing attaches a web ACL.

| Variable | Default | What it does |
| --- | --- | --- |
| `domain_name` | empty | Creates a public hosted zone for this name, such as `example.com` or `app.example.com`. |
| `route53_zone_id` | empty | Uses this existing zone instead of creating one. |
| `frontend_hostname` | empty | SPA name, such as `app.example.com`. Issues the us-east-1 certificate, adds the CloudFront alias, and creates A and AAAA alias records. |
| `api_hostname` | empty | API name, such as `api.example.com`. Adds an edge custom domain on the existing API and alias records. `service_endpoint` becomes `https://api.example.com`. |
| `frontend_aliases` | `[]` | Extra CloudFront names. With `frontend_hostname`, the issued certificate covers them. Without it, set `frontend_acm_certificate_arn`. |
| `enable_ses_domain` | `false` | Verifies an SES domain and publishes the verification TXT, three DKIM CNAMEs, and MAIL FROM records. |
| `ses_domain` | zone name | Domain identity, such as `example.com`. |
| `enable_ses_mail_from` | `true` | With the domain enabled, publishes `mail.<ses_domain>` (or `ses_mail_from_domain`) MX and SPF records. |
| `ses_wait_for_verification` | `false` | Apply waits until SES reports the domain verified. Use this only when the zone is already delegated. |
| `enable_waf` | `false` | CLOUDFRONT web ACL on the SPA distribution, and a REGIONAL web ACL on the API stage. |
| `waf_rate_limit` | `2000` | Requests from one IP in a five-minute window, on both web ACLs. Minimum 100. |

GitHub Actions variables use the same names in upper case (`DOMAIN_NAME`, `ROUTE53_ZONE_ID`, `FRONTEND_HOSTNAME`, `API_HOSTNAME`, `ENABLE_SES_DOMAIN`, `SES_DOMAIN`, `ENABLE_SES_MAIL_FROM`, `SES_MAIL_FROM_DOMAIN`, `SES_WAIT_FOR_VERIFICATION`, `ENABLE_WAF`, `WAF_RATE_LIMIT`). An unset variable does not override the default. `true` and `false` are the only values that set the booleans.

`frontend_hostname` and `api_hostname` need a zone (`domain_name` or `route53_zone_id`). Every name has to be that zone's apex or a name under it. Leave `frontend_acm_certificate_arn` empty when `frontend_hostname` is set.

The certificate is DNS-validated and issued with the `aws.use1` provider alias so CloudFront can use it. The API is edge-optimized, so its custom domain uses that same us-east-1 certificate. A certificate in `aws_region` is not created. The execute-api URL keeps working. With `api_hostname`, the stage is mapped at the root of that name, and the security-header function allows that origin on `connect-src`.

`enable_waf` creates two web ACLs. The CloudFront ACL is scope `CLOUDFRONT` in us-east-1 and is set on the SPA distribution. The API ACL is scope `REGIONAL` in `aws_region` and is associated with the API stage. AWS WAF evaluates the client IP on that edge-optimized REST API. Both ACLs use `AWSManagedRulesCommonRuleSet` and a rate-based rule. The API ACL counts `SizeRestrictions_BODY` so large JSON posts still reach the functions. The other rules in the group keep their own actions.

### SES identities and Cognito

Cognito's `source_arn` is `arn:aws:ses:<region>:<account>:identity/<identity>`.

- `enable_ses_domain` false and `ses_from_email` set: the identity name is the address (`identity/noreply@example.com`). That matches an email identity you verified yourself.
- `enable_ses_domain` true and `ses_from_email` is an address at that domain: the identity name is the domain (`identity/example.com`). A domain identity does not create `identity/<address>`, and Cognito rejects that ARN. The From address stays `ses_from_email`. The address itself does not need its own SES identity.

The functions call `ses:SendEmail` with `Source` set to `sender_email` (invitations and offboarding wrap it as `FleetMarshal <sender_email>`). A verified domain authorizes any address at that domain, including a subdomain, so those calls use the same domain identity. Set `sender_email` to an address at `ses_domain`. `invitations.py` sends with the function's region, which is where this identity is created.

Leave `ses_from_email` empty to keep Cognito's built-in sender. Set it after the domain shows verified, or set `ses_wait_for_verification` when the zone is already delegated so apply waits for that status before Cognito stores the ARN.

### Steps OpenTofu cannot do

1. **Registrar name servers.** When `domain_name` creates the zone, output `route53_name_servers` is the delegation set. At the registrar, set the domain's name servers to that list. Records do not resolve until the delegation is in place. `route53_zone_id` means the zone is already delegated.
2. **SES production access.** In the SES console for `aws_region`, request production access for the account. OpenTofu cannot submit that request. Until it is approved, SES delivers only to verified identities.

Apply once with `enable_ses_domain` and the zone, delegate the name servers if the zone is new, and apply again after the domain is verified if you also set `ses_from_email` on the first apply and Cognito rejected the identity.

Outputs used by the frontend workflow:

- `user_pool_id`
- `user_pool_client_id`
- `cognito_domain`
- `service_endpoint` (the `api_hostname` URL when that variable is set, otherwise the execute-api stage URL)
- `frontend_bucket_name`
- `cloudfront_distribution_id`
- `route53_name_servers`, when `domain_name` creates the zone

## Local API

`serverless offline` is gone. From `backend/`:

```bash
python3 local_api.py
```

That listens on `http://127.0.0.1:3000`, sets `IS_OFFLINE=true`, and routes the catalog to the Python handlers. The Vite dev server defaults `VITE_API_URL` to that port. Handlers with an offline branch read the JSON mock files. Handlers without one still call AWS.

## GitHub Actions

`deploy-backend.yml` and `deploy-frontend.yml` assume `vars.AWS_DEPLOY_ROLE_ARN` with `aws-actions/configure-aws-credentials` only when `github.ref` is `refs/heads/main`, then run OpenTofu. They do not run on pull requests. A pull request can change the workflow, so it must not receive the deploy role. `ci.yml` still runs `tofu validate` without AWS credentials. Pushes to `main` apply. They skip when `AWS_DEPLOY_ROLE_ARN` or `TF_STATE_BUCKET` is unset, and when the SSM parameters above are missing. `workflow_dispatch` fails instead of skipping, and it fails when the selected ref is not `refs/heads/main`. The frontend workflow reads OpenTofu outputs, then syncs `frontend/dist` and invalidates CloudFront. Update the account bootstrap stack (or the trust document below) so the live role drops any `pull_request` subject. Until that update, the role in AWS can still be assumed by a pull request workflow.

List variables (`COGNITO_CALLBACK_URLS`, `COGNITO_LOGOUT_URLS`, `FRONTEND_ALIASES`, `EXTRA_LAMBDA_INVOKE_ARNS`) must be JSON arrays when set as repository variables. Domain, SES, and WAF variables are listed under [Domain, certificates, email, and WAF](#domain-certificates-email-and-waf). Unset, they leave DNS, the issued certificate, the SES domain, and the web ACLs out of the apply.

Create or update the role `fleetmarshal-github-deploy` with:

- `docs/github-oidc-deploy-role-trust.json` (replace `YOUR_ACCOUNT_ID`, `YOUR_GITHUB_ORG`, `YOUR_GITHUB_REPO`)
- `docs/github-oidc-deploy-role-policy.json` (replace `YOUR_TF_STATE_BUCKET`)

The policy assumes the name prefix `fleetmarshal-`. Cognito is scoped to `userpool/*` in the account because pool ARNs do not include the pool name. CloudFront distribution and origin-access-control APIs are on `*` because those APIs do not accept a distribution ARN for every call. `logs:DescribeLogGroups` is also on `*` because the read API requires it. Route 53 zone changes, ACM certificate management, SES domain verification, and WAFv2 web ACLs named `fleetmarshal-*` are included. `acm:RequestCertificate`, `route53:CreateHostedZone`, and the SES identity calls are on `*` because those APIs do not take the resource ARN. Nothing in the policy is `iam:*`, `s3:*`, or `AdministratorAccess`.

`logs.archive_enabled` adds bucket `fleetmarshal-workflow-logs-<account id>` (or `workflow_log_bucket_name`). The bootstrap stack creates `alias/fleetmarshal-workflow-logs`. The deploy role may `s3:PutObject` on that bucket and may `kms:Encrypt` and `kms:GenerateDataKey` for that alias. It may not `s3:GetObject`, `s3:DeleteObject`, or `kms:Decrypt` for those logs. `s3:ListBucket` is present because S3 uses it for `HeadBucket`. Retention is `workflow_log_transition_days` (Glacier, default 90) and `workflow_log_expiration_days` (default 365). `workflow_log_object_lock_enabled` defaults to false. `.github/workflows/archive-workflow-logs.yml` uploads the deploy run after it finishes and skips when the bucket is missing.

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

Set production callback URLs, `ses_from_email`, `app_url`, `sender_email`, `platform_admin_emails`, `stripe_price_id`, `policies_repo`, and `cloudauditor_account_id` before apply. Defaults are empty or localhost, so an apply with the example file does not copy the previous production values. `domain_name`, `frontend_hostname`, `api_hostname`, `enable_ses_domain`, and `enable_waf` also default off.
