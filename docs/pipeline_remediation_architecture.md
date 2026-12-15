# Pipeline-Driven Remediation Architecture for FleetMarshal

## Executive Summary

Your DevSecOps engineer is right — FleetMarshal's current remediation system is essentially a bespoke pipeline engine embedded inside Lambda functions. By extracting the **what** (security settings as Infrastructure-as-Code) from the **how** (execution via a CI/CD pipeline), we gain version control, audit trails, rollback, approval gates, parallel execution, and the entire GitOps ecosystem for free.

This document proposes rearchitecting FleetMarshal's remediation from an **imperative Lambda-driven model** to a **declarative GitOps model** where the FleetMarshal GUI becomes a "policy editor" that commits IaC changes to a Git repo, and a GitHub Actions pipeline applies them.

> [!NOTE]
> **Scope**: This is an MVP targeting the demo accounts and organizations. No dual-engine transition period — we build the pipeline, switch over, and retire `remediation.py`.

---

## Current Architecture (As-Is)

```mermaid
flowchart LR
    UI["FleetMarshal GUI"] -->|"Fix Issue" click| API["API Gateway"]
    API --> Lambda["remediation.py Lambda"]
    Lambda -->|STS AssumeRole| MgmtAcct["Management Account"]
    Lambda -->|"iterate accounts x regions"| MemberAccts["Member Accounts"]
    Lambda -->|Deploy SCPs| OrgRoot["Organization Root"]
    
    StackSet["security-baseline.yaml"] -.->|Deployed manually| MemberAccts
```

### Current Pain Points

| Problem | Impact |
|---|---|
| Remediation logic is monolithic Python (1,014 lines) | Hard to test, review, or extend |
| Lambda timeout risk (15 min max) for large orgs | Partial remediation, no resume |
| No version control on applied policies | Can't diff, audit, or rollback changes |
| No approval workflow | Admin clicks "Fix" → immediate execution |
| StackSet and imperative paths are disconnected | Drift between what's declared and what's applied |
| `security-baseline.yaml` deployed manually | No CI/CD for the most critical infrastructure |

---

## Two Distinct Pipeline Systems

> [!IMPORTANT]
> FleetMarshal has **two completely separate workflow systems** with different owners, repos, credentials, and trust boundaries. Mixing them would be a security and operational anti-pattern.

| | **Platform CI/CD** | **Customer Remediation Pipeline** |
|---|---|---|
| **Purpose** | Deploy the FleetMarshal SaaS application | Apply security policies to customer AWS orgs |
| **Repository** | `fleetmarshal` (existing) | `fleetmarshal-policies` (new, separate repo) |
| **Triggered by** | Code changes to `backend/`, `frontend/` | User toggling settings in GUI, or cron schedule |
| **Workflows** | `deploy-backend.yml`, `deploy-frontend.yml` | `plan.yml`, `apply.yml`, `scheduled-drift.yml` |
| **AWS credentials** | FleetMarshal's own IAM user | Per-customer OIDC role → customer's management account |
| **Blast radius** | FleetMarshal infra only | Customer's entire AWS Organization |
| **Who owns** | FleetMarshal engineering team | FleetMarshal on behalf of the customer |
| **Approval model** | Push-to-main auto-deploy | PR review / customer approval gates |

The existing `deploy-backend.yml` and `deploy-frontend.yml` in the `fleetmarshal` repo remain untouched. The remediation pipeline is an entirely separate system.

---

## Proposed Architecture (To-Be)

```mermaid
flowchart TB
    subgraph "FleetMarshal Platform CI/CD<br/>(EXISTING — unchanged)"
        FMRepo["fleetmarshal repo"]
        DeployBE["deploy-backend.yml"]
        DeployFE["deploy-frontend.yml"]
        FMInfra["FleetMarshal AWS Infra<br/>(Lambda, API GW, Cognito)"]
        FMRepo --> DeployBE & DeployFE --> FMInfra
    end

    subgraph "FleetMarshal Application"
        GUI["FleetMarshal GUI<br/>(Policy Editor)"]
        API["FleetMarshal API"]
        DB["DynamoDB<br/>(connections, settings, audit)"]
    end

    subgraph "Customer Remediation Pipeline<br/>(NEW — separate repo & creds)"
        PolicyRepo["fleetmarshal-policies repo"]
        TFVars["Per-Org tfvars"]
        Plan["tf plan on PR"]
        Apply["tf apply on merge"]
        Drift["Scheduled drift detection"]
    end

    subgraph "Customer AWS"
        CustOrg["Customer AWS Org"]
        CustMembers["Member Accounts"]
    end

    GUI -->|"Shopping Cart → Checkout"| API
    API -->|"Generate tfvars + commit"| PolicyRepo
    PolicyRepo --> Plan -->|"PR approval"| Apply
    Apply -->|"OIDC → customer IAM role"| CustOrg
    Apply -->|"Webhook callback"| API
    API -->|"Update status + audit log"| DB
    Drift -->|"Weekly cron"| CustOrg
    Drift -->|"Report drift"| API

    style FMRepo fill:#64748b,color:#fff
    style GUI fill:#6366f1,color:#fff
    style PolicyRepo fill:#f59e0b,color:#000
    style Apply fill:#10b981,color:#fff
    style CustOrg fill:#ef4444,color:#fff
```

---

## Shopping Cart UX Pattern

Yes — the UI workflow is exactly like e-commerce checkout. The user browses settings, queues changes, reviews the "cart," and a single "Apply" triggers the backend.

### User Flow

```mermaid
flowchart LR
    A["Browse<br/>Security Settings"] --> B["Toggle Controls<br/>(Add to Cart)"]
    B --> C["Review Cart<br/>(Queued Changes)"]
    C --> D{"Approve?"}
    D -->|Yes| E["Backend commits<br/>tfvars to repo"]
    D -->|Edit| B
    E --> F["Pipeline runs<br/>tf plan"]
    F --> G["Plan shown in<br/>GUI / PR comment"]
    G --> H["Apply<br/>(merge to main)"]
    H --> I["Status: Applied ✅"]
    
    style A fill:#e2e8f0,color:#000
    style C fill:#fef3c7,color:#000
    style E fill:#dbeafe,color:#000
    style I fill:#d1fae5,color:#000
```

### Screen-by-Screen Breakdown

#### 1. Settings Browser (existing scan details page, enhanced)
Each security control shows:
- **Current state** (from last scan): Compliant ✅ / Non-Compliant ❌
- **Desired state toggle**: Enable / Disable switch
- **"Add to Cart" indicator**: badge count shows queued changes

#### 2. Review Cart (new panel/modal)
Before committing, the user sees:
- List of all queued changes (e.g., "Enable EBS Encryption across 4 accounts")
- Estimated impact summary (from existing `_dry_run_preview` logic)
- **Mode selector**: "Apply immediately" vs. "Create approval request (PR)"
- **"Apply Changes" button** → triggers the commit

#### 3. Pipeline Status (new component)
After checkout:
- Status card: `Committed → Planning → Awaiting Approval → Applying → Complete`
- Link to the GitHub PR (with the terraform plan diff)
- Link to the GitHub Actions run log
- When pipeline completes → auto-updates the scan status

#### 4. State Management
The cart is **client-side state** (React `useState` or `useReducer`) until checkout. No backend calls during browsing — the backend is only hit when the user clicks "Apply Changes." This keeps it simple and snappy.

```javascript
// Simplified cart state
const [cart, setCart] = useState({});
// e.g. { "storage-1": true, "storage-3": true, "iam-1": false }

const addToCart = (settingId, enabled) => {
  setCart(prev => ({ ...prev, [settingId]: enabled }));
};

const checkout = async () => {
  await api.post('/policy/apply', {
    connectionId,
    orgId,
    settings: cart
  });
};
```

---

## Pre-Built Terraform Modules

> **Answer: Nearly 100% of the Terraform is pre-built.** The customer-specific section is just one auto-generated file: `terraform.tfvars`.

### Module Structure

The modules are **fully written, tested, and versioned** in the `modules/` directory. They are generic, reusable building blocks:

```
modules/
├── s3-bpa/                    # ~30 lines of HCL
│   ├── main.tf                # aws_s3_account_public_access_block
│   ├── variables.tf           # enabled (bool), accounts (list)
│   └── outputs.tf
├── ebs-encryption/            # ~50 lines (multi-region)
├── root-lockdown/             # ~40 lines (SCP resource)
├── password-policy/           # ~25 lines
├── cloudtrail/                # ~80 lines (bucket + trail + validation)
├── s3-encryption/             # ~35 lines
├── dynamodb-pitr/             # ~30 lines
└── unauthorized-api-alarm/    # ~40 lines
```

### What's Pre-Built vs. What's Generated

| Layer | Pre-Built? | Who Writes It |
|---|---|---|
| `modules/*` (all Terraform logic) | ✅ 100% pre-built | Engineers, one-time |
| `organizations/{org}/main.tf` (module calls) | ✅ Templated, auto-generated once at onboarding | FleetMarshal backend |
| `organizations/{org}/providers.tf` (AWS auth) | ✅ Templated, auto-generated once | FleetMarshal backend |
| `organizations/{org}/backend.tf` (state config) | ✅ Templated, auto-generated once | FleetMarshal backend |
| **`organizations/{org}/terraform.tfvars`** | **🔄 Generated on every change** | **FleetMarshal backend (the only file that changes)** |

### Example `terraform.tfvars` (the only file FleetMarshal writes)

```hcl
# Auto-generated by FleetMarshal — 2026-02-28T23:00:00Z
# Organization: Demo Org (o-abc123def4)

enable_s3_bpa           = true
enable_ebs_encryption   = true
enable_root_lockdown    = false
enable_password_policy  = true
enable_s3_encryption    = true
enable_dynamodb_pitr    = false
enable_cloudtrail       = true
enable_trail_validation = true
enable_trail_logging    = true
enable_unauth_alarm     = true
control_tower_managed   = false
```

### Example `main.tf` (templated, generated once at onboarding)

```hcl
# Auto-generated by FleetMarshal at onboarding — do not edit manually.

module "s3_bpa" {
  source  = "../../modules/s3-bpa"
  count   = var.enable_s3_bpa ? 1 : 0
  providers = { aws = aws.management }
}

module "ebs_encryption" {
  source  = "../../modules/ebs-encryption"
  count   = var.enable_ebs_encryption ? 1 : 0
  providers = { aws = aws.management }
}

module "root_lockdown" {
  source  = "../../modules/root-lockdown"
  count   = var.enable_root_lockdown ? 1 : 0
  providers = { aws = aws.management }
}

# ... one block per control
```

> [!TIP]
> This means the entire "remediation" action from the user's perspective is: **toggle a few booleans in the GUI → backend changes `true`/`false` values in one `.tfvars` file → pipeline applies it.** That's it. The heavy lifting (Terraform modules, providers, state) is all set up once.

---

## Multi-Tenant Repo Strategy

### Single Repo, Directory-Per-Org — With Path-Based Isolation

```
fleetmarshal-policies/
├── modules/                          # Shared (read-only for pipelines)
├── organizations/
│   ├── o-abc123def4/                 # Demo Org 1
│   │   ├── main.tf
│   │   ├── terraform.tfvars          # ← Only file FleetMarshal modifies
│   │   ├── backend.tf                # Points to unique S3 state key
│   │   └── providers.tf              # Assumes role in THIS org's mgmt account
│   ├── o-xyz789ghi0/                 # Demo Org 2
│   │   ├── main.tf
│   │   ├── terraform.tfvars
│   │   ├── backend.tf
│   │   └── providers.tf
│   └── ...
├── .github/
│   └── workflows/
│       ├── plan.yml
│       ├── apply.yml
│       └── scheduled-drift.yml
└── CODEOWNERS
```

### How Path-Based Isolation Prevents Cross-Org Changes

GitHub Actions workflows use `paths` filters and a detection step to **only run Terraform for the org whose files changed**:

```yaml
# In apply.yml
on:
  push:
    branches: [main]
    paths: ['organizations/**']

jobs:
  detect:
    runs-on: ubuntu-latest
    outputs:
      changed_orgs: ${{ steps.find.outputs.orgs }}
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 2
      - id: find
        run: |
          # Only find org dirs with changed files in THIS commit
          ORGS=$(git diff --name-only HEAD~1 HEAD \
            | grep '^organizations/' \
            | cut -d'/' -f2 \
            | sort -u \
            | jq -R -s -c 'split("\n") | map(select(. != ""))')
          echo "orgs=$ORGS" >> "$GITHUB_OUTPUT"

  apply:
    needs: detect
    if: needs.detect.outputs.changed_orgs != '[]'
    strategy:
      matrix:
        org: ${{ fromJson(needs.detect.outputs.changed_orgs) }}
    runs-on: ubuntu-latest
    steps:
      # Only runs terraform in the changed org's directory
      - name: Terraform Apply
        working-directory: organizations/${{ matrix.org }}
        run: terraform init && terraform apply -auto-approve
```

**Key safeguards:**
1. **Path filter**: Workflow only triggers if files under `organizations/` changed
2. **Git diff detection**: Only orgs with actually-changed files are included in the matrix
3. **Separate Terraform state**: Each org has its own `backend.tf` pointing to a unique S3 state key (`s3://tf-state/orgs/{org-id}/terraform.tfstate`)
4. **Separate provider auth**: Each org's `providers.tf` assumes a role into **that org's** management account only
5. **CODEOWNERS**: Can require specific reviewers per org directory

### Why Not One Repo Per Customer?

| | Single Repo (Directory-Per-Org) | Repo Per Customer |
|---|---|---|
| **MVP simplicity** | ✅ One repo to manage | ❌ N repos, N sets of secrets |
| **Module sharing** | ✅ Relative path `../../modules/` | ❌ Git submodules or Terraform registry |
| **Credential management** | ✅ One set of GitHub secrets | ❌ Duplicate per repo |
| **Workflow maintenance** | ✅ One set of workflows | ❌ N copies to keep in sync |
| **Tenant isolation** | ⚠️ Path-based (good enough for MVP) | ✅ Full repo-level isolation |
| **Scale to 100+ orgs** | ⚠️ Eventually needs splitting | ✅ Natural isolation |

> [!NOTE]
> For MVP / demo scope, single repo with directory isolation is the right call. If FleetMarshal scales to dozens of paying customers with strict isolation requirements, migrating to per-customer repos (or a Terraform Cloud workspace-per-org model) is a natural evolution.

---

## Connection Lifecycle: Onboarding & Offboarding

Both creating and deleting a connection must update the policies repo. These hooks live in the existing `connections.py` flow.

### Onboarding (New Connection)

When a user connects a new AWS Organization via the FleetMarshal GUI:

```mermaid
sequenceDiagram
    participant UI as FleetMarshal GUI
    participant API as connections.py
    participant Git as git_client.py
    participant Repo as fleetmarshal-policies
    participant GHA as GitHub Actions
    
    UI->>API: POST /connections (roleArn, externalId, orgId)
    API->>API: Validate role, fetch org name & accounts
    API->>API: Save connection to DynamoDB
    API->>Git: scaffold_org(org_id, role_arn, account_list)
    Git->>Git: Generate main.tf, providers.tf, backend.tf, terraform.tfvars
    Git->>Repo: Single commit: "Onboard org {org-id}"
    Repo->>GHA: apply.yml triggers
    GHA->>GHA: terraform init (no resources yet, all toggles = false)
    GHA->>API: POST /policy/callback (status: "initialized")
```

**What gets generated:**

| File | Contents | Changes after onboarding? |
|---|---|---|
| `main.tf` | Module invocations with `count = var.enable_x ? 1 : 0` | No (static) |
| `providers.tf` | AWS provider with `assume_role { role_arn = "arn:...:{org's mgmt role}" }` | No (static) |
| `backend.tf` | S3 key: `orgs/{org-id}/terraform.tfstate` | No (static) |
| `terraform.tfvars` | All controls set to `false` | **Yes — every time user changes settings** |

**Code change**: Add a call to `git_client.scaffold_org()` at the end of `create_connection()` in `connections.py`.

### Offboarding (Deleting a Connection)

Deleting is a **two-phase async process** — you must destroy resources before removing config:

```mermaid
sequenceDiagram
    participant UI as FleetMarshal GUI
    participant API as connections.py
    participant Git as git_client.py
    participant Repo as fleetmarshal-policies
    participant GHA as GitHub Actions
    participant AWS as Customer AWS
    
    UI->>API: DELETE /connections/{id}
    API->>API: Mark connection as "decommissioning"
    
    Note over API,Repo: Phase 1: Destroy resources
    API->>Git: Set all tfvars to false
    Git->>Repo: Commit: "Decommission org {org-id} — disable all controls"
    Repo->>GHA: apply.yml triggers
    GHA->>AWS: terraform apply (destroys all managed resources)
    GHA->>API: POST /policy/callback (status: "destroyed")
    
    Note over API,Repo: Phase 2: Cleanup
    API->>Git: Delete organizations/{org-id}/ directory
    Git->>Repo: Commit: "Remove org {org-id} config"
    API->>API: Delete connection from DynamoDB
    API->>API: Delete S3 state file (optional)
```

> [!WARNING]
> **Never skip Phase 1.** Deleting the directory without running `terraform destroy` first would orphan resources (SCPs, Config Rules, CloudTrail trails, etc.) in the customer's AWS accounts with no way to track or remove them via the pipeline.

**MVP simplification**: For demo scope, Phase 2 cleanup (directory deletion + state file removal) can be manual. The critical part is Phase 1 — setting all toggles to `false` so Terraform removes the resources.

**Code change**: Modify `delete_connection()` in `connections.py` to:
1. Call `git_client.decommission_org(org_id)` (sets all tfvars to false, commits)
2. Mark the connection as `"status": "decommissioning"` instead of deleting immediately
3. The `/policy/callback` webhook handler completes the deletion when it receives the `"destroyed"` status

---

## Audit Logging for GitOps

### Strategy: GitHub Webhook Events → DynamoDB Audit Table → Existing Audit Log Tab

You already have an audit log table and an Audit Log tab in the GUI. We pipe GitOps events into the **same system** — no new tooling needed.

```mermaid
flowchart LR
    subgraph "GitHub"
        PR["PR Created"]
        Plan["Plan Complete"]
        Merge["PR Merged"]
        Apply["Apply Complete"]
    end
    
    subgraph "FleetMarshal Backend"
        Callback["/policy/callback"]
        AuditFn["log_action()"]
    end
    
    subgraph "Storage"
        AuditTable["DynamoDB audit table"]
    end
    
    subgraph "Frontend"
        AuditTab["Audit Log Tab"]
    end
    
    PR & Plan & Merge & Apply -->|"Webhook POST"| Callback
    Callback --> AuditFn --> AuditTable
    AuditTab -->|"GET /audit"| AuditTable
```

### What Gets Logged

Every pipeline event writes to the existing audit table via the existing `log_action()` function in `common/audit.py`:

| Event | Action | Details |
|---|---|---|
| User clicks "Apply Changes" | `policy_commit` | `{settings: {storage-1: true, ...}, commitSha: "abc123", orgId: "o-xxx"}` |
| PR opened | `policy_pr_created` | `{prUrl: "https://...", orgId: "o-xxx", branch: "policy/o-xxx/..."}` |
| Terraform plan completes | `policy_plan_complete` | `{planSummary: "3 to add, 0 to change, 0 to destroy", orgId: "o-xxx"}` |
| PR merged / approved | `policy_approved` | `{approvedBy: "user@email", mergeCommit: "def456"}` |
| Terraform apply completes | `policy_applied` | `{runId: "12345", status: "success", orgId: "o-xxx"}` |
| Drift detected | `policy_drift_detected` | `{orgId: "o-xxx", driftSummary: "2 resources drifted"}` |
| Rollback triggered | `policy_rollback` | `{revertCommit: "ghi789", originalCommit: "abc123"}` |

### Tools We're Reusing (Not Reinventing)

| Need | Tool | Why |
|---|---|---|
| Audit data storage | **DynamoDB audit table** (existing) | Already have it, already queried by the Audit Log tab |
| Audit write function | **`common/audit.py` → `log_action()`** (existing) | Already handles tenant isolation, timestamps, structured details |
| Audit UI | **Audit Log tab** (existing) | Just needs new event type rendering |
| Git commit history | **GitHub REST API** (`GET /repos/.../commits`) | Free, queryable, already authenticated |
| Pipeline run logs | **GitHub Actions API** (`GET /repos/.../actions/runs`) | Linkable from the audit entry |
| Webhook delivery | **GitHub Webhooks** (built-in) | No custom infra; GitHub POSTs to our callback endpoint |

> [!TIP]
> The only new code needed is: (1) a `/policy/callback` Lambda endpoint that receives GitHub webhook POSTs and calls `log_action()`, and (2) a small frontend update to render the new `policy_*` event types in the Audit Log tab with appropriate icons and links. No new logging infrastructure, no new databases, no third-party tools.

### If You Want More Later

For advanced audit needs beyond MVP, these tools integrate well without reinventing:
- **GitHub Audit Log API** (Enterprise) — full API access to GitHub's own audit log
- **AWS CloudTrail** — already captures the Terraform-initiated API calls on the AWS side
- **Terraform Cloud** — has built-in audit logging, state versioning, and a run history API (if you ever outgrow GitHub Actions)

---

## Detailed Design

### Backend Changes

#### New API Endpoints

| Endpoint | Purpose |
|---|---|
| `POST /policy/apply` | Accepts cart settings, generates tfvars, commits to repo |
| `GET /policy/status/{orgId}` | Returns pipeline status for an org |
| `POST /policy/callback` | Webhook receiver from GitHub Actions (writes audit log) |
| `GET /policy/history/{orgId}` | Returns Git commit history for an org's config |
| `POST /policy/rollback` | Creates a revert commit |

#### Policy Generator Module (`backend/policy_generator.py`)

Translates FleetMarshal settings into a `terraform.tfvars` string:

```python
def generate_tfvars(org_id: str, settings: dict) -> str:
    """
    Input:  {"storage-1": True, "storage-3": True, "iam-1": False, ...}
    Output: HCL-formatted tfvars string
    """
    return f"""
# Auto-generated by FleetMarshal — {datetime.utcnow().isoformat()}
# Organization: {org_id}

enable_s3_bpa           = {str(settings.get('storage-1', False)).lower()}
enable_ebs_encryption   = {str(settings.get('storage-3', False)).lower()}
enable_root_lockdown    = {str(settings.get('iam-1', False)).lower()}
enable_password_policy  = {str(settings.get('iam-5', False)).lower()}
enable_s3_encryption    = {str(settings.get('storage-2', False)).lower()}
enable_dynamodb_pitr    = {str(settings.get('db-1', False)).lower()}
enable_cloudtrail       = {str(settings.get('logging-1', False)).lower()}
enable_trail_validation = {str(settings.get('logging-2', False)).lower()}
enable_trail_logging    = {str(settings.get('logging-3', False)).lower()}
enable_unauth_alarm     = {str(settings.get('monitor-1', False)).lower()}
control_tower_managed   = {str(settings.get('isControlTower', False)).lower()}
"""
```

#### Git Integration (`backend/git_client.py`)

Uses the GitHub API (via `PyGithub` or direct REST) to:
1. Read the current `terraform.tfvars` for an org
2. Commit updated `tfvars` to a branch
3. Open a PR (if approval mode) or push directly (if auto-apply)
4. Read pipeline run status

### Pipeline Design (GitHub Actions)

#### `plan.yml` — Triggered on PR

```yaml
name: Terraform Plan
on:
  pull_request:
    paths: ['organizations/**']

jobs:
  detect:
    runs-on: ubuntu-latest
    outputs:
      changed_orgs: ${{ steps.find.outputs.orgs }}
    steps:
      - uses: actions/checkout@v4
      - id: find
        run: |
          ORGS=$(git diff --name-only origin/main...HEAD \
            | grep '^organizations/' | cut -d'/' -f2 \
            | sort -u | jq -R -s -c 'split("\n") | map(select(. != ""))')
          echo "orgs=$ORGS" >> "$GITHUB_OUTPUT"

  plan:
    needs: detect
    strategy:
      matrix:
        org: ${{ fromJson(needs.detect.outputs.changed_orgs) }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: hashicorp/setup-terraform@v3
      - name: Configure AWS (OIDC)
        uses: aws-actions/configure-aws-credentials@v4
        with:
          role-to-assume: ${{ secrets.PIPELINE_ROLE_ARN }}
          aws-region: us-east-1
      - name: Terraform Plan
        working-directory: organizations/${{ matrix.org }}
        run: |
          terraform init
          terraform plan -no-color 2>&1 | tee plan.txt
      - name: Post plan to PR
        uses: actions/github-script@v7
        with:
          script: |
            const plan = require('fs').readFileSync(
              `organizations/${{ matrix.org }}/plan.txt`, 'utf8');
            github.rest.issues.createComment({
              owner: context.repo.owner,
              repo: context.repo.repo,
              issue_number: context.issue.number,
              body: `## Terraform Plan: \`${{ matrix.org }}\`\n\`\`\`\n${plan.slice(0,60000)}\n\`\`\``
            });
```

#### `apply.yml` — Triggered on merge to main

```yaml
name: Terraform Apply
on:
  push:
    branches: [main]
    paths: ['organizations/**']

jobs:
  detect:
    # (same git diff detection as above)

  apply:
    needs: detect
    if: needs.detect.outputs.changed_orgs != '[]'
    strategy:
      matrix:
        org: ${{ fromJson(needs.detect.outputs.changed_orgs) }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: hashicorp/setup-terraform@v3
      - name: Configure AWS (OIDC)
        uses: aws-actions/configure-aws-credentials@v4
        with:
          role-to-assume: ${{ secrets.PIPELINE_ROLE_ARN }}
          aws-region: us-east-1
      - name: Terraform Apply
        working-directory: organizations/${{ matrix.org }}
        run: terraform init && terraform apply -auto-approve
      - name: Callback to FleetMarshal
        if: always()
        run: |
          STATUS=${{ job.status == 'success' && 'applied' || 'failed' }}
          curl -s -X POST "${{ secrets.FLEETMARSHAL_API_URL }}/policy/callback" \
            -H "Authorization: Bearer ${{ secrets.CALLBACK_TOKEN }}" \
            -H "Content-Type: application/json" \
            -d "{\"orgId\": \"${{ matrix.org }}\", \"status\": \"$STATUS\", \"runId\": \"${{ github.run_id }}\"}"
```

### Authentication & Security

```mermaid
flowchart LR
    subgraph "FleetMarshal Backend"
        API["Lambda"]
        GHToken["GitHub PAT<br/>(SSM Parameter)"]
    end
    
    subgraph "GitHub"
        Repo["fleetmarshal-policies"]
        Actions["GitHub Actions"]
    end
    
    subgraph "AWS"
        OIDC["GitHub OIDC Provider"]
        PipelineRole["Pipeline IAM Role"]
        MgmtRole["FleetMarshal-Mgmt Role"]
        MemberRole["SecurityRemediation Role"]
    end
    
    API -->|Commit via PAT| Repo
    Actions -->|OIDC federation| OIDC
    OIDC -->|AssumeRoleWithWebIdentity| PipelineRole
    PipelineRole -->|AssumeRole| MgmtRole
    MgmtRole -->|AssumeRole| MemberRole
```

- **FleetMarshal → GitHub**: GitHub PAT (or GitHub App) stored in SSM, scoped to the `fleetmarshal-policies` repo only
- **GitHub Actions → AWS**: OIDC federation (no static keys) — the pipeline assumes a per-customer IAM role
- **Pipeline → Member Accounts**: Chained role assumption through the customer's management account, reusing existing `FleetMarshal-SecurityRemediation` roles
- **GitHub Actions → FleetMarshal Callback**: Shared secret token for the webhook, validated against expected org IDs

> [!CAUTION]
> The `fleetmarshal-policies` repo credentials must **never** have access to FleetMarshal's own infrastructure, and vice versa. The platform deploy role must not be reusable for customer remediation.

---

## MVP Implementation Plan

Since this is targeting demo accounts only, we skip the dual-engine transition and build directly.

```mermaid
gantt
    title MVP Implementation
    dateFormat  YYYY-MM-DD
    
    section Phase 1 - Foundation
    Create policy repo + TF state       :p1a, 2026-03-03, 4d
    Build all 10 TF modules             :p1b, after p1a, 5d
    GitHub Actions plan/apply           :p1c, after p1a, 3d
    OIDC + IAM setup                    :p1d, after p1a, 2d
    
    section Phase 2 - Backend
    Policy Generator + Git Client       :p2a, after p1b, 4d
    Callback endpoint + audit logging   :p2b, after p2a, 2d
    
    section Phase 3 - Frontend
    Shopping Cart UX                    :p3a, after p2b, 4d
    Pipeline status + audit display     :p3b, after p3a, 3d
    
    section Phase 4 - Cutover
    End-to-end test on demo org         :p4a, after p3b, 2d
    Retire remediation.py               :p4b, after p4a, 1d
```

---

## Work Breakdown Structure (WBS)

### Phase 1: Foundation (Week 1–2)

#### 1.1 Policy Repository Setup
- [ ] Create `fleetmarshal-policies` GitHub repository
- [ ] Define repo structure (`modules/`, `organizations/`, `.github/workflows/`)
- [ ] Create Terraform S3 backend bucket + DynamoDB lock table
- [ ] Configure GitHub OIDC provider in AWS
- [ ] Create `FleetMarshal-Pipeline` IAM role with OIDC trust policy
- [ ] Set up `CODEOWNERS` file

#### 1.2 Terraform Modules (All 10 Controls)
- [ ] `modules/s3-bpa` — Account-level S3 Block Public Access
- [ ] `modules/ebs-encryption` — Regional EBS Encryption by Default
- [ ] `modules/root-lockdown` — Root User SCP
- [ ] `modules/password-policy` — IAM Password Policy
- [ ] `modules/s3-encryption` — S3 Bucket Encryption
- [ ] `modules/dynamodb-pitr` — DynamoDB Point-in-Time Recovery
- [ ] `modules/cloudtrail` — Multi-Region CloudTrail + Validation + Bucket Logging
- [ ] `modules/unauthorized-api-alarm` — CW Metric Filter + Alarm
- [ ] `organizations/demo-org/` reference implementation with all template files
- [ ] Manual end-to-end test: `terraform plan` + `terraform apply` against demo org

#### 1.3 GitHub Actions Pipelines
- [ ] `plan.yml` — PR-triggered plan with org detection + PR comment
- [ ] `apply.yml` — Merge-triggered apply with callback webhook
- [ ] `scheduled-drift.yml` — Weekly cron with drift callback
- [ ] Test: manual PR → plan → approve → apply → verify in AWS

---

### Phase 2: Backend Integration (Week 3)

#### 2.1 Policy Generator + Git Client
- [ ] `backend/policy_generator.py` — `generate_tfvars()`, `generate_main_tf()`
- [ ] `backend/git_client.py` — `commit_policy_update()`, `create_pr()`, `get_pipeline_status()`
- [ ] Store GitHub PAT in SSM Parameter Store
- [ ] Unit tests for both modules

#### 2.2 API Endpoints + Audit Logging
- [ ] `POST /policy/apply` — generates tfvars, commits, logs `policy_commit` audit event
- [ ] `GET /policy/status/{orgId}` — returns latest pipeline run status
- [ ] `POST /policy/callback` — receives GitHub webhook, logs `policy_*` audit events
- [ ] `GET /policy/history/{orgId}` — returns commit log for org config
- [ ] `POST /policy/rollback` — creates revert commit
- [ ] Add routes to `infra/catalog.json`

---

### Phase 3: Frontend (Week 4)

#### 3.1 Shopping Cart UX
- [ ] Add enable/disable toggles per control on scan details page
- [ ] Cart state management (`useState` for queued changes)
- [ ] "Review Changes" modal showing cart contents + impact summary
- [ ] "Apply Changes" button → calls `POST /policy/apply`
- [ ] Commit confirmation with link to PR

#### 3.2 Pipeline Status + Audit Display
- [ ] `PipelineStatus` component (Committed → Planning → Applying → Applied)
- [ ] Poll `GET /policy/status/{orgId}` for live status
- [ ] Render `policy_*` event types in Audit Log tab with icons + GitHub links

---

### Phase 4: Cutover (Week 5)

- [ ] End-to-end test: toggle settings in GUI → verify terraform applies in demo org
- [ ] Retire `remediation.py` imperative paths (keep as archive)
- [ ] Update documentation

---

## Risks & Mitigations

| Risk | Likelihood | Mitigation |
|---|---|---|
| Terraform state corruption | Low | S3 versioning + DynamoDB locking |
| GitHub API rate limits | Low (MVP scale) | PAT is fine for demo; GitHub App for production |
| Pipeline timeout | Low | Matrix strategy per-org; TF parallelism |
| Cross-org pipeline trigger | Low | Path-based detection + separate TF state per org |
| Drift between GUI and Git | Low | Callback webhook + weekly drift cron |

---

## Why This Is Better

| Concern | Current (Lambda) | Proposed (Pipeline) |
|---|---|---|
| **Audit trail** | CloudWatch logs only | Git commit history + DynamoDB audit table |
| **Approval workflow** | None | PR reviews, branch protection, CODEOWNERS |
| **Rollback** | Manual; no state tracking | `git revert` + pipeline re-apply |
| **Preview before apply** | Limited dry-run | Full `terraform plan` diff |
| **Scalability** | Lambda 15-min timeout | Pipeline runs per-org in parallel |
| **Extensibility** | Modify 1,014-line Python file | Add a new TF module (~40 lines) |
| **Compliance** | Self-attested | Git-signed commits, PR audit trail |
| **Scheduling** | None | Cron-based drift detection |

> [!TIP]
> Your engineer's instinct is spot-on. Every security control in `remediation.py` is: "authenticate → iterate accounts → apply setting." This is literally what Terraform does with `for_each` on a provider alias. The 1,014 lines of Python collapse into ~40 lines of HCL per module.
