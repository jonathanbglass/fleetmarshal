# AGENTS.md

## Cursor Cloud specific instructions

FleetMarshal is a two-part app (see `README.md`, `INSTALL.md`):

- `backend/`: Python 3.11 AWS Lambda functions. Infrastructure is OpenTofu in `infra/`. Local API: `cd backend && python3 local_api.py` on `http://127.0.0.1:3000`.
- `frontend/`: React 19 + Vite 8 SPA (dev server on `http://localhost:5173`), auth via AWS Amplify/Cognito.

The startup update script already installs dependencies: frontend `npm ci`, backend `npm ci` (packaging scripts only), and the backend Python packages (`boto3`, `stripe`, plus the test deps `pytest` and `moto`) into the system Python via `pip install --break-system-packages`. No virtualenv is required. Python and pytest run directly with `python3`. (`INSTALL.md` documents an optional venv, which needs the `python3.12-venv` apt package if you prefer that workflow.)

### Node / Python versions
- `.nvmrc` pins Node 24 and CI uses 24, but the default Node 22.x satisfies Vite 8 (needs >=22.12). The vitest env is `happy-dom` (not `jsdom`), so no Node 24 requirement for tests. Node 24 is available via `nvm use 24` if ever needed.
- Python is 3.12 locally (Lambda runtime is 3.11); tests pass on 3.12.
- OpenTofu is pinned in `infra/.opentofu-version`. `tofu fmt -check` and `tofu init -backend=false && tofu validate` do not need AWS. Run `bash infra/scripts/package_lambda.sh` first: `source_code_hash` reads `infra/build/lambda.zip`.

### Lint / test / build / run
| Task | Command (from repo root) | Notes |
| --- | --- | --- |
| Backend tests | `cd backend && python3 -m pytest tests/` | **Scope to `tests/`** so pytest does not collect stray files outside the suite. Uses moto-mocked AWS; no real AWS needed. |
| Frontend tests | `cd frontend && npm test` | vitest, happy-dom. |
| Frontend lint | `cd frontend && npm run lint` | Runs, but the repo currently has pre-existing lint errors (unrelated to setup). |
| Frontend dev | `cd frontend && npm run dev` | Serves `http://localhost:5173`; public routes `/`, `/login`, `/signup`, `/iam-setup`, `/privacy` render without auth. |
| Frontend build | `cd frontend && npm run build` | Vite production build. |
| Backend local API | `cd backend && python3 local_api.py` | No vendor key. Sets `IS_OFFLINE` and serves the routes in `infra/catalog.json`. |
| OpenTofu check | `bash infra/scripts/package_lambda.sh && cd infra && tofu fmt -check -recursive && tofu init -backend=false && tofu validate` | Do not apply against a real account unless asked. |

### Related repository: fleetmarshal-policies
Policy-pipeline work (SCP commits/PRs) lives in a **separate** GitHub repo. `policies_repo` in OpenTofu sets `POLICIES_REPO`. `backend/git_client.py` still has a code default for that variable when the environment variable is omitted. This Cloud Agent checkout is only `fleetmarshal`. Cloning or calling that repo needs it added as an environment **repository dependency** so the generated GitHub token includes it. Offline/mock policy calls use `GITHUB_PAT` (or a fake PAT); production uses SSM `/fleetmarshal/github-pat`. Core frontend + mocked-API local work does not require the policies repo.

### Non-obvious gotchas
- **Offline mock mode.** `local_api.py` sets `IS_OFFLINE`, and a subset of handlers (`connections.py`, `scan.py` read paths, `approved_settings.py`, `remediation.py`, `terraform_repos.py`) then read/write local JSON mock files (`connections.json`, `scans.json`, `mock_state.json`, `data/settings.json`, `terraform_repos.json`) instead of DynamoDB. `terraform_repos.py` still calls GitHub unless the request includes a `files` snapshot. Handlers without an `IS_OFFLINE` branch (for example `users.py`, `invitations.py`, `organization.py`, `notifications.py`, `billing.py`, `saml.py`, and `scan.trigger_scan`'s `get_user_tenant` call) still hit real AWS DynamoDB, so those endpoints need AWS credentials.
- **No local DynamoDB emulator** is configured. Offline relies on the JSON mock files above.
- **Frontend UI login is gated by Cognito** with no local/mock auth path. Authenticated pages (Dashboard, Connections, etc.) require a real Cognito User Pool via `VITE_USER_POOL_ID` / `VITE_USER_POOL_CLIENT_ID` / `VITE_COGNITO_DOMAIN` (set in `frontend/.env`, git-ignored). `VITE_API_URL` defaults to `http://localhost:3000`.
- **Org adoption IAM.** Discover/findings only need Organizations read on `FleetMarshalRole`. Create landing OU and execute waves need CloudFormation parameter `EnableAdoption=true` on stack `FleetMarshal-MgmtRole` in the Master and Source management accounts. Without it AWS returns AccessDenied ("You don't have permissions to access this resource.").
- **Long-running HTTP work is async.** Remediate, revert, revert-all, impact assessment, and asset reports return **202** `{ jobId, status: "running" }` and run on worker Lambdas that are not on API Gateway (API Gateway REST cuts clients at 29s). Poll `GET /jobs/{jobId}` (frontend: `unwrapJob` in `frontend/src/api/jobs.js`). `POST /policy/apply` returns 202 after the git commit; per-account remediations run on `applyPolicyWorker`. Local `IS_OFFLINE` still runs that work inline (same as scans). `exportTenantData` and `rollbackPolicy` stay synchronous with timeout 29.
- **New routes.** Add the function to `infra/catalog.json`. OpenTofu builds API Gateway resources from that file. There is no CloudFormation 500-resource split.
- **App/Lambda logs.** Log groups retain 30 days (`log_retention_days`). Prefer `from common.logger import get_logger` (JSON lines) over bare `print` for new code. Error alarms cover `scanWorker`, `remediateWorker`, and `billingWebhook` only (no SNS action). The GitHub deploy role permissions are `docs/github-oidc-deploy-role-policy.json`.
- **Deploy IAM.** Do not add SNS topics unless that role can manage them. `enable_ses_domain` creates the SES domain identity, DKIM, and MAIL FROM records, and `docs/github-oidc-deploy-role-policy.json` allows those calls. Cognito `source_arn` is the domain identity when that flag is on, and `identity/<ses_from_email>` when it is off. SES production access stays a console step.
- **account-1 remediation.** Remediating the SECURITY alternate contact requires Lambda env `FLEETMARSHAL_SECURITY_CONTACT_EMAIL` (OpenTofu variable `security_contact_email`, optional `security_contact_name`). Scan works without it; apply fails closed if the email is unset.
- **Do not `tofu apply` to a real account from this agent unless the user asked.** State lives in an S3 bucket configured with `-backend-config`. The bucket is bootstrapped from `infra/bootstrap`.
