"""
Deploy CloudFront Edge Functions for FleetMarshal

This script:
1. Deploys the CloudFormation stack with both CloudFront Functions
2. Retrieves the function ARNs from stack outputs
3. Updates the CloudFront distribution to:
   - Associate SPA Router on viewer-request
   - Associate Security Headers on viewer-response
   - Remove legacy Custom Error Responses (SPA Router replaces them)
   - Enable Compress (gzip/brotli — was previously disabled)
   - Enforce HTTPS-only viewer protocol

Usage:
    python infrastructure/deploy_edge_functions.py
"""

import boto3
import json
import os
import time
import sys

STACK_NAME = "fleetmarshal-edge-functions"
TEMPLATE_FILE = "infrastructure/cloudfront-edge-functions.yaml"
DISTRIBUTION_ID = os.environ.get("CLOUDFRONT_DISTRIBUTION_ID", "")
REGION = "us-east-1"


def deploy_stack(cf_client):
    """Deploy or update the CloudFormation stack."""
    with open(TEMPLATE_FILE, "r") as f:
        template_body = f.read()

    # Check if stack exists
    try:
        cf_client.describe_stacks(StackName=STACK_NAME)
        stack_exists = True
    except cf_client.exceptions.ClientError:
        stack_exists = False

    if stack_exists:
        print(f"Updating existing stack: {STACK_NAME}")
        try:
            cf_client.update_stack(
                StackName=STACK_NAME,
                TemplateBody=template_body,
            )
        except cf_client.exceptions.ClientError as e:
            if "No updates are to be performed" in str(e):
                print("No stack changes detected.")
                return
            raise
    else:
        print(f"Creating new stack: {STACK_NAME}")
        cf_client.create_stack(
            StackName=STACK_NAME,
            TemplateBody=template_body,
        )

    # Wait for stack operation to complete
    print("Waiting for stack operation to complete...")
    waiter_name = "stack_update_complete" if stack_exists else "stack_create_complete"
    waiter = cf_client.get_waiter(waiter_name)
    waiter.wait(StackName=STACK_NAME, WaiterConfig={"Delay": 5, "MaxAttempts": 60})
    print("Stack operation complete.")


def get_stack_outputs(cf_client):
    """Retrieve function ARNs from stack outputs."""
    response = cf_client.describe_stacks(StackName=STACK_NAME)
    outputs = response["Stacks"][0]["Outputs"]
    result = {}
    for output in outputs:
        result[output["OutputKey"]] = output["OutputValue"]
    return result


def update_distribution(cloudfront_client, spa_router_arn, security_headers_arn):
    """Update CloudFront distribution with function associations."""
    print(f"\nUpdating CloudFront distribution: {DISTRIBUTION_ID}")

    # Get current config
    response = cloudfront_client.get_distribution_config(Id=DISTRIBUTION_ID)
    config = response["DistributionConfig"]
    etag = response["ETag"]

    # Add CloudFront Function associations to the default cache behavior
    config["DefaultCacheBehavior"]["FunctionAssociations"] = {
        "Quantity": 2,
        "Items": [
            {
                "FunctionARN": spa_router_arn,
                "EventType": "viewer-request",
            },
            {
                "FunctionARN": security_headers_arn,
                "EventType": "viewer-response",
            },
        ],
    }

    # Remove legacy Custom Error Responses — SPA Router handles this now
    config["CustomErrorResponses"] = {"Quantity": 0}

    # Enable compression (was previously disabled)
    config["DefaultCacheBehavior"]["Compress"] = True

    # Enforce HTTPS-only (was previously allow-all)
    config["DefaultCacheBehavior"]["ViewerProtocolPolicy"] = "redirect-to-https"

    # Apply the update
    cloudfront_client.update_distribution(
        Id=DISTRIBUTION_ID,
        DistributionConfig=config,
        IfMatch=etag,
    )
    print("Distribution updated successfully.")

    # Invalidate cache to ensure new headers take effect immediately
    print("Creating cache invalidation...")
    cloudfront_client.create_invalidation(
        DistributionId=DISTRIBUTION_ID,
        InvalidationBatch={
            "Paths": {"Quantity": 1, "Items": ["/*"]},
            "CallerReference": f"edge-functions-deploy-{int(time.time())}",
        },
    )
    print("Cache invalidation created.")


def main():
    if not DISTRIBUTION_ID:
        sys.exit("Set CLOUDFRONT_DISTRIBUTION_ID to your CloudFront distribution id.")
    cf_client = boto3.client("cloudformation", region_name=REGION)
    cloudfront_client = boto3.client("cloudfront", region_name=REGION)

    # Step 1: Deploy CloudFormation stack
    print("=" * 60)
    print("Step 1: Deploying CloudFront Functions via CloudFormation")
    print("=" * 60)
    deploy_stack(cf_client)

    # Step 2: Get function ARNs
    print("\nStep 2: Retrieving function ARNs")
    print("=" * 60)
    outputs = get_stack_outputs(cf_client)
    spa_router_arn = outputs["SpaRouterFunctionArn"]
    security_headers_arn = outputs["SecurityHeadersFunctionArn"]
    print(f"  SPA Router ARN:       {spa_router_arn}")
    print(f"  Security Headers ARN: {security_headers_arn}")

    # Step 3: Update CloudFront distribution
    print("\nStep 3: Updating CloudFront distribution")
    print("=" * 60)
    update_distribution(cloudfront_client, spa_router_arn, security_headers_arn)

    print("\n" + "=" * 60)
    print("DEPLOYMENT COMPLETE")
    print("=" * 60)
    print(f"\nCloudFront Functions are now live on distribution {DISTRIBUTION_ID}")
    print("  - SPA Router: viewer-request (replaces Custom Error Responses)")
    print("  - Security Headers: viewer-response (HSTS, CSP, X-Frame-Options, etc.)")
    print("\nNote: It may take a few minutes for changes to propagate globally.")
    print("\nVerify with:")
    print("  curl -I https://YOUR_SITE/")
    print("  curl -I https://YOUR_SITE/dashboard")


if __name__ == "__main__":
    main()
