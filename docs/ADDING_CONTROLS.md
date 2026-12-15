# Adding New Security Controls to FleetMarshal

This guide walks through adding a new compliance check (control) end-to-end.

## Architecture Overview

Each control flows through a 5-stage pipeline:

```
Seed Data → Scanner → Remediation → Snapshot → Revert
(define)    (detect)   (fix)         (capture)  (undo)
```

Not all stages are required — many controls are scan-only (no remediation).

## Pipeline Files

| Stage | File | Required? |
|-------|------|-----------|
| **Define** | `seed_data.py` | Yes |
| **Scan** | `common/scanners.py` | Yes |
| **Aggregate** | `scan.py` | Auto (via `run_account_checks`) |
| **Impact** | `impact.py` | Optional |
| **Remediate** | `remediation.py` | Optional |
| **Snapshot** | `snapshot.py` | If remediable |
| **Revert** | `revert.py` | If remediable |
| **IAM Perms** | `infrastructure/fleetmarshal-member-role.yaml` | If new AWS APIs |

---

## Step 1: Choose a Setting ID

Follow the existing convention: `{category}-{number}`

| Category | Prefix | Examples |
|----------|--------|----------|
| IAM | `iam-` | `iam-1` through `iam-6` |
| Storage | `storage-` | `storage-1` through `storage-3` |
| Logging | `logging-` | `logging-1` through `logging-3` |
| Network | `network-` | `network-1` through `network-3` |
| Compute | `compute-` | `compute-1` (IMDSv2) |
| Database | `db-` | `db-1` |
| Monitoring | `monitor-` | `monitor-1` |

Example: Adding a check for RDS encryption → `db-2`

---

## Step 2: Add the Approved Setting

In `seed_data.py`, add an entry to `APPROVED_SETTINGS`:

```python
{
    "category": "Database",
    "name": "RDS Encryption at Rest",
    "description": "All RDS instances should have encryption enabled.",
    "severity": "High",
    "reference": "AWS CIS Benchmark 2.3.1"
}
```

Then re-seed: `python seed_data.py`

---

## Step 3: Write the Scanner

In `common/scanners.py`, add a `check_*` function:

```python
def check_rds_encryption(session):
    """db-2: RDS Encryption — all instances should have StorageEncrypted=True."""
    rds = session.client('rds')
    findings = []
    paginator = rds.get_paginator('describe_db_instances')
    for page in paginator.paginate():
        for db in page['DBInstances']:
            if not db.get('StorageEncrypted', False):
                findings.append(f'{db["DBInstanceIdentifier"]} is not encrypted')
    return {"compliant": len(findings) == 0, "findings": findings}
```

**Rules:**
- Takes a `boto3.Session` (already assumed into target account)
- Returns `{"compliant": bool, "findings": [str]}`
- For regional checks, accept a `regions` parameter
- A single function can return results for multiple settings (see `check_cloudtrail` → `logging-1` + `logging-2`)

---

## Step 4: Register in the Orchestrator

In `run_account_checks()` (same file), add your check:

```python
try:
    results['db-2'] = check_rds_encryption(session)
except Exception as e:
    results['db-2'] = {"compliant": False, "findings": [f'Error: {e}']}
```

Then add `'db-2'` to the `ALL_SETTINGS` list in `scan_all_accounts()`:

```python
ALL_SETTINGS = [
    'iam-1', 'iam-2', ...,
    'db-1', 'db-2',   # ← add here
    'monitor-1',
]
```

**At this point, the control is scan-ready.** Deploy and it will appear in the Details page as Compliant/Non-Compliant. The remaining steps are only needed if you want remediation.

---

## Step 5: Add Impact Assessment (Optional)

In `impact.py`, add a case to `assess()`:

```python
elif setting_id == 'db-2':
    # List affected RDS instances
    rds = session.client('rds')
    for db in rds.describe_db_instances()['DBInstances']:
        if not db.get('StorageEncrypted'):
            findings.append({
                "accountId": acc_id,
                "resource": db['DBInstanceIdentifier'],
                "action": "Cannot encrypt existing instance (must create encrypted copy)"
            })
```

---

## Step 6: Add Remediation (Optional)

In `remediation.py`, add an `elif` block inside the `remediate()` function:

```python
elif setting_id == "db-2":
    for acc in accounts:
        acc_id = acc['Id']
        session = chained_assume_role(mgmt_session, role_arn)

        # Capture pre-state snapshot
        snapshot_keys = []
        try:
            pre_state = capture_pre_state(session, setting_id, acc_id)
            sk = save_snapshot(connection_id, setting_id, acc_id, pre_state)
            snapshot_keys.append(sk)
        except Exception as e:
            log.append(f"Snapshot failed for {acc_id}: {e}")

        # Apply fix
        # ... your remediation logic ...

        # Mark snapshots as applied
        for sk in snapshot_keys:
            try:
                mark_snapshot_applied(connection_id, sk)
            except Exception:
                pass
```

---

## Step 7: Add Snapshot Capture (If Remediable)

In `snapshot.py`, add a capture function and register it:

```python
def _capture_db2(session, account_id):
    """Capture RDS encryption status before remediation."""
    rds = session.client('rds')
    instances = []
    for db in rds.describe_db_instances()['DBInstances']:
        instances.append({
            'id': db['DBInstanceIdentifier'],
            'encrypted': db.get('StorageEncrypted', False),
        })
    return {'instances': instances}
```

Register in `capture_pre_state()`:

```python
elif setting_id == 'db-2':
    return _capture_db2(session, account_id)
```

---

## Step 8: Add Revert Logic (If Remediable)

In `revert.py`, add a revert function and register it:

```python
def _revert_db2(session, pre_state, log):
    """Revert RDS encryption changes."""
    for inst in pre_state.get('instances', []):
        if not inst['encrypted']:
            log.append({
                'message': f"Note: {inst['id']} cannot be un-encrypted (AWS limitation)",
                'status': 'WARNING',
                'timestamp': time.time()
            })
```

Register in `_revert_setting()`:

```python
elif setting_id == 'db-2':
    _revert_db2(session, pre_state, log)
```

> **Note:** Not all remediations are reversible. Some AWS changes (like RDS encryption) are one-way. In those cases, the revert function should log a warning.

---

## Step 9: Update IAM Permissions (If New APIs)

If your check uses AWS APIs not already permitted, update:

1. **`infrastructure/fleetmarshal-member-role.yaml`** — Member account role permissions
2. **`infrastructure/fleetmarshal-mgmt-role.yaml`** — Management account role (if org-level)

---

## Step 10: Add Tests

Create or extend test files following existing patterns:

```
tests/test_scanners.py   — Scanner logic
tests/test_remediation.py — Remediation flow
tests/test_snapshot.py    — Snapshot capture
tests/test_revert.py      — Revert logic
```

Run: `python -m pytest tests/ -v`

---

## Quick Reference: Existing Controls

| ID | Name | Scan | Remediate | Revert |
|----|------|:----:|:---------:|:------:|
| `iam-1` | Root User Lockdown (SCP) | ✅ | ✅ | ✅ |
| `iam-2` | Root Account MFA | ✅ | ❌ | — |
| `iam-3` | IAM User MFA | ✅ | ❌ | — |
| `iam-4` | Access Key Rotation | ✅ | ❌ | — |
| `iam-5` | Password Policy Uppercase | ✅ | ✅ | ✅ |
| `storage-1` | S3 Block Public Access | ✅ | ✅ | ✅ |
| `storage-2` | S3 Bucket Encryption | ✅ | ✅ | ✅ |
| `storage-3` | EBS Encryption by Default | ✅ | ✅ | ✅ |
| `network-1` | No Default VPCs | ✅ | ❌ | — |
| `network-2` | Restrict SSH (22) | ✅ | ❌ | — |
| `network-3` | Restrict RDP (3389) | ✅ | ❌ | — |
| `logging-1` | CloudTrail Multi-Region | ✅ | ✅ | ✅ |
| `logging-2` | CloudTrail Log Validation | ✅ | ✅ | ✅ |
| `logging-3` | CloudTrail S3 Access Logging | ✅ | ✅ | ✅ |
| `db-1` | DynamoDB PITR | ✅ | ✅ | ✅ |
| `monitor-1` | Unauthorized API Alarm | ✅ | ✅ | ✅ |
