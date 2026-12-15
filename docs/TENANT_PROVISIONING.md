# Tenant Provisioning Runbook

End-to-end guide for creating a new FleetMarshal tenant, from Cognito user creation through first scan.

## Prerequisites

- AWS CLI configured for the account where you deploy FleetMarshal
- All commands target the stack region (default `us-east-1`)
- Cognito User Pool ID from OpenTofu:
  ```powershell
  tofu -chdir=infra output -raw user_pool_id
  ```

## Quick Reference: Table Names

| Table | Purpose |
|---|---|
| `fleetmarshal-users-dev` | User → Tenant mapping + role |
| `fleetmarshal-tenants-dev` | Tenant metadata (`businessName`, `mbaAccountId`, `ssoStatus`, `loggingStatus`, `onboardingCompleted`) |
| `fleetmarshal-connections-dev` | AWS org connections |
| `fleetmarshal-approved-settings-dev` | Security settings catalog |
| `fleetmarshal-scan-results-dev` | Scan history |
| `fleetmarshal-invitations-dev` | Pending invites |
| `fleetmarshal-audit-trail-dev` | Audit log entries |

---

## Option A: Self-Service Sign Up (Normal Flow)

Canonical path: **sign-up → `/onboarding` → first scan**. An Admin can complete it (or skip optional steps) without this runbook. SSO and logging are stubs until SAML (§7) and SIEM (§13) ship.

1. User signs up on the site where you deployed FleetMarshal, via email or Google.
2. Cognito PostConfirmation trigger automatically:
   - Creates a Tenant with `businessName: "My Organization"`
   - Creates a User record with `role: Admin`
3. Sign-up redirects to **`/onboarding`**. Existing Admins with no connections use Dashboard → **Add your first organization** (same wizard). Additional orgs use **Connections** with the same MBA / mgmt-role / member StackSet copy.
4. Wizard (Admin only; Viewers/ReadOnly are sent to the Dashboard):
   1. **Organization** — business name + **12-digit management account (MBA) ID** (+ optional connection display name) → `PUT /tenant`
   2. **Mgmt role** — deploy `FleetMarshal-MgmtRole` in the MBA (CloudFormation quick-create; External ID; optional `EnableAdoption=true`)
   3. **Connect** — paste `FleetMarshalRole` ARN → `POST /connections`. The ARN account ID must match the MBA ID.
   4. **Member roles** — service-managed StackSet `FleetMarshal-Member-Roles` (`fleetmarshal-member-role.yaml`). The wizard warns when the org tree has more than one account (usual cause of “0 Accounts Found”). Skip is allowed for MBA-only orgs.
   5. **Optional** — SSO stub (`ssoStatus: skipped | pending`; email invites remain default) and Logging/SIEM stub (trust + deny `/aws/lambda/fleetmarshal-*`; optional `loggingRoleArn`; `loggingStatus: skipped | pending`). Neither blocks the first scan.
   6. **First scan** — `POST /scan/{connectionId}` or skip to Dashboard. Sets `onboardingCompleted` on the tenant.

**Invite-join path:** a pending invitation makes PostConfirmation attach the inviter’s tenant and the invited role (usually Viewer). Invitees must **not** run MBA onboarding.

> [!NOTE]
> If the PostConfirmation trigger fails silently, `/profile` returns 404, `role` is null, and the user sees no Admin link and no “Add Organization” form. See [Troubleshooting](#troubleshooting) below. Option B is the break-glass path.

---

## Option B: Admin CLI Provisioning

Use this when creating demo environments, test accounts, or recovering from trigger failures.

### Step 1: Create Cognito User

```powershell
$POOL_ID = "<USER_POOL_ID>"
$EMAIL = "user@example.com"
$PASSWORD = "SecurePassword123!"

# Create + auto-confirm, suppress welcome email
aws cognito-idp admin-create-user `
    --user-pool-id $POOL_ID `
    --username $EMAIL `
    --user-attributes Name=email,Value=$EMAIL Name=email_verified,Value=true `
    --message-action SUPPRESS `
    --region us-east-1

# Set permanent password
aws cognito-idp admin-set-user-password `
    --user-pool-id $POOL_ID `
    --username $EMAIL `
    --password $PASSWORD `
    --permanent `
    --region us-east-1
```

### Step 2: Create Tenant Record

Create a file `tenant.json`:
```json
{
    "tenantId": {"S": "<GENERATE-A-UUID>"},
    "businessName": {"S": "Your Organization Name"},
    "createdAt": {"N": "<UNIX-TIMESTAMP>"}
}
```

Generate values (PowerShell):
```powershell
# Generate UUID
[guid]::NewGuid().ToString()

# Current Unix timestamp
[int][double]::Parse((Get-Date -UFormat '%s'))
```

Insert:
```powershell
aws dynamodb put-item `
    --table-name fleetmarshal-tenants-dev `
    --item file://tenant.json `
    --region us-east-1
```

### Step 3: Create User Record

Create a file `user.json`:
```json
{
    "email": {"S": "user@example.com"},
    "tenantId": {"S": "<SAME-TENANT-ID-FROM-STEP-2>"},
    "role": {"S": "Admin"},
    "authProvider": {"S": "cognito"},
    "createdAt": {"N": "<SAME-TIMESTAMP>"}
}
```

Insert:
```powershell
aws dynamodb put-item `
    --table-name fleetmarshal-users-dev `
    --item file://user.json `
    --region us-east-1
```

### Step 4: Verify

```powershell
# Confirm user record exists
aws dynamodb get-item `
    --table-name fleetmarshal-users-dev `
    --key '{\"email\":{\"S\":\"user@example.com\"}}' `
    --region us-east-1
```

User can now log in on that site. They should see the Admin link, Invite Users link, and the "Add New Organization" form.

---

## Step 5: Connect an AWS Organization

For a new tenant this is the `/onboarding` wizard (Option A). Use **Connections → Add New Organization** for a second org, or when recovering a tenant that skipped the wizard. Steps 5a–5d are the same AWS work on either path.

### 5a: Create Management Account IAM Role

In the **target organization's management account**, create an IAM role called `FleetMarshalRole`:

- **Trust Policy**: Allow FleetMarshal deployment account to assume it (see [IAM_SETUP.md](IAM_SETUP.md))
- **Permissions**: `organizations:*` read access + `sts:AssumeRole`

The External ID is auto-generated in the FleetMarshal UI. Copy the trust policy from the connection form.

### 5b: Deploy Member Role StackSet

Deploy `infrastructure/fleetmarshal-member-role.yaml` as a **Service-managed StackSet** from the target org's management account:

| Parameter | Value | Description |
|---|---|---|
| `ManagementAccountId` | your 12-digit organization management account ID | Account that owns `FleetMarshalRole` |
| `ConnectedAccountId` | *(target org mgmt account ID)* | The org being connected |

**Steps:**
1. Log into the target org's management account
2. Go to **CloudFormation → StackSets → Create StackSet**
3. Upload `fleetmarshal-member-role.yaml` (or download `/templates/fleetmarshal-member-role.yaml` from the app)
4. StackSet name: `FleetMarshal-Member-Roles`
5. Select **Service-managed permissions**
6. Deploy to the Organization Root OU
7. Region: `us-east-1` (IAM roles are global); enable auto-deployment for new accounts

### 5c: Add Connection in FleetMarshal

1. Navigate to **Connections** in the FleetMarshal UI
2. Expand "Add New Organization"
3. Enter the org name, copy/paste the External ID into the target role's trust policy
4. Enter the Management Account Role ARN
5. Click **Connect & Validate**

### 5d: Run First Scan

Navigate to **Dashboard** → click **Scan Now** on the new connection. Verify the compliance score populates.

---

## Troubleshooting

### "Add Organization" form and Admin link missing

**Cause**: No user record in `fleetmarshal-users-dev`, so `/profile` returns 404 and `role` is null in the frontend.

**Fix**: Create the user and tenant records manually per Steps 2–3 above, then refresh.

### PostConfirmation trigger not firing

**Cause**: The Lambda trigger may not be attached to the Cognito User Pool, or it errored during execution.

**Diagnosis**:
```powershell
# Check trigger is attached
aws cognito-idp describe-user-pool `
    --user-pool-id $POOL_ID `
    --query "UserPool.LambdaConfig.PostConfirmation" `
    --region us-east-1

# Check CloudWatch logs for errors (JSON structured lines when using common.logger)
aws logs filter-log-events `
    --log-group-name "/aws/lambda/fleetmarshal-dev-postConfirmation" `
    --start-time (Get-Date).AddHours(-1).ToUnixTimeMilliseconds() `
    --region us-east-1
```

Log groups retain **30 days** (`log_retention_days` in `infra`). The GitHub deploy role needs `logs:PutRetentionPolicy` and `logs:DeleteRetentionPolicy` (`docs/github-oidc-deploy-role-policy.json`). Critical workers (`scanWorker`, `remediateWorker`, `billingWebhook`) have CloudWatch Errors alarms and no SNS action.

CloudWatch Logs Insights (scan failures):

```
fields @timestamp, level, message, connectionId, tenantId
| filter @logStream like /scanWorker/
| filter level = "ERROR"
| sort @timestamp desc
```

### Connection shows "0 Accounts Found"

- Verify the management account role ARN and External ID are correct
- Verify the `FleetMarshal-SecurityRemediation` role exists in member accounts (StackSet deployed successfully)
- Check CloudWatch logs for `fleetmarshal-dev-scanWorker`

### Changing Tenant Name

From the **Admin** page in the UI, or via CLI:
```powershell
aws dynamodb update-item `
    --table-name fleetmarshal-tenants-dev `
    --key '{\"tenantId\":{\"S\":\"<TENANT-ID>\"}}' `
    --update-expression "SET businessName = :n" `
    --expression-attribute-values '{\":n\":{\"S\":\"New Name\"}}' `
    --region us-east-1
```
