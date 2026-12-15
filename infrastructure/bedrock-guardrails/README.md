# Best Practices for Amazon Bedrock Guardrail Deployments

This guide details baseline security best practices and architectural recommendations for configuring and deploying Amazon Bedrock Guardrails across your enterprise AWS Organization.

---

## 1. Architectural Strategy: Defense-in-Depth (Layered Protection)
Do not rely on a single, application-specific guardrail. Implement a **layered protection model** that balances centralized enterprise governance with application agility:

1.  **Organization-Wide Baseline (Centralized Guardrail)**:
    -   Enforced centrally using **AWS Organizations Bedrock Policies** or **Service Control Policies (SCPs)**.
    -   Deploys a broad, non-intrusive safety net (e.g., blocking severe hate speech, violence, and critical PII leakage like SSNs or Credit Cards) across all AWS accounts.
2.  **Application-Specific Guardrails**:
    -   Created and tuned by specific development teams.
    -   Applied during model inference in the application code.
    -   Implements highly targeted filters, such as customized toxic word lists, topic filters (e.g., restricting a medical bot from discussing finance), or contextual grounding rules for RAG applications.

> [!NOTE]
> If multiple guardrails are applied to a model invocation, Amazon Bedrock enforces the **union of all rules**, with the most restrictive setting taking precedence.

---

## 2. PII & Sensitive Data Handling
Amazon Bedrock Guardrails allow you to **Anonymize (Mask)** or **Block** sensitive data (PII). Choose the action based on flow and data sensitivity:

-   **Use Masking (Anonymize)** for benign or contextual user details (e.g., Email, Phone Number, Name, IP address) in prompts and model outputs. Masking replaces the PII with a generic token (e.g., `[EMAIL]`), preserving prompt readability and model output context without exposing real data.
-   **Use Blocking** for highly sensitive financial, medical, or government identifiers (e.g., Social Security Numbers, Credit Card Numbers, Bank Accounts, Driver's Licenses) on both input and output. Any attempt to input or output these fields will immediately halt execution and trigger your designated safety message, preventing high-risk compliance exposures.

---

## 3. Adversarial Security: Prompt Injection & Jailbreak Filters
Generative AI models are vulnerable to jailbreaking, prompt injection, and output manipulation:

-   Enable the **Prompt Attack** filter under **Content Policy** on all user-facing inputs.
-   Set the filter strength to **HIGH** to intercept jailbreaks (adversarial prompts trying to bypass system instructions) before they reach the foundation model.
-   On the output side, set content filter strengths (Hate, Insults, Sexual, Violence) to **HIGH** for public-facing chatbots to prevent toxic outputs, and tune them down to **MEDIUM** or **LOW** for internal analytics tools if necessary to minimize false positives.

---

## 4. Version Control and IaC Hygiene
Manual configuration of guardrails in the AWS Console leads to configuration drift and compliance gaps:

-   **Always use Infrastructure as Code (IaC)**: Deploy and manage all guardrails using Terraform or CloudFormation StackSets.
-   **Reference Static Versions**: When invoking models in your code, **never reference the `DRAFT` version** of a guardrail. Create a specific release version (e.g., `1`, `2`) and reference it explicitly. This ensures that updates to the guardrail do not silently break existing workloads or introduce accidental safety gaps.
-   **Stage Changes**: Always test new guardrail versions in a lower environment (dev/staging) using the Amazon Bedrock Playground or simulated adversarial test suites before updating production tags.

---

## 5. Enable Model Invocation Logging
Preserving audit trails of prompt inputs, model outputs, and guardrail interventions is critical for security and regulatory compliance:

-   Enable **Amazon Bedrock Model Invocation Logging** in each active region.
-   Deliver logs to a **centralized S3 bucket** protected by SSE-KMS encryption, Object Lock (for WORM storage), and strict bucket access policies.
-   Optionally stream log metadata to **Amazon CloudWatch Logs** to configure automated alarms that alert security operations if a high volume of guardrail blocks occurs, signaling a potential prompt injection attack or data exfiltration attempt.

---

## 6. How to Deploy the Templates in this Directory

### CloudFormation
1.  **Individual Account**:
    -   Deploy `account-guardrail.yaml` as a CloudFormation stack.
2.  **Organization-Wide**:
    -   Log in to the **Management Account**.
    -   Deploy `org-guardrail-stackset.yaml` as a Stack. Enter the target OUs as parameter list. This will automatically deploy the member stacks across the Organization and create the enforcement SCP.

### Terraform
1.  **Individual Account**:
    -   Navigate to `terraform/account-guardrails`.
    -   Run `terraform init`, `terraform plan`, and `terraform apply`.
2.  **Organization-Wide**:
    -   Navigate to `terraform/org-guardrails`.
    -   Specify the target OUs in `terraform.tfvars` or via command-line variables.
    -   Run `terraform init`, `terraform plan`, and `terraform apply`.
