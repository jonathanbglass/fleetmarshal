# Project Installation and Deployment Guide

This repository contains a Python Lambda backend and a React frontend (Vite). Infrastructure is OpenTofu under `infra/`.

## Prerequisites

Ensure you have the following installed:

*   **Node.js**: (v24 LTS recommended) [Download](https://nodejs.org/)
*   **Python**: (v3.11 or newer; Lambda runtime is 3.11) [Download](https://www.python.org/downloads/)
*   **AWS CLI**: Configured with appropriate credentials. [Install Guide](https://docs.aws.amazon.com/cli/latest/userguide/getting-started-install.html)
*   **OpenTofu**: version in `infra/.opentofu-version`. [Install Guide](https://opentofu.org/docs/intro/install/)

## 1. Backend Setup (AWS Lambda + DynamoDB)

### Installation

1.  Navigate to the backend directory:
    ```bash
    cd backend
    ```

2.  Install the packaging scripts (there is no Serverless Framework dependency):
    ```bash
    npm install
    ```

3.  (Optional) Create a virtual environment for local Python development:
    ```bash
    python -m venv venv
    source venv/bin/activate  # On Windows: venv\Scripts\activate
    pip install -r requirements.txt
    ```

4.  Run the local API (sets `IS_OFFLINE` and listens on port 3000):
    ```bash
    python3 local_api.py
    ```

### Deployment

Package the Lambda zip, then apply OpenTofu. Full steps, state bucket bootstrap, and required SSM parameters are in [infra/README.md](infra/README.md).

```bash
npm run package
cd ../infra
tofu init -input=false -backend-config=backend.hcl
tofu apply
```

**Important output**: use these OpenTofu outputs for the frontend:
*   `service_endpoint`: API Gateway base URL.
*   `user_pool_id`: Cognito user pool id.
*   `user_pool_client_id`: app client id.
*   `cognito_domain`: hosted UI hostname.

## 2. Frontend Setup (React + Vite)

### Installation

1.  Navigate to the frontend directory:
    ```bash
    cd frontend
    ```

2.  Install dependencies:
    ```bash
    npm install
    ```

### Configuration

Create a `.env` file in the `frontend` root (copy from `.env.example` if available) or set the environment variables directly. You will need to plug in the values from the backend deployment.

```env
VITE_API_URL=https://your-api-gateway-url
VITE_COGNITO_USER_POOL_ID=your-user-pool-id
VITE_COGNITO_CLIENT_ID=your-client-id
```
*(Note: Adjust variable names based on `src/config.js` or wherever env vars are consumed).*

### Local Development

Start the development server:

```bash
npm run dev
```

### Production Build

To build the application for production:

```bash
npm run build
```

This will create a `dist` folder containing the static assets.

## 3. Install into an account you own

See [installer/README.md](installer/README.md). The CloudFormation template creates the GitHub OIDC deploy role, the state bucket, and a temporary installer role. Handoff sets `BILLING_ENABLED=false`. Disconnect deletes that role and writes a signed report.

## 4. Deployment to AWS

### Backend
`tofu apply` in `infra/` creates Lambdas, API Gateway, DynamoDB, Cognito, and the SPA bucket and CloudFront distribution.

### AWS Organization Setup (Cross-Account Roles)

To allow FleetMarshal to scan all accounts in your AWS Organization, you must deploy a cross-account IAM role to every member account. The easiest way to do this is using **AWS CloudFormation StackSets**.

1.  **Log in to your Management Account** (or Delegated Admin account).
2.  Go to **CloudFormation** > **StackSets** > **Create StackSet**.
3.  **Permissions**: Service-managed permissions (allows automatic deployment to new accounts).
4.  **Template**: Create a file named `fleetmarshal-role.yaml` with the following content:
    ```yaml
    AWSTemplateFormatVersion: '2010-09-09'
    Description: Cross-account role for FleetMarshal security audits.
    Resources:
      FleetMarshalRole:
        Type: AWS::IAM::Role
        Properties:
          RoleName: FleetMarshal-SecurityAudit
          AssumeRolePolicyDocument:
            Version: '2012-10-17'
            Statement:
              - Effect: Allow
                Principal:
                  AWS: arn:aws:iam::<YOUR_DEPLOYMENT_ACCOUNT_ID>:root
                Action: sts:AssumeRole
          ManagedPolicyArns:
            - arn:aws:iam::aws:policy/SecurityAudit
            - arn:aws:iam::aws:policy/job-function/ViewOnlyAccess
          Policies:
            - PolicyName: FleetMarshalRemediation
              PolicyDocument:
                Version: '2012-10-17'
                Statement:
                  - Effect: Allow
                    Action:
                      - s3:PutBucketPublicAccessBlock
                      - s3:PutAccountPublicAccessBlock
                      - organizations:ListAccounts
                      - organizations:ListRoots
                      - organizations:ListPolicies
                      - organizations:CreatePolicy
                      - organizations:AttachPolicy
                      - organizations:EnablePolicyType
                    Resource: "*"
    ```
    *Replace `<YOUR_DEPLOYMENT_ACCOUNT_ID>` with the account ID where FleetMarshal backend is deployed.*
5.  **Target Options**: Deploy to Organization > Select "Deploy to organization" (root).
6.  **Regions**: Select `us-east-1` (IAM roles are global, but StackSets requires a region).
7.  **Submit**. AWS will now deploy this role to every existing and future account in your organization.

### Custom domain, email, and WAF

OpenTofu can create the public zone, the us-east-1 certificate, the SES domain, and the web ACLs. The variables and the GitHub Actions names are in [infra/README.md](infra/README.md). Leave them unset to keep the default CloudFront hostname, the execute-api URL, and no web ACL.

Two steps stay outside OpenTofu:

1. If `domain_name` creates the zone, set the registrar's name servers to the `route53_name_servers` output. An existing `route53_zone_id` is already delegated.
2. Request SES production access in the SES console for the deploy region. OpenTofu cannot submit that request. Until it is approved, SES delivers only to verified identities.

`enable_ses_domain` publishes the domain identity. Cognito's sender ARN is that domain (`identity/example.com`) when `ses_from_email` is an address at the domain. The functions send with `sender_email` as the From address, which the domain identity covers.

### Control Tower landing zone

`infrastructure/landing-zone` is a separate OpenTofu root with its own state. It is not applied by the app deploy workflows. From the management account it creates the organization, the security OU, the log archive and audit accounts, the Control Tower IAM roles, and the landing zone. That apply takes about an hour.

Before you run it: the management account exists, root MFA and a payment method are in place, a state bucket is bootstrapped (`infra/bootstrap` is enough; use state key `fleetmarshal/landing-zone/terraform.tfstate`), and IAM Identity Center is enabled in the home region when the manifest turns access management on. Details, including optional controls, Account Factory accounts, and the member-role stack set, are in [infrastructure/landing-zone/README.md](infrastructure/landing-zone/README.md).

### Frontend
The contents of the `dist` folder can be deployed to an S3 bucket configured for static website hosting, potentially served via CloudFront for HTTPS.

Example using AWS CLI (assuming you have a bucket):
```bash
aws s3 sync dist/ s3://your-website-bucket-name
```
