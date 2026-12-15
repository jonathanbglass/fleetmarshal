# orgadopt

Standalone CLI that moves **member accounts** from one AWS Organization into another.

It uses the same adoption engine as FleetMarshal Migrate (`backend/adoption_lib`, the `/adoption` API, and `frontend/src/pages/Migrate.jsx`). You do not need a FleetMarshal tenant, Cognito, or the policies Git repo.

`discover`, `analyze`, and `report` are read-only. `prepare` and `execute` dry-run by default (you can also pass `--dry-run`). They change AWS only when you pass `--apply` and `--confirm` set to the destination management account id.

This tool never closes accounts and never migrates the source management account.

## Install

From a checkout of this repository (Python 3.11+ and `boto3`):

```bash
cd tools/orgadopt
python3 -m orgadopt --help
```

Or install the command onto your PATH:

```bash
python3 -m pip install -e tools/orgadopt
orgadopt --help
```

The CLI loads `backend/adoption_lib` from the repo. If you move the package, set `ORGADOPT_BACKEND` to the `backend` directory.

Credentials come from the standard AWS chain: named profiles, or the environment (`AWS_PROFILE`, `AWS_ACCESS_KEY_ID`, and the rest of the usual variables). The CLI has no flags for access keys. It does not write keys or external IDs into the plan file.

## Profiles

Use two named profiles, one for each **management account**:

```bash
aws configure --profile source-mgmt
aws configure --profile dest-mgmt
aws sts get-caller-identity --profile source-mgmt
aws sts get-caller-identity --profile dest-mgmt
```

The two account ids must be different. Optional role assumption:

```bash
orgadopt discover \
  --source-profile source-mgmt \
  --source-role-arn arn:aws:iam::111111111111:role/OrgAdmin \
  --source-external-id "$SOURCE_EXTERNAL_ID" \
  --dest-profile dest-mgmt \
  --dest-role-arn arn:aws:iam::222222222222:role/OrgAdmin \
  --dest-external-id "$DEST_EXTERNAL_ID"
```

Pass the external id on every command that opens AWS. It is not saved in the plan.

In the FleetMarshal app, the write APIs below are the `EnableAdoption=true` parameter on `FleetMarshal-MgmtRole`. This CLI calls those APIs with your own credentials instead of that role, unless you pass the role ARN yourself.

## Commands

Global flags (put them after the subcommand): `--source-profile`, `--dest-profile`, `--source-role-arn`, `--dest-role-arn`, `--source-external-id`, `--dest-external-id`, `--region`, `--plan` (default `./orgadopt-plan.json`).

| Command | AWS access | What it does |
|---|---|---|
| `discover` | Read both orgs | Writes the plan: trees, policies, findings, waves |
| `analyze` | None | Recomputes findings for `--mode` or `--accounts` |
| `report` | None | Writes Markdown and JSON next to the plan |
| `prepare` | Read dest, or write dest with `--apply` | Landing OU, optional mirrored OU tree, optional quarantine SCP |
| `execute` | Read both, or write both with `--apply` | Invite, remove, accept handshake, `MoveAccount` |

Modes (`--mode`):

| Mode | Landing OU policy |
|---|---|
| `quarantine` (default) | Narrow SCP that only denies `organizations:LeaveOrganization` |
| `inherit-master` | No extra SCP. Destination root SCPs apply immediately. |
| `mirror-source` | Report lists `CreatePolicy` / `AttachPolicy` for customer source policies. This version does **not** create those customer policies for you. |

## IAM

Call these from the **management account** of each organization. OU create, invite, remove, and `MoveAccount` cannot be delegated to a member account.

### Read-only (discover, report inputs, dry-run)

Attach to both management principals:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "organizations:DescribeOrganization",
        "organizations:DescribeAccount",
        "organizations:ListRoots",
        "organizations:ListAccounts",
        "organizations:ListAccountsForParent",
        "organizations:ListOrganizationalUnitsForParent",
        "organizations:ListParents",
        "organizations:ListPolicies",
        "organizations:ListPoliciesForTarget",
        "organizations:DescribePolicy",
        "organizations:ListHandshakesForOrganization",
        "sts:GetCallerIdentity"
      ],
      "Resource": "*"
    },
    {
      "Effect": "Allow",
      "Action": ["controltower:ListLandingZones"],
      "Resource": "*"
    }
  ]
}
```

`controltower:ListLandingZones` is optional. If it is denied, Control Tower detection falls back to policy names (`aws-guardrails`, Control Tower) and account names (`Audit`, `Log Archive`).

### Destination write (`prepare --apply` and `execute --apply`)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "organizations:CreateOrganizationalUnit",
        "organizations:CreatePolicy",
        "organizations:AttachPolicy",
        "organizations:InviteAccountToOrganization",
        "organizations:MoveAccount",
        "organizations:ListHandshakesForOrganization"
      ],
      "Resource": "*"
    }
  ]
}
```

`CreatePolicy` and `AttachPolicy` are used for the quarantine SCP only. Service control policies must already be enabled on the destination root (`organizations:EnablePolicyType` if they are not).

### Source write (`execute --apply` only)

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": [
        "organizations:RemoveAccountFromOrganization",
        "organizations:DescribeAccount",
        "sts:AssumeRole"
      ],
      "Resource": "*"
    }
  ]
}
```

`sts:AssumeRole` is used to accept the handshake. The member account role (default `OrganizationAccountAccessRole`) must trust the source management account. Accounts that were **invited** into the source org often do not have that role. If assume-role fails, the account stays `awaiting_accept` and you accept the handshake in the member account, then re-run `execute`.

## AWS constraints

- An account belongs to one organization. AWS does not merge organizations.
- The **source management account cannot join** the destination. It is omitted from every wave. This tool never calls `CloseAccount` and never deletes an organization.
- SCPs, RCPs, tag policies, and the other organization policy types **do not travel** with the account. They must be recreated in the destination under **new policy IDs**.
- The moment an account joins, it inherits SCPs on the destination **root**. A landing OU cannot quarantine root policies. The report lists those as `NEW_DENY_INHERIT`.
- You can send `InviteAccountToOrganization` while the account is still in the source org. `AcceptHandshake` must run **in the member account after it has left**. There is often a short delay after `RemoveAccountFromOrganization`. Invites expire after 15 days.
- A member SCP that denies `organizations:LeaveOrganization` does **not** block the source management account from calling `RemoveAccountFromOrganization`. The finding is still a blocker so you have to acknowledge it on purpose. Detach steps are in the report if you would rather have the member call `LeaveOrganization` itself.
- After accept, the account lands in the destination root. `MoveAccount` then places it in the mapped OU.
- Control Tower accounts are flagged and skipped unless you pass `--include-control-tower`. Unmanage them first, then re-enroll in the destination after the move.
- Findings are a heuristic over policy JSON. They are not IAM Access Analyzer.

## Plan file

`orgadopt-plan.json` holds trees, policy documents, findings, the OU map, waves, and per-account results. It also contains account names and emails. It does not contain access keys or external IDs. Do not commit it. Profile names and role ARNs are stored so the next command can reopen the same accounts.

## Safe walkthrough

Do this in a sandbox pair of organizations first, not production. Stop after the report until you have read every blocker.

1. Install, then confirm the two profiles point at the two management accounts (`aws sts get-caller-identity`).
2. Read both orgs. Nothing is created.

   ```bash
   orgadopt discover \
     --source-profile source-mgmt \
     --dest-profile dest-mgmt \
     --plan ./orgadopt-plan.json
   ```

3. Optional: switch the analysis mode without calling AWS.

   ```bash
   orgadopt analyze --plan ./orgadopt-plan.json --mode quarantine
   ```

4. Write the report and read it. Still no AWS changes.

   ```bash
   orgadopt report --plan ./orgadopt-plan.json
   ```

   Open `orgadopt-plan-report.md`. Check the impact table, the SCP map, and the `CreatePolicy` / `AttachPolicy` / `DetachPolicy` steps. `LEAVE_DENIED` means a member cannot leave by itself. This CLI removes from the source management account instead.

5. See which OUs would be created. Still read-only.

   ```bash
   orgadopt prepare --plan ./orgadopt-plan.json --dest-profile dest-mgmt
   ```

6. Dry-run the waves. Still no invites or moves.

   ```bash
   orgadopt execute \
     --plan ./orgadopt-plan.json \
     --source-profile source-mgmt \
     --dest-profile dest-mgmt
   ```

7. Only when the report looks right, create the landing OU. `--confirm` must be the destination management account id printed by `discover`. Add `--acknowledge-blockers` if blockers remain and you accept them.

   ```bash
   orgadopt prepare \
     --plan ./orgadopt-plan.json \
     --dest-profile dest-mgmt \
     --apply \
     --confirm 222222222222
   ```

   The command prints the landing OU id. Running it again reuses that OU instead of creating a second one with the same name.

8. Dry-run `execute` once more, then move accounts. Start with one wave if the plan has several (`--wave wave-1`).

   ```bash
   orgadopt execute \
     --plan ./orgadopt-plan.json \
     --source-profile source-mgmt \
     --dest-profile dest-mgmt \
     --apply \
     --confirm 222222222222 \
     --acknowledge-blockers
   ```

   Finished accounts are skipped on the next run. Failed and `awaiting_accept` accounts are retried. If the member role cannot accept, the output includes the handshake id. Accept it in the member account (Organizations console, or `aws organizations accept-handshake` there) and re-run the same command.

## What prepare and execute change

`prepare --apply`:

- Creates or reuses the destination landing OU (default name `Imported - <source org id>`).
- Recreates source OU names under it (`--no-mirror-ous` to skip).
- In `quarantine` mode, creates and attaches `orgadopt-quarantine-deny-leave` (`--no-attach-quarantine-scp` to skip).

`execute --apply`, per member account, skipping the source management account:

1. `InviteAccountToOrganization` (reuses an open handshake).
2. `RemoveAccountFromOrganization` from the source management account.
3. `AcceptHandshake` by assuming `OrganizationAccountAccessRole` in the member (`--member-role-name` to override).
4. `MoveAccount` into the mapped OU, or the landing OU if the parent was not mapped.

Control Tower waves are skipped unless you pass `--include-control-tower`.

## Known gaps

- Customer source policies are **listed** in the report for `mirror-source`. They are not created automatically.
- The in-app Lambda wave still invites, removes, and tries `MoveAccount` without assuming the member role to accept. The CLI performs the accept step. Both call `adoption_lib`.
- `OrganizationAccountAccessRole` may be missing on invited accounts. Those stop at `awaiting_accept`.
- No Identity Center, RAM shares, organization CloudTrail, or billing / RI transfer.
- No automatic rewrite of SCP JSON.
- Control Tower detection is a heuristic plus `ListLandingZones` when that API is allowed.
- HTML report is not implemented.
- Re-running `prepare` reuses an OU only when exactly one child of that parent already has the same name.

## Tests

From the repo:

```bash
cd backend && python3 -m pytest tests/test_orgadopt.py tests/test_adoption.py tests/test_adoption_analysis.py
```
