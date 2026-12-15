# User Management Guide

## Overview
FleetMarshal uses a hybrid approach for user management:
1.  **Authentication**: Handled by **AWS Cognito**. All users must exist in the User Pool.
2.  **Authorization & Profile**: Handled by **DynamoDB** (`UsersTable`). This links users to a `tenantId` and a `role`.

## create a User

### Option 1: Self-Service Sign Up
Users can sign up via the Frontend Login page ("Create Account"). 
- **Effect**: Creates a Cognito user (Unconfirmed) and triggers an email verification code (if SES is configured).
- **Post-Confirmation**: Once confirmed, a Lambda trigger runs to:
    1. Create a new Organization (Tenant) for them.
    2. Add them to `UsersTable` with `role: Admin`.
    3. Link them to the new Tenant.

### Option 2: Admin Creation (CLI)
To manually provision a user (bypassing email verification for testing):

```bash
# 1. Create User
aws cognito-idp admin-create-user \
    --user-pool-id <YOUR_USER_POOL_ID> \
    --username newuser@example.com \
    --user-attributes Name=email,Value=newuser@example.com \
    --message-action SUPPRESS \
    --region us-east-1

# 2. Set Permanent Password
aws cognito-idp admin-set-user-password \
    --user-pool-id <YOUR_USER_POOL_ID> \
    --username newuser@example.com \
    --password "Password123!" \
    --permanent \
    --region us-east-1
```

*Note: For the DynamoDB record to be created, you must currently manually invoke the `postConfirmation` lambda or add the record yourself if bypassing the normal sign-up flow.*

## Managing Roles

Roles (`Admin`, `Member`, `ReadOnly`) are stored in the **DynamoDB UsersTable**. 

### Viewing Current Role
```bash
aws dynamodb get-item \
    --table-name fleetmarshal-users-dev \
    --key '{"email": {"S": "user@example.com"}}' \
    --region us-east-1
```

### Changing a User's Role
To change a user (e.g., to `ReadOnly`):

```bash
aws dynamodb update-item \
    --table-name fleetmarshal-users-dev \
    --key '{"email": {"S": "user@example.com"}}' \
    --update-expression "SET #r = :r" \
    --expression-attribute-names '{"#r": "role"}' \
    --expression-attribute-values '{":r": {"S": "ReadOnly"}}' \
    --region us-east-1
```

**Available Roles**:
- `Admin`: Full access (Create/Delete Connections, Run Scans, Fix Issues).
- `Member`: View Dashboard & Details. Cannot Manage Connections.
- `ReadOnly`: View Dashboard only.

## Delete a User

Removing a user requires deleting from **both** DynamoDB and Cognito.

### Step 1: Delete from DynamoDB
```bash
aws dynamodb delete-item \
    --table-name fleetmarshal-users-dev \
    --key '{"email": {"S": "user@example.com"}}' \
    --region us-east-1
```

### Step 2: Find and Delete from Cognito

For **email/password users**, the Cognito username is their email. For **federated (Google) users**, the username is `Google_<id>`. Look it up first:

```bash
# Find the user (search by email prefix)
aws cognito-idp list-users \
    --user-pool-id <YOUR_USER_POOL_ID> \
    --filter 'email ^= "user"' \
    --region us-east-1
```

Then delete using the `Username` from the output:

```bash
aws cognito-idp admin-delete-user \
    --user-pool-id <YOUR_USER_POOL_ID> \
    --username <USERNAME_FROM_ABOVE> \
    --region us-east-1
```

> **Note**: If the user had an orphan tenant (created via self-service), you may also want to clean up the `fleetmarshal-tenants-dev` table entry.

## Troubleshooting

**"User does not exist" upon Login**
- Ensure the user is in Cognito (`CONFIRMED` status).
- Ensure the user has a record in `UsersTable`. If missing, the app cannot resolve their role/tenant and may behave unexpectedly or default to no access.

**"Add Organization" button missing**
- The user likely has `role: ReadOnly` or `Member`. Update to `Admin` in DynamoDB.
