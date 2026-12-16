# Deploying FleetMarshal Member Roles via StackSets

To ensure FleetMarshal can scan and remediate issues in all current and future accounts, we use **AWS CloudFormation StackSets** with **Service-Managed Permissions**.

## Prerequisites
1.  **AWS Organizations** must be enabled.
2.  **Trusted Access** for CloudFormation StackSets must be enabled in the Organizations console.
3.  You must be logged into the **Management Account** or a **Delegated Administrator** account for StackSets.

## Steps to Deploy

1.  **Login** to your AWS Management Account.
2.  Navigate to **CloudFormation** -> **StackSets**.
3.  Click **Create StackSet**.
4.  **Choose a template**:
    - Select "Upload a template file".
    - Upload `infrastructure/fleetmarshal-member-role.yaml` from this repository.
    - Click **Next**.
5.  **Specify StackSet details**:
    - **StackSet name**: `FleetMarshal-Member-Roles`
    - **Parameters**: 
        - `ManagementAccountId`: Enter the 12-digit Account ID of the account where FleetMarshal Backend is running (usually this same Management Account).
    - Click **Next**.
6.  **Configure StackOptions**:
    - **Permissions**: Select **Service-managed permissions**. This is critical for auto-deployment to new accounts.
    - Click **Next**.
7.  **Set deployment options**:
    - **Deployment targets**: Select **Deploy to organization** (or specific OUs if preferred).
    - **Auto-deployment**: Enabled (default). **This ensures new accounts satisfy User Request #1**.
    - **Regions**: Select **US East (N. Virginia)** (us-east-1). IAM Roles are global, so you only need to deploy to one region.
8.  **Review** and **Submit**.

## Verification
- Once the StackSet operation completes (Status: SUCCEEDED), every account in your Organization will have the `FleetMarshal-SecurityRemediation` role. That is the role FleetMarshal assumes in member accounts.
- Newly created accounts will automatically receive this role within minutes of creation.


## Deploying Security Baseline

The Security Baseline template supports **two deployment modes** via the `ControlTowerManaged` parameter:

### Controls by Mode

| # | Control | Setting ID | Standard Org | Control Tower |
|---|---------|------------|:---:|:---:|
| 1 | S3 Block Public Access | storage-1 | ✅ | ⏭️ Skipped (CT SCP) |
| 2 | EBS Encryption by Default | storage-3 | ✅ | ✅ |
| 3 | IAM Password Policy | iam-5 | ✅ | ✅ |
| 4 | CloudTrail (multi-region + validation) | logging-1, logging-2 | ✅ | ⏭️ Skipped (CT org trail) |
| 5 | Unauthorized API Alarm | monitor-1 | ✅ | ⚠️ SNS + Alarm only* |
| 6 | Root User Monitoring | iam-1 | ✅ | ⏭️ Skipped (CT guardrails) |
| 7 | Access Key Rotation | iam-3 | ✅ | ⏭️ Skipped (CT guardrails) |

*\*For Control Tower orgs, the metric filter is skipped because it depends on the CloudTrail log group. You should manually create a metric filter against your CT log group (typically `aws-controltower/CloudTrailLogs`).*

### One-Click Deployment (Single Account)

Use the buttons on the Compliance Results tab in the FleetMarshal console, or navigate directly:

Replace `example.com` with the HTTPS origin that serves `frontend/public/templates/security-baseline.yaml` (the SPA publishes it at `/templates/security-baseline.yaml`).

**Standard Org (all 7 controls):**
```
https://console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/quickcreate
  ?templateURL=https://example.com/templates/security-baseline.yaml
  &stackName=FleetMarshal-SecurityBaseline
  &param-ControlTowerManaged=false
```

**Control Tower Org (3 controls, skips CT-managed):**
```
https://console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/quickcreate
  ?templateURL=https://example.com/templates/security-baseline.yaml
  &stackName=FleetMarshal-SecurityBaseline
  &param-ControlTowerManaged=true
```

### StackSet Deployment (Organization-Wide)

1.  **Create StackSet** in **CloudFormation**.
2.  **Upload template**: `infrastructure/security-baseline.yaml`.
3.  **StackSet name**: `FleetMarshal-SecurityBaseline`
4.  **Parameters**: Set `ControlTowerManaged` to `true` or `false` as appropriate.
5.  **Permissions**: Service-managed permissions.
6.  **Deployment targets**: Deploy to organization.
7.  **Regions**: Select **US East (N. Virginia)** (us-east-1) and **ALL other active regions**.

### What Gets Created

**Standard Org** (all resources):
- **S3 Bucket**: `fleetmarshal-cloudtrail-{AccountId}` — CloudTrail logs, 365-day retention
- **CloudTrail Trail**: `FleetMarshal-SecurityTrail` — multi-region, log validation enabled
- **CloudWatch Log Group**: `/fleetmarshal/cloudtrail` — 90-day retention
- **SNS Topic**: `FleetMarshal-UnauthorizedAPICalls` — subscribe to receive alerts
- **CloudWatch Alarm**: `FleetMarshal-UnauthorizedAPICalls` — fires on unauthorized API calls
- **Config Rules**: `root-account-mfa-enabled`, `iam-root-access-key-check`, `access-keys-rotated`
- **IAM Roles**: `FleetMarshal-EBSEncryption-Execution`, `FleetMarshal-CloudTrailToCloudWatch`
- **Password Policy**: 14-char minimum, uppercase + lowercase + numbers + symbols, 90-day rotation

**Control Tower Org** (subset):
- **SNS Topic**: `FleetMarshal-UnauthorizedAPICalls`
- **CloudWatch Alarm**: `FleetMarshal-UnauthorizedAPICalls`
- **IAM Role**: `FleetMarshal-EBSEncryption-Execution`
- **Password Policy**: Same as above
- **EBS Encryption**: Enabled via Custom Resource Lambda
