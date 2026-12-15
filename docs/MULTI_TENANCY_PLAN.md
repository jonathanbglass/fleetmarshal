# FleetMarshal Multi-Tenancy Architecture Plan

This document outlines the strategy for transforming FleetMarshal into a multi-tenant SaaS application.

## 1. Tenancy Model: Pool Model
We will adopt a **Pool Model** (Shared Resources) where all tenants share the same infrastructure (Lambda functions, DynamoDB tables, S3 buckets). This is the most cost-effective and scalable approach for serverless architectures.

### Advantages:
- **Cost Efficiency**: No idle resources; pay only for usage.
- **Operational Simplicity**: Single deployment pipeline; no need to provision infrastructure per tenant.
- **Scalability**: AWS managed services handle scaling automatically.

## 2. Data Isolation
Strict logical isolation will be improved at the database and object storage layers.

### DynamoDB
- **Partition Key Strategy**: All tables will use `tenantId` as the Partition Key (PK).
- **Sort Key Strategy**: The Sort Key (SK) will identify the entity (e.g., `CONNECTION#<id>`, `SCAN#<id>`).
- **Access Control**: Application logic must enforce that every DB query includes the authenticated user's `tenantId`.

**Schema Changes:**
```diff
- ConnectionTable (pk: id)
+ ConnectionTable (pk: tenantId, sk: connectionId)

- ScanResultsTable (pk: connectionId, sk: scanId)  <-- Needs updates to include tenant context
+ ScanResultsTable (pk: tenantId, sk: scanId, gsi1pk: connectionId)
```

### S3 Storage
- Shared buckets with prefix-based isolation.
- Structure: `s3://fleetmarshal-data/<tenantId>/<resource>/`

## 3. Authentication & Authorization
We will migrate from basic IAM/API keys to **Amazon Cognito User Pools**.

### Cognito Configuration
- **User Pool**: ONE shared User Pool for all tenants.
- **Custom Attributes**: `tenantId` (immutable) and `role` (Admin, ReadOnly) added to user profiles.
- **App Clients**: Web frontend client.

### API Gateway Integration
- Replace current logical authorization with a **Cognito Authorizer**.
- The Lambda functions will receive the `tenantId` from the Cognito JWT token claims passed in the request context.

## 4. Onboarding & Provisioning
A new "Admin" service will handle tenant creation.

1.  **Sign Up**: User registers via Cognito.
2.  **Post-Confirmation Trigger**: A Lambda function fires on successful registration to:
    -   Generate a unique `tenantId`.
    -   Save user metadata to a `Tenants` table.
    -   Initialize default settings for the tenant.

## 5. Implementation Roadmap

### Phase A: Authentication Migration
1. Set up Cognito User Pool.
2. Create `Tenants` DynamoDB table.
3. Update Frontend to use Amazon Cognito Identity SDK (or Amplify Auth) for login.

### Phase B: Backend Refactoring
1. Update the Lambda environment in `infra/` to inject `tenantId` from authorizer context.
2. Refactor all Lambda functions (`get_connections`, `create_connection`, etc.) to require and use `tenantId` in all DB operations.
3. Migrate existing single-tenant data (Admin script to assign a default `tenantId` to existing records).
