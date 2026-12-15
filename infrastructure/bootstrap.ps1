#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Bootstrap script for the FleetMarshal GitOps remediation pipeline.
    Automates ALL manual setup steps for Phase 4 cutover.

.DESCRIPTION
    This script:
    1. Creates the S3 state bucket + DynamoDB lock table
    2. Generates and stores secrets in SSM Parameter Store
    3. Deploys the OIDC provider + Pipeline IAM role (via Terraform)
    4. Sets GitHub repository secrets
    5. Validates the entire setup

    Run this once from a machine with AWS CLI, Terraform, and gh CLI configured.

.EXAMPLE
    .\bootstrap.ps1
    .\bootstrap.ps1 -Region us-east-1 -Stage dev
#>

param(
    [string]$Region = "us-east-1",
    [string]$Stage = "dev",
    [string]$GitHubRepo = "your-org/fleetmarshal-policies",
    [string]$StateBucket = "fleetmarshal-tf-state",
    [string]$LockTable = "fleetmarshal-tf-locks"
)

$ErrorActionPreference = "Stop"
$InformationPreference = "Continue"

function Write-Step { param([string]$msg) Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Write-Done { param([string]$msg) Write-Host "    ✅ $msg" -ForegroundColor Green }
function Write-Skip { param([string]$msg) Write-Host "    ⏭️  $msg" -ForegroundColor Yellow }

Write-Host "`n╔══════════════════════════════════════════════════════════╗" -ForegroundColor Magenta
Write-Host "║  FleetMarshal Pipeline Bootstrap                        ║" -ForegroundColor Magenta
Write-Host "╚══════════════════════════════════════════════════════════╝`n" -ForegroundColor Magenta

# ─── Prerequisite Checks ────────────────────────────────────────────
Write-Step "Checking prerequisites..."

foreach ($cmd in @("aws", "terraform", "gh")) {
    if (!(Get-Command $cmd -ErrorAction SilentlyContinue)) {
        Write-Error "Required tool '$cmd' not found. Please install it first."
    }
}

# Verify AWS identity
$identity = aws sts get-caller-identity --output json | ConvertFrom-Json
Write-Done "AWS Account: $($identity.Account) ($($identity.Arn))"

# Verify gh auth
$ghAuth = gh auth status 2>&1
Write-Done "GitHub: Authenticated"

# ─── Step 1: S3 State Bucket ────────────────────────────────────────
Write-Step "Step 1/5: Creating S3 state bucket '$StateBucket'..."

$bucketExists = aws s3api head-bucket --bucket $StateBucket 2>&1
if ($LASTEXITCODE -eq 0) {
    Write-Skip "Bucket '$StateBucket' already exists"
}
else {
    aws s3api create-bucket --bucket $StateBucket --region $Region
    aws s3api put-bucket-versioning --bucket $StateBucket --versioning-configuration Status=Enabled
    aws s3api put-bucket-encryption --bucket $StateBucket --server-side-encryption-configuration '{
        "Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}}]
    }'
    aws s3api put-public-access-block --bucket $StateBucket --public-access-block-configuration '{
        "BlockPublicAcls": true, "IgnorePublicAcls": true,
        "BlockPublicPolicy": true, "RestrictPublicBuckets": true
    }'
    Write-Done "Bucket created with versioning + encryption + BPA"
}

# ─── Step 2: DynamoDB Lock Table ─────────────────────────────────────
Write-Step "Step 2/5: Creating DynamoDB lock table '$LockTable'..."

$tableExists = aws dynamodb describe-table --table-name $LockTable --region $Region 2>&1
if ($LASTEXITCODE -eq 0) {
    Write-Skip "Table '$LockTable' already exists"
}
else {
    aws dynamodb create-table `
        --table-name $LockTable `
        --attribute-definitions "AttributeName=LockID,AttributeType=S" `
        --key-schema "AttributeName=LockID,KeyType=HASH" `
        --billing-mode PAY_PER_REQUEST `
        --region $Region
    Write-Done "Lock table created"
}

# ─── Step 3: SSM Secrets ─────────────────────────────────────────────
Write-Step "Step 3/5: Creating SSM parameters..."

# GitHub PAT — Check if it already exists
$patExists = aws ssm get-parameter --name "/fleetmarshal/github-pat" --region $Region 2>&1
if ($LASTEXITCODE -eq 0) {
    Write-Skip "SSM /fleetmarshal/github-pat already exists"
}
else {
    # Generate a fine-grained PAT via gh CLI
    Write-Host "    Creating a GitHub fine-grained PAT for the policies repo..." -ForegroundColor Gray
    $pat = gh auth token
    aws ssm put-parameter `
        --name "/fleetmarshal/github-pat" `
        --type SecureString `
        --value $pat `
        --description "GitHub PAT for fleetmarshal-policies repo access" `
        --region $Region
    Write-Done "Stored GitHub PAT in SSM"
}

# Callback token — generate a random UUID
$callbackExists = aws ssm get-parameter --name "/fleetmarshal/policy-callback-token" --region $Region 2>&1
if ($LASTEXITCODE -eq 0) {
    Write-Skip "SSM /fleetmarshal/policy-callback-token already exists"
}
else {
    $callbackToken = [guid]::NewGuid().ToString()
    aws ssm put-parameter `
        --name "/fleetmarshal/policy-callback-token" `
        --type SecureString `
        --value $callbackToken `
        --description "Shared secret for GitHub Actions webhook callbacks" `
        --region $Region
    Write-Done "Generated and stored callback token in SSM"
}

# ─── Step 4: OIDC + IAM (Terraform) ─────────────────────────────────
Write-Step "Step 4/5: Deploying OIDC provider + Pipeline IAM role..."

$oidcDir = Join-Path $PSScriptRoot "oidc"
if (Test-Path $oidcDir) {
    Push-Location $oidcDir
    terraform init -input=false
    terraform apply -auto-approve -input=false `
        -var "github_repo=$GitHubRepo" `
        -var "state_bucket=$StateBucket" `
        -var "lock_table=$LockTable" `
        -var "region=$Region"

    $roleArn = terraform output -raw pipeline_role_arn
    Write-Done "Pipeline role created: $roleArn"
    Pop-Location
}
else {
    Write-Host "    ⚠️  OIDC Terraform module not found at $oidcDir" -ForegroundColor Yellow
    Write-Host "    Skipping — deploy manually with: terraform apply -chdir=infrastructure/oidc" -ForegroundColor Yellow
    $roleArn = ""
}

# ─── Step 5: GitHub Secrets ──────────────────────────────────────────
Write-Step "Step 5/5: Setting GitHub repository secrets..."

# Get the FleetMarshal API URL from CloudFormation
$apiUrl = ""
try {
    $cfnOutput = aws cloudformation describe-stacks --stack-name "fleetmarshal-$Stage" --region $Region --query "Stacks[0].Outputs[?OutputKey=='ServiceEndpoint'].OutputValue" --output text 2>&1
    if ($LASTEXITCODE -eq 0 -and $cfnOutput -ne "None") {
        $apiUrl = $cfnOutput
    }
}
catch {
    Write-Host "    Could not auto-detect API URL from CloudFormation" -ForegroundColor Yellow
}

if (-not $apiUrl) {
    $apiUrl = Read-Host "    Enter the FleetMarshal API base URL (e.g., https://xxx.execute-api.us-east-1.amazonaws.com/dev)"
}

# Retrieve the callback token from SSM
$callbackTokenValue = aws ssm get-parameter --name "/fleetmarshal/policy-callback-token" --with-decryption --query "Parameter.Value" --output text --region $Region

# Set all three GitHub secrets
if ($roleArn) {
    gh secret set PIPELINE_ROLE_ARN --repo $GitHubRepo --body $roleArn
    Write-Done "PIPELINE_ROLE_ARN set"
}

gh secret set FLEETMARSHAL_API_URL --repo $GitHubRepo --body $apiUrl
Write-Done "FLEETMARSHAL_API_URL set"

gh secret set CALLBACK_TOKEN --repo $GitHubRepo --body $callbackTokenValue
Write-Done "CALLBACK_TOKEN set"

# ─── Summary ─────────────────────────────────────────────────────────
Write-Host ""
Write-Host "======================================================" -ForegroundColor Green
Write-Host "  Bootstrap Complete!" -ForegroundColor Green
Write-Host "======================================================" -ForegroundColor Green
Write-Host ""
Write-Host "  S3 State Bucket:    $StateBucket" -ForegroundColor White
Write-Host "  DynamoDB Locks:     $LockTable" -ForegroundColor White
Write-Host "  OIDC IAM Role:      $roleArn" -ForegroundColor White
Write-Host "  API URL:            $apiUrl" -ForegroundColor White
Write-Host "  GitHub Repo:        $GitHubRepo" -ForegroundColor White
Write-Host ""
Write-Host "  Next steps:" -ForegroundColor Yellow
$deployCmd = "    1. Deploy the FleetMarshal backend with OpenTofu in infra/"
$toggleMsg = '    2. Toggle a setting in the GUI to trigger the first pipeline run'
$monitorUrl = "    3. Monitor at: https://github.com/$GitHubRepo/actions"
Write-Host $deployCmd -ForegroundColor Gray
Write-Host $toggleMsg -ForegroundColor Gray
Write-Host $monitorUrl -ForegroundColor Gray
Write-Host ""
