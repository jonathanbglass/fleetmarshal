# Remediation Architecture: Hybrid Terraform + Direct API

FleetMarshal uses a **hybrid model** for applying security remediations across AWS Organizations. This document explains the split and why it exists.

## The Challenge

Terraform operates through a **single AWS provider** configured with the customer's management account role. This works perfectly for org-wide resources (SCPs, organization trails), but **per-account resources** (IAM password policies, EBS settings, DynamoDB PITR, CloudWatch alarms) can only be created in the account the provider is authenticated to — the management account.

Meanwhile, the FleetMarshal scanner checks **all member accounts** via chained role assumption. If Terraform only applies a setting to the management account, member accounts will still report as non-compliant.

## How It Works

When a user clicks **"Apply Changes"**, FleetMarshal does two things:

1. **Terraform commit** → Generates `terraform.tfvars`, commits to the `fleetmarshal-policies` repo, triggers GitHub Actions `terraform apply`. This provides the GitOps audit trail, drift detection, and rollback capability.

2. **Direct API remediation** → For per-account settings, `policy.py` fires the existing `aws_lib.py` remediation functions which iterate all member accounts via chained role assumption (`Lambda → Management Account → Member Account`).

Both fire from the same API call — the user doesn't see the distinction.

## Module Breakdown

### Org-Wide (Terraform Only) ✅

These modules work correctly through a single provider because the underlying AWS resources are inherently organization-scoped:

| Module | Setting | Mechanism |
|--------|---------|-----------|
| `root-lockdown` | `iam-1` | SCP attached to organization root |
| `cloudtrail` | `logging-1/2` | Organization-level trail (covers all accounts) |
| `s3-encryption` | `storage-2` | Compliance marker — AWS enforces SSE-S3 by default since Jan 2023 |
| `region-restriction` | `org-1` | SCP attached to organization root |
| `protect-security-services` | `org-2` | SCP attached to organization root |
| `mandatory-tags` | `org-3` | Organizations TAG_POLICY on root |
| `deny-iam-users` | `org-4` | SCP attached to organization root |
| `ai-opt-out` | `bedrock-4` | Organizations AISERVICES_OPT_OUT_POLICY |

### Per-Account (Terraform + Direct API) 🔀

These modules require direct API calls to reach member accounts:

| Module | Setting | Terraform Does | Direct API Does |
|--------|---------|---------------|-----------------|
| `s3-bpa` | `storage-1` | MBA account BPA + SCP (import if Lambda already created it) | `block_account_public_access()` + `block_s3_public_access()` on all accounts |
| `cloudtrail` | `logging-3` | Access logging only when logging-1 deploys the module | `enable_cloudtrail_bucket_logging()` on accounts with trails |
| `password-policy` | `iam-5` | Sets policy on management account | `enforce_password_policy()` on all member accounts |
| `sts-token-v2` | `iam-6` | STS v2 on management account | `enforce_sts_token_v2()` on all member accounts |
| `ebs-encryption` | `storage-3` | Enables in management account regions | `enable_ebs_encryption_in_region()` on all accounts × regions |
| `ami-snapshot-bpa` | `storage-4` | AMI/snapshot BPA in MBA region | `enforce_ami_snapshot_public_block()` on all accounts × regions |
| `imds-defaults` | `compute-1/2` | Account IMDS defaults in MBA region | `enforce_imdsv2()` / `enforce_imds_hop_limit()` |
| `dynamodb-pitr` | `db-1` | Enables on management account tables | `enable_dynamodb_pitr()` on all member accounts |
| `config-recorder` | `logging-4` | Recorder in MBA provider region | `enforce_config_recorder()` on all accounts × regions |
| `unauthorized-api-alarm` | `monitor-1` | Creates alarm in management account | `create_unauthorized_api_alarm()` on all member accounts |
| `guardduty` | `monitor-2` | Detector in MBA provider region | `enforce_guardduty()` on all accounts × regions |
| `security-hub` | `monitor-3` | Hub + CIS in MBA provider region | `enforce_security_hub()` on all accounts × regions |
| `access-analyzer` | `monitor-4` | Analyzer in MBA provider region | `enforce_access_analyzer()` on member accounts |
| `security-contact` | `account-1` | MBA contact if email is set | `enforce_security_contact()` from `FLEETMARSHAL_SECURITY_CONTACT_EMAIL` |

## Data Flow

```
User clicks "Apply Changes"
        │
        ▼
  policy.py:apply_policy()
        │
        ├──► git_client.commit_policy_update()
        │       │
        │       ▼
        │    fleetmarshal-policies repo (main branch)
        │       │
        │       ▼
        │    GitHub Actions: terraform apply
        │       │
        │       ▼
        │    Callback → policy.py:callback() → updates pipelineStatus
        │
        └──► Direct remediation (per-account settings only)
                │
                ├── assume_role() → Management Account
                │       │
                │       ├── get_all_accounts()
                │       │
                │       └── for each member account:
                │               │
                │               ├── chained_assume_role() → Member Account
                │               │
                │               └── enforce_password_policy()
                │                   enable_ebs_encryption_in_region()
                │                   enable_dynamodb_pitr()
                │                   create_unauthorized_api_alarm()
                │
                └── Results logged to audit trail
```

## Why Not Multi-Provider Terraform?

The ideal Terraform approach would use dynamic provider aliases — one per member account. However:

- Account IDs must be known at **plan time** (can't dynamically discover and create providers)
- Each provider alias increases state complexity and plan/apply duration
- Adding/removing member accounts requires config changes

The hybrid approach gives us the best of both worlds:
- **GitOps audit trail** from Terraform (commit history, drift detection, rollback)
- **Reliable multi-account coverage** from the direct API
- **Single "Apply" action** for the user — no manual steps

## Related Files

- [`backend/policy.py`](../backend/policy.py) — `apply_policy()` handler with direct remediation block
- [`backend/common/aws_lib.py`](../backend/common/aws_lib.py) — per-account remediation functions
- [`backend/policy_generator.py`](../backend/policy_generator.py) — Terraform tfvars generation
- [`backend/remediation.py`](../backend/remediation.py) — standalone remediation (non-pipeline path)
- The policies repository workflow `apply.yml` — Terraform apply pipeline. That file lives in the policies repository, not in this one.
