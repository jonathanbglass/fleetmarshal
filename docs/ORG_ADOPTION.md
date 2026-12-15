# Feature Request: Non-Destructive Organization Adoption

**Status:** In progress  
**Priority:** P1 (enterprise / M&A)  
**Related:** Connections (`backend/connections.py`), org tree (`backend/organization.py`, `Details.jsx`), GitOps policies (`backend/git_client.py`, `your-org/fleetmarshal-policies`), delegated-admin research ([DELEGATED_ORG_ADMIN.md](./DELEGATED_ORG_ADMIN.md))

---

## Problem

Customers (especially after M&A or a landing-zone consolidation) need a **Master AWS Organization** to absorb another AWS Organization **without flattening OUs, blindly attaching Master SCPs, or closing accounts**.

FleetMarshal today can **connect** multiple orgs (Pro tier) and **display** a cached OU/account tree. It cannot:

- Inventory and compare SCPs (and other org policies) between two orgs
- Create OUs or move accounts
- Import existing Master OU structure into Terraform / CloudFormation state
- Edit that structure from the UI
- Run an account- or org-level **Migrate / Import** workflow

AWS itself also does **not** merge organizations. An account belongs to one org at a time. “Adoption” is therefore **planned member-account migration**, plus recreation of OU shape and policy coverage in the destination.

## AWS constraints (non-negotiable)

| Constraint | Implication for this feature |
|---|---|
| Member accounts can leave Org A and join Org B | Import is account-level, even when the user selects “entire org” |
| The **source management account cannot join** another org while it is a management account | Always exclude it from migration waves; keep it as a connected source org until the source org is empty/closed |
| SCPs, RCPs, tag/backup/AI-opt-out/declarative policies **do not travel** with the account | Must snapshot source policies, map them, then recreate attachments in Master |
| The moment an account joins Master, it inherits **Master root SCPs + landing-OU SCPs** | This is the primary “will this break apps?” moment |
| Many source orgs attach `Deny` on `organizations:LeaveOrganization` | Migration is blocked until that SCP is detached or an exception is added — must be a first-class finding |
| Control Tower enrolled accounts need **unmanage → migrate → re-enroll** | Extra wave + warnings when `isControlTower` is true on either connection |
| Org CloudTrail, RAM shares, IAM Identity Center, Billing/RIs on the old management account | Out of v1 execution; show as **risk checklist**, not silent success |
| **OU structure APIs are management-account only** (`Create`/`Update`/`DeleteOrganizationalUnit`, `MoveAccount`, invite/remove account). They cannot be delegated to a member account. | Keep `EnableAdoption` on the MBA `FleetMarshalRole`. Policy attach **to** OUs *can* be delegated (optional later). See [DELEGATED_ORG_ADMIN.md](./DELEGATED_ORG_ADMIN.md). There is no `MoveOrganizationalUnit` API. |

“Non-destructive” in this design means:

1. **No account close / no org delete** as part of the product flow.
2. **Do not attach Master security SCPs** to imported accounts until disruption analysis is reviewed.
3. **Recreate source OU topology** under a new landing OU instead of dumping accounts at Root.
4. **Keep source org connected** until the last member is moved, so FleetMarshal can still scan and show residual accounts.
5. **Dry-run / plan first**; execution is explicit, wave-based, and reversible only until `InviteAccountToOrganization` is accepted (after join, “undo” is another migration).

---

## Goals

1. Read source-org SCPs (and other org policy types), attach them to OU/account targets, and flag **disruptive** statements versus Master inheritance.
2. Create a **landing OU** in the Master org to house migrated OUs/accounts.
3. Add a **Migrate / Import** frontend workflow: one account, many accounts, or the full member-account list of a source org.
4. **Import the Master org’s live OU structure** into Terraform (primary) and optionally CloudFormation, so FleetMarshal can maintain it.
5. Add a frontend **Org Structure** module on Master that displays and edits OUs (create / rename / move), with GitOps apply.

## Non-goals (v1)

- Merging or deleting the source organization
- Migrating the source management account
- Recreating IAM Identity Center permission sets, RAM shares, org CloudTrail, or billing constructs
- Automatically rewriting customer-authored SCPs
- Closing accounts from Terraform (`close_on_deletion` must stay `false`)
- Replacing the existing Connections onboarding (this is a **new** workflow between two already-connected orgs)

---

## User journey

```
Connect Master org ──┐
                     ├── both are FleetMarshal Connections (existing POST /connections)
Connect Source org ──┘
         │
         ▼
Open Migrate / Import (pick Master + Source)
         │
         ▼
Discover: live trees + full policy inventory (not cache-only)
         │
         ▼
Analyze: disruption report (Master inheritance vs Source coverage vs LeaveOrganization blocks)
         │
         ▼
Plan: landing OU name, OU-tree mapping, account wave(s), SCP attach mode (quarantine vs inherit Master)
         │
         ▼
Prepare Master: import OU IaC state (if not yet), create landing OU, optionally recreate source OUs under it
         │
         ▼
Execute waves: invite → handshake (leave source) → accept → MoveAccount into mapped OU
         │
         ▼
Reconcile: refresh both trees, optional policy attach, scan imported accounts
```

### Roles

- **Admin** on the FleetMarshal tenant: only role that can create plans or execute waves (same as connection create/delete today).
- **Viewer**: read plans, disruption reports, and org trees.

### Prerequisites

- Two connections in the same tenant.
- One marked **Master** (destination). A tenant may have only one Master; store `role: master | source | standalone` on the connection (new field, default `standalone`).
- Management roles must gain additional Organizations APIs (see IAM below). Member roles stay as they are for scan/reachability.

---

## Feature 1 — SCP / org-policy intake and disruption analysis

### What to read

For **both** Master and Source, walk every ROOT / OU / ACCOUNT and collect:

| Policy type | API |
|---|---|
| SCP | `ListPolicies` + `ListPoliciesForTarget` + `DescribePolicy` (`SERVICE_CONTROL_POLICY`) |
| RCP | same with `RESOURCE_CONTROL_POLICY` |
| Tag / Backup / AI opt-out / Bedrock / Declarative | same filters FleetMarshal already uses in scanners (`bedrock-3`, `bedrock-4`) |

Reuse pagination already in `backend/common/aws_lib.py` and `snapshot.py`. Today those helpers only look at **root** (e.g. `FleetMarshal-Root-Lockdown`). Adoption needs **per-target** attachment maps.

Persist a snapshot (do not rely on `cachedOrgTree`):

```
AdoptionPolicySnapshot
  PK: planId
  SK: SNAPSHOT#{connectionId}#{capturedAt}
  tree, policies[{id,name,type,awsManaged,content}], attachments[{targetId,targetType,policyId}]
```

### Disruption findings (rules engine)

Classify each finding as `blocker` | `high` | `medium` | `info`.

| ID | Finding | Why it matters |
|---|---|---|
| `LEAVE_DENIED` | Source SCP Deny on `organizations:LeaveOrganization` (or `*`) attached to account/OU/root | Account **cannot leave** source org |
| `INVITE_DENIED` | Master or account-level IAM/SCP would block handshake | Join fails |
| `NEW_DENY_INHERIT` | Statement in Master root / planned landing-OU SCP is not present on the account today | Apps may break on join |
| `COVERAGE_GAP` | Source Deny/guardrail that Master will **not** re-attach | Security regression (non-destructive for apps, destructive for posture) |
| `FULL_STAR_DENY` | `Effect=Deny`, `Action=*`, `Resource=*` | Almost always a blocker for join + for later Master SCPs |
| `REGION_LOCK` | Deny outside an allow-list of regions | Workloads in other regions die |
| `CT_ENROLLED` | `isControlTower` on source or Master | Needs unmanage / baseline skip |
| `MGMT_ACCOUNT` | Account ID equals source management account | **Never** in a wave |
| `UNREACHABLE` | Member role not assumable | Cannot verify workloads; still can move the account at org level |

v1 analysis is **static JSON inspection** plus attachment graph — not IAM Access Analyzer simulation. Call that out in the UI: “heuristic, not a guarantee.”

### API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/adoption/plans` | `{ masterConnectionId, sourceConnectionId }` → create plan, kick discover |
| `GET` | `/adoption/plans/{planId}` | Status + summary |
| `POST` | `/adoption/plans/{planId}/discover` | Live tree + policy snapshot (force refresh; **do not** use stale `cachedOrgTree`) |
| `GET` | `/adoption/plans/{planId}/findings` | Disruption report |

`GET /organization/{connectionId}` should grow `?refresh=true` so Discover does not lie. Today cache-first never hits Organizations if `cachedOrgTree` exists.

---

## Feature 2 — Landing OU in Master

After Discover, the plan proposes:

```
Root (Master)
 └── ou-{new}  "Imported — {sourceOrgName}"     ← landing OU
      ├── {recreated source OUs…}               ← optional, default on
      └── (accounts placed here if mapping skipped)
```

### Execution (org APIs)

- `CreateOrganizationalUnit` on Master root (or a user-chosen parent)
- Recreate source OU names/hierarchy with `CreateOrganizationalUnit` **under the landing OU** (new OU IDs; keep a `sourceOuId → destOuId` map on the plan)
- Do **not** attach Master “security baseline” SCPs to the landing OU in v1 by default. Attach a **quarantine SCP** instead (see below) or attach nothing until the user opts in.

### Quarantine vs inherit (user choice)

| Mode | Landing OU policy | Use when |
|---|---|---|
| `quarantine` (default) | Narrow SCP: deny `organizations:LeaveOrganization` + optional deny new account-create; **do not** copy Master root hardening yet | Safest app-wise; security team follows up |
| `mirror-source` | Recreate source SCPs (new policy IDs) and attach to mapped OUs | Closest to “non-destructive posture” |
| `inherit-master` | No extra landing SCP; accounts get Master root SCPs immediately | Only if findings show `NEW_DENY_INHERIT` is empty / accepted |

`mirror-source` must **create new policies in Master** (`CreatePolicy`). Never attempt to “move” SCP IDs across orgs.

---

## Feature 3 — Frontend Migrate / Import workflow

New route: `/migrate` (Admin). Entry points: Connections row action **Import into Master…**, and Details header when the connection is a source org.

### Wizard steps

1. **Select** Master connection + Source connection (both must already be Connected).
2. **Discover** (spinner; show live account counts, CT badges, last scan).
3. **Review findings** — table grouped by blocker / high / medium. Cannot continue while `blocker` remains, except with an explicit typed confirmation for remaining `high`.
4. **Choose scope**
   - Entire org (all member accounts except management)
   - Multiple accounts (multi-select on OrgTree)
   - Single account
5. **Map OUs** — default: recreate source tree under landing OU. Allow “place selected accounts in existing Master OU X.”
6. **Waves** — auto-split: unreachable / CT enrolled / everything else. User can drag accounts between waves.
7. **Execute** — per-account log stream (same UX pattern as remediation logs in `Details.jsx`).
8. **Done** — Master tree refresh, source residual accounts, link to scan.

Reuse `OrgTree` from `Details.jsx` (lift to `frontend/src/components/OrgTree.jsx`) and add checkboxes + Master/Source dual pane.

### Backend execute APIs

| Method | Path | Purpose |
|---|---|---|
| `PUT` | `/adoption/plans/{planId}` | Save mapping, mode, waves |
| `POST` | `/adoption/plans/{planId}/prepare` | Create landing OU + mapped OUs (Master only) |
| `POST` | `/adoption/plans/{planId}/waves/{waveId}/execute` | Handshake for that wave |
| `GET` | `/adoption/plans/{planId}/events` | Ordered log |

### Per-account handshake (execute)

AWS order (must be this order):

1. Confirm account is still in source org (`ListParents` / `DescribeAccount`).
2. If Control Tower source: **do not auto-unmanage in v1** — mark wave `needs_manual_ct` and stop for that account.
3. `InviteAccountToOrganization` from **Master** (handshake email/process).
4. Source: ensure Leave is allowed (finding `LEAVE_DENIED` already cleared).
5. Account accepts / Master completes handshake (`AcceptHandshake` when using API with the invited account’s credentials — **FleetMarshal usually cannot accept from the member** unless the member role is assumable **and** has `organizations:AcceptHandshake`).

**v1 practical split:**

- **Org-admin path (preferred):** Master management role invites; source management role **removes** the member (`RemoveAccountFromOrganization`) which does not require a login in the member account; then the account is a standalone account; then it appears as an invited/open handshake. Confirm the exact AWS sequence against current Organizations docs during implementation — `RemoveAccountFromOrganization` leaves the account as standalone, after which Master `InviteAccountToOrganization` + accept is still required.
- **If member role has handshake permissions:** accept from chained assume-role.
- **Fallback:** UI shows “Accept invitation in account 1234…” with a deep link and wait/poll `ListHandshakesForOrganization`.

6. `MoveAccount` into the mapped destination OU.
7. Write audit (`common/audit.py`) `adoption_account_moved`.
8. Do **not** auto-run `POST /policy/apply` on Master.

Idempotency: if the account already lives in Master, skip invite and only `MoveAccount` if the OU is wrong.

---

## Feature 4 — Import Master OU structure into IaC state

This is independent of a migration and is how FleetMarshal **maintains** the Master org going forward.

### Why Terraform first

The policies repo already uses per-org Terraform (`organizations/{org_id}/`, S3 state `orgs/{org_id}/terraform.tfstate`, lock table `fleetmarshal-tf-locks`). CloudFormation `AWS::Organizations::Account` is for **creating** accounts, not a good import of an existing tree. OU import is possible in both, but Terraform `import` + existing GitOps pipeline is the shorter path.

### Proposed layout (policies repo)

```
organizations/{masterOrgId}/
  main.tf              # already exists (SCP toggles)
  terraform.tfvars
  org_structure.tf     # NEW: aws_organizations_organizational_unit graph
  org_structure.tfvars # landing OUs, parent IDs, names
  imported.tf          # terraform import blocks / moved blocks
```

Rules:

- Manage **OUs and policy attachments**, not account lifecycle.
- If an `aws_organizations_account` resource is used for MoveAccount, set `close_on_deletion = false` and never destroy it from this pipeline.
- `terraform import` each existing OU by id (`ou-xxxx`). Root is data source `data.aws_organizations_organization`.
- Generate `org_structure.tf` from the live tree (`build_tree` output) so the first PR is a no-op plan.

### CloudFormation (optional export)

Emit `org-structure.yaml` (`AWS::Organizations::OrganizationalUnit` with parent IDs) for customers who refuse Terraform. **Do not** make CFN the write-path in v1; drift vs GitOps would split-brain. Document as export-only.

### API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/organization/{connectionId}/iac/import` | Generate files + `terraform import` PR in `fleetmarshal-policies` |
| `GET` | `/organization/{connectionId}/iac/status` | Reuse pipeline status pattern (`GET /policy/status/{orgId}`) |

Mark the connection `iacManaged: true` after the first successful apply.

---

## Feature 5 — Frontend module to view / edit Master OU structure

Promote the read-only `OrgTree` on Details into **Org Structure** (`/org-structure` or a Details tab **Edit structure** visible when `connection.role === 'master'` and `iacManaged`).

### Read

- Live refresh (`?refresh=true`)
- Show policy attachment badges (SCP count per OU) once Feature 1 inventory exists

### Edits (all GitOps, never silent AWS)

| Action | Result |
|---|---|
| Create OU | Change `org_structure.tf` + apply PR/auto |
| Rename OU | `UpdateOrganizationalUnit` via TF |
| Move OU | Recreate under the new parent + `MoveAccount` children (no `MoveOrganizationalUnit` API; MBA-only) |
| Move account | `MoveAccount` via TF or a dedicated execute API |
| Delete OU | Only if empty; blocked otherwise |

No drag-and-drop in v1 if it is unreliable; explicit “Move to…” is enough. Drag-and-drop can be v1.1.

Every mutation writes audit + pipeline status (`PipelineStatus.jsx`).

---

## IAM changes (blocking)

`infrastructure/fleetmarshal-mgmt-role.yaml` (and `frontend/public/cf/fleetmarshal-mgmt-role.yaml`) today can **read** org structure and create/attach SCPs, but **cannot** adopt accounts or edit OUs.

Add a new policy `FleetMarshalOrgAdoption` (Master connection only; source needs a subset):

**Source management role**

- `organizations:ListParents`
- `organizations:ListHandshakesForOrganization`
- `organizations:DescribeHandshake`
- `organizations:RemoveAccountFromOrganization`
- `organizations:UpdatePolicy` / `DetachPolicy` (only to clear `LEAVE_DENIED` — gate in UI, never silent)

**Master management role**

- All of the above plus
- `organizations:CreateOrganizationalUnit`
- `organizations:UpdateOrganizationalUnit` (rename only)
- `organizations:DeleteOrganizationalUnit`
- `organizations:MoveAccount`
- `organizations:InviteAccountToOrganization`
- `organizations:CreatePolicy` (already present)

There is **no** `organizations:MoveOrganizationalUnit` action. OU structure writes stay on the MBA; AWS does not allow delegating them to a member account ([DELEGATED_ORG_ADMIN.md](./DELEGATED_ORG_ADMIN.md)).

`AcceptHandshake` for type `INVITE` is **member-account-only**. Putting it on the MBA role does not accept join invitations. MBA `AcceptHandshake` is only for MBA handshake types (`APPROVE_ALL_FEATURES`, `TRANSFER_RESPONSIBILITY`).

Keep these **off** the default connect template until the user enables Adoption, **or** ship them in the template behind a CloudFormation parameter `EnableAdoption=false`. Prefer a parameter so existing stacks can update without surprise.

Member role (`FleetMarshal-SecurityRemediation`): optional `organizations:AcceptHandshake` for the API accept path (Path C).

---

## Data model

### Connection extras

```
role: standalone | master | source
iacManaged: bool
landingOuId: string | null
```

One Master per tenant (enforce on `PUT`).

### New table `fleetmarshal-adoption-plans-{stage}`

```
planId (PK)
tenantId
masterConnectionId
sourceConnectionId
status: discovering | ready | blocked | preparing | executing | completed | failed | cancelled
scope: { type: org|accounts, accountIds[] }
mapping: { sourceOuId: destOuId, landingOuId, landingOuName }
mode: quarantine | mirror-source | inherit-master
waves: [{ id, accountIds, status }]
findingsSummary: { blocker, high, medium }
createdAt, updatedAt, createdBy
```

Events can live as `SK` items on the same table (`EVENT#{ts}`) or in the existing audit table with `category: adoption`.

---

## Phased delivery

| Phase | Ships | Depends on |
|---|---|---|
| **A — Discover & findings** | Dual-connect, live tree refresh, policy inventory, disruption UI, no AWS writes | Mgmt role read APIs (mostly already present) + `DescribePolicy` per target |
| **B — Master OU IaC + editor** | Import live OUs into `fleetmarshal-policies`, Org Structure UI for create/rename/move OU | Policies repo, `SERVERLESS` GitOps already used by `/policy/apply` |
| **C — Landing OU + mapping** | Create landing OU, recreate source OUs, save plan mapping | Phase B + CreateOrganizationalUnit |
| **D — Account import waves** | Single / multi / full-org execute, handshake polling, MoveAccount | Phase A findings must be empty of blockers |
| **E — Policy mirror (optional)** | Recreate source SCPs in Master and attach to mapped OUs | Phase D |

Do **not** start D before A: moving accounts without disruption analysis is how this feature becomes destructive.

---

## Mapping onto current code

| Existing | Reuse |
|---|---|
| `POST /connections` + Onboarding/Connections | Prerequisite: both orgs connected |
| `organization.build_tree` / `cachedOrgTree` | Extend with `refresh`; add policy attachments on nodes |
| `Details.jsx` `OrgTree` | Extract component; add selection + dual pane |
| `aws_lib.ensure_scp_exists` / `AttachPolicy` | Mirror-source mode only, **after** join |
| `git_client.scaffold_org` / `commit_policy_update` | Phase B `org_structure.tf` commits and PRs |
| `PipelineStatus.jsx` / `/policy/status/{orgId}` | Same UX for IaC import and OU edits |
| `common/audit.py` | `adoption_*` actions |
| `isControlTower` on connection | Finding `CT_ENROLLED`; skip auto-execute |
| Trial `maxOrganizations` | Adoption requires ≥2 connections → **Pro** only |

---

## Risks

- **Wrong handshake sequence** against current Organizations APIs — spike this in a sandbox with two tiny orgs before UI polish.
- **Terraform destroying accounts** — ban `close_on_deletion=true`; code-review GitHub Action on `org_structure.tf`.
- **Master root SCPs already broad** — even `quarantine` cannot stop **root**-attached SCPs from applying on join. The UI must list Master **root** SCPs as unavoidable inheritance.
- **Split-brain** if someone also edits OUs in the AWS console — scheduled drift (policies repo already envisioned `scheduled-drift.yml`).
- **Source org FullAWSAccess + custom Deny** — analysis must expand `aws:PrincipalOrgID` / condition keys, not only `Action`.
- **Email handshake delays** — waves must be resumable; do not hold a Lambda for 15 minutes. Worker + DynamoDB status, same pattern as `scan_worker`.

---

## Open questions for product

1. Is the Master org always a Control Tower landing zone? If yes, Phase D should integrate `unmanage` / Account Factory instead of raw `MoveAccount`.
2. Should quarantine deny **all** new resource creation, or only org-leave? (Security vs “apps keep running.”)
3. Who accepts invitations — automation via member role, or a human in the member account?
4. After the last member leaves, does FleetMarshal offer a **guided source-org decommission** (docs only vs `decommission_org` in `git_client.py`)?
5. Billing: imported accounts count toward `maxAccounts` / Stripe `aws_accounts` meter immediately on join?

---

## Acceptance criteria (v1 = Phases A–D)

- Admin can designate one connected org as Master and another as Source.
- Discover refreshes live structure and lists every SCP/RCP/etc. attachment for both orgs.
- Findings include at least `LEAVE_DENIED`, `NEW_DENY_INHERIT`, `COVERAGE_GAP`, `MGMT_ACCOUNT`, `CT_ENROLLED`.
- Blockers prevent Execute.
- Landing OU is created in Master; source OU names can be recreated under it.
- User can import one account, a set, or all non-management accounts.
- Management account is never in a wave.
- Master OU tree can be imported to Terraform state without changing AWS (empty plan).
- Admin can create and rename an OU from the UI via GitOps.
- Audit log records discover, prepare, each account move, and OU edits.
- No existing scan/remediation/policy-apply behavior changes when the feature is unused.
