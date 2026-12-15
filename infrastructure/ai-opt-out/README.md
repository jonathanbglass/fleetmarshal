# AWS Organizations AI Services Opt-out Policy Deployment

This guide documents the procedures for deploying the AI services opt-out policy centrally at the AWS Organizations management account level. Enabling this policy ensures that AWS does not use or store customer content (for services such as Amazon Bedrock, Rekognition, CodeWhisperer, Lex, etc.) for AI/ML model training or improvement across all organization member accounts.

## Prerequisites

1.  **Administrative Credentials**: You must deploy these templates using credentials in the AWS Organizations **Management Account**.
2.  **Enable Policy Type**: Ensure that the `AISERVICES_OPT_OUT_POLICY` policy type is enabled in AWS Organizations.
    *   Via AWS Organizations Console: Navigate to **Policies** > **AI services opt-out policies** and click **Enable**.
    *   Via AWS CLI:
        ```bash
        aws organizations enable-policy-type --root-id r-xxxx --policy-type AISERVICES_OPT_OUT_POLICY
        ```

---

## 1. CloudFormation Deployment

A CloudFormation template is located in [cfn-ai-opt-out.yaml](cfn-ai-opt-out.yaml). It defines the policy and attaches it directly to the organization's root target.

### Steps to Deploy

1.  Log in to the management account and open the CloudFormation console.
2.  Select **Create Stack** (with new resources).
3.  Upload the template file `cfn-ai-opt-out.yaml`.
4.  Specify the parameters:
    *   **TargetRootId**: Enter the root ID of your organization (e.g., `r-1234`).
5.  Complete the wizard and click **Submit**.

---

## 2. Terraform Deployment

A Terraform module is located in [terraform/main.tf](terraform/main.tf). It defines the `aws_organizations_policy` and associates it using `aws_organizations_policy_attachment`.

### Steps to Deploy

1.  Initialize Terraform:
    ```bash
    terraform init
    ```
2.  Plan the execution:
    ```bash
    terraform plan -var="target_root_id=r-xxxx"
    ```
3.  Apply the configuration:
    ```bash
    terraform apply -var="target_root_id=r-xxxx"
    ```

---

## Policy Content Definition

The policy enforces complete opt-out for all services by setting the default wildcard rule to `optOut`:

```json
{
  "services": {
    "default": {
      "opt_out_policy": {
        "@@assign": "optOut"
      }
    }
  }
}
```
