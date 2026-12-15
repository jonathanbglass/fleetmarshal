# FleetMarshal IAM Setup Guide

To allow FleetMarshal to scan and remediate issues in your AWS Organization, you must create an IAM Role in the target account (or the Organization Management Account).

## Security Best Practice: External ID
FleetMarshal generates a unique **External ID** for each connection. You **MUST** include this ID in your IAM Role's Trust Policy. This prevents "Confused Deputy" attacks by ensuring that only this specific FleetMarshal installation can assume the role.

## Step 1: Create the IAM Role

1.  Log in to the AWS Console of the account you wish to connect.
2.  Navigate to **IAM** > **Roles** > **Create role**.
3.  Select **Custom trust policy**.
4.  Paste the following JSON, replacing `YOUR_FLEETMARSHAL_ACCOUNT_ID` with the AWS Account ID where FleetMarshal is deployed, and `GENERATED_EXTERNAL_ID` with the ID shown in the FleetMarshal UI.

### Trust Policy
```json
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Principal": {
                "AWS": "arn:aws:iam::YOUR_FLEETMARSHAL_ACCOUNT_ID:root"
            },
            "Action": "sts:AssumeRole",
            "Condition": {
                "StringEquals": {
                    "sts:ExternalId": "GENERATED_EXTERNAL_ID"
                }
            }
        }
    ]
}
```

## Step 2: Attach Permissions

Attach the following permissions to the role to allow scanning and remediation.

### Permissions Policy
```json
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Action": [
                "organizations:DescribeOrganization",
                "organizations:ListAccounts",
                "organizations:ListAccountsForParent",
                "organizations:ListRoots",
                "organizations:ListPolicies",
                "organizations:ListPoliciesForTarget",
                "organizations:DescribePolicy",
                "organizations:AttachPolicy",
                "controltower:ListEnabledControls",
                "controltower:EnableControl"
            ],
            "Resource": "*"
        }
    ]
}
```

## Step 3: Complete Setup
1.  Complete the creation wizard.
2.  Copy the **Role ARN** (e.g., `arn:aws:iam::123456789012:role/FleetMarshalRole`).
3.  Return to the FleetMarshal UI (`/onboarding` or Connections) and enter the Role ARN to complete the connection.

## Step 4: Member-account StackSet (required for multi-account orgs)

The management role can list the org, but scans **assume `FleetMarshal-SecurityRemediation` in each member**. Skipping this is the usual cause of **“0 Accounts Found”**.

Deploy `infrastructure/fleetmarshal-member-role.yaml` (same file as `/templates/fleetmarshal-member-role.yaml` in the app) as a **service-managed StackSet** from the MBA:

| Parameter | Value |
|---|---|
| StackSet name | `FleetMarshal-Member-Roles` |
| `ManagementAccountId` | your 12-digit organization management account ID |
| `ConnectedAccountId` | The customer’s 12-digit MBA ID |
| Permissions | Service-managed |
| Target | Organization root |
| Region | `us-east-1` (IAM roles are global) |
| Auto-deployment | On (new accounts get the role) |

Enable trusted access for CloudFormation StackSets on the organization if AWS asks. The in-app wizard and Connections form use this same checklist.
