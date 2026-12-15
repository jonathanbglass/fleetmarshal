# Delegated administration of OUs — research and pattern

**Status:** Research complete (2026-08-27)  
**Verdict:** AWS does **not** support delegated administration of Organizational Unit **structure**.  
**Related:** [ORG_ADOPTION.md](./ORG_ADOPTION.md)

---

## 1. Question

Can FleetMarshal run org adoption and the Org Structure UI from a **member** account (Security / Shared Services) so the management account (MBA) stays empty, per AWS multi-account guidance?

Today FleetMarshal assumes the MBA `FleetMarshalRole` for OU reads and, behind `EnableAdoption`, OU writes (`CreateOrganizationalUnit`, `MoveAccount`, invite/remove).

## 2. Verdict

**No.** There is no documented Organizations path — resource-based delegation, service delegated administrator, or Control Tower product API — that lets a member account call OU CRUD or account-move/invite APIs.

What **is** supported from a member account is **policy** administration (create/update/attach/detach SCPs, RCPs, and other org policy types **to** OUs/accounts/root), plus list/describe of the tree. That is not OU structure management.

**Product impact (locked):**

- Keep `EnableAdoption` write APIs on the **MBA** `FleetMarshalRole`. Do not promise “run OU adoption from a delegated admin account.”
- Optionally (later) assume a **policy-delegated member role** for SCP/RCP GitOps so policy apply does not need to live in the MBA. Path B below. Not required for §9 Phases A–D.
- There is no `organizations:MoveOrganizationalUnit` API. Product “move OU” means recreate the OU under a new parent and `MoveAccount` children (MBA-only). CloudFormation can replace `ParentId` only after the OU is emptied; that is still not a move API and still MBA-only.

## 3. Three mechanisms (do not mix)

| Mechanism | What it covers | OU create / rename / delete / `MoveAccount` / invite? |
|---|---|---|
| **Service delegated administrator** (`RegisterDelegatedAdministrator` + service principal) | GuardDuty, Security Hub, CloudTrail, IAM Identity Center, Account Management (`account.amazonaws.com`), etc. Grants that **service’s** org-wide admin plus Organizations **read**. | **No.** Account Management delegated admin can call `account` APIs (contacts, regions, CloseAccount in org mode) — not OU tree APIs. |
| **Organizations resource-based delegation policy** (`PutResourcePolicy`; console “Delegated administrator for AWS Organizations”) | Policy CRUD + attach/detach + Enable/DisablePolicyType + list/describe tree + tag. | **No.** Putting `organizations:CreateOrganizationalUnit` in the resource policy fails: *“This resource-based policy contains an unsupported action.”* ([re:Post](https://repost.aws/questions/QUZ0ORr0QRR8q4LaVZDn-wEQ/delegated-administrative-policy-error-to-add-createorganisationalunit)) |
| **OU / account structure APIs** | `CreateOrganizationalUnit`, `UpdateOrganizationalUnit`, `DeleteOrganizationalUnit`, `MoveAccount`, `InviteAccountToOrganization`, `RemoveAccountFromOrganization`, `CreateAccount`, `RegisterDelegatedAdministrator` | **Management account only.** |

### 3.1 Structure APIs — management account only

[API operations by account type](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_reference_actions-by-account.html) (retrieved 2026-08-27) lists these under **“Operations you can call from only the organization's management account”**:

- `CreateOrganizationalUnit`, `UpdateOrganizationalUnit`, `DeleteOrganizationalUnit`
- `MoveAccount`
- `InviteAccountToOrganization`, `RemoveAccountFromOrganization`
- `CreateAccount`, `CreateOrganization`, `DeleteOrganization`
- `RegisterDelegatedAdministrator` / `DeregisterDelegatedAdministrator`
- `EnableAWSServiceAccess` / `DisableAWSServiceAccess`, `EnableAllFeatures`

Each matching API page repeats “You can only call this operation from the management account.” Examples:

- [CreateOrganizationalUnit](https://docs.aws.amazon.com/organizations/latest/APIReference/API_CreateOrganizationalUnit.html)
- [UpdateOrganizationalUnit](https://docs.aws.amazon.com/organizations/latest/APIReference/API_UpdateOrganizationalUnit.html) (rename only; parent does not change)
- [MoveAccount](https://docs.aws.amazon.com/organizations/latest/APIReference/API_MoveAccount.html)
- [InviteAccountToOrganization](https://docs.aws.amazon.com/organizations/latest/APIReference/API_InviteAccountToOrganization.html)

The IAM action list for Organizations ([Service Authorization Reference](https://docs.aws.amazon.com/service-authorization/latest/reference/list_organizations.html), retrieved 2026-08-27) has **no** `MoveOrganizationalUnit` action.

### 3.2 Resource-based delegation — policy + describe/list only

[Create a resource-based delegation policy](https://docs.aws.amazon.com/organizations/latest/userguide/orgs-policy-delegate.html) (retrieved 2026-08-27) **supported actions**:

`AttachPolicy`, `CreatePolicy`, `DeletePolicy`, `UpdatePolicy`, `DetachPolicy`, `EnablePolicyType`, `DisablePolicyType`, `Describe*` (`Account`, `CreateAccountStatus`, `EffectivePolicy`, `Handshake`, `Organization`, `OrganizationalUnit`, `Policy`, `ResourcePolicy`), `List*` (accounts, children, OUs, parents, policies, roots, tags, handshakes, delegated admins, …), `TagResource`, `UntagResource`.

**Not** on that list: `CreateOrganizationalUnit`, `UpdateOrganizationalUnit`, `DeleteOrganizationalUnit`, `MoveAccount`, `InviteAccountToOrganization`, `RemoveAccountFromOrganization`, `CreateAccount`, `AcceptHandshake`, `LeaveOrganization`.

Effective 2026-06-30, Organizations rejects `NotAction` / `NotResource` in these resource policies. Sample policies must use an explicit `Action` allowlist.

IAM on the member-account principal is **also** required. The org resource policy is the org-level allow; without matching identity-based IAM, calls still fail.

### 3.3 Control Tower / AFT / Account Factory

These are **product** workflows, not Organizations API delegation:

- Account Factory can be **shared via Service Catalog** so a team in a member account provisions **new** accounts into **existing** registered OUs. That does not create OUs, reparent OUs, or invite an account from another organization.
- AFT / CfCT still drive Control Tower from a pipeline that ultimately uses management-account Control Tower permissions.
- FleetMarshal adoption is raw Organizations APIs against **existing** accounts in a **source org**. Control Tower sharing does not replace `EnableAdoption` on the MBA role.

Do not market Control Tower Account Factory sharing as “delegated OU admin.”

### 3.4 Handshake split (adoption execute)

| API | Who can call it |
|---|---|
| `InviteAccountToOrganization` | MBA only |
| `RemoveAccountFromOrganization` | MBA only (source org’s MBA, for the preferred “org-admin” leave path) |
| `LeaveOrganization` | **Member account** only |
| `AcceptHandshake` type `INVITE` | **Invited member account** only |
| `AcceptHandshake` types `APPROVE_ALL_FEATURES` / `TRANSFER_RESPONSIBILITY` | MBA only |

`organizations:AcceptHandshake` on the MBA `FleetMarshalRole` does **not** accept join invitations. The API accept path needs `organizations:AcceptHandshake` on the **member** role (`FleetMarshal-SecurityRemediation`) in the invited account, which [ORG_ADOPTION.md](./ORG_ADOPTION.md) already notes as optional.

## 4. Pattern: split trust (what AWS actually allows)

Use **three paths**. Path A is required for §9. Path B is optional hardening so GitOps policy apply can leave the MBA. Path C is required only if we auto-accept invites instead of using source `RemoveAccountFromOrganization` + human accept.

```
                    FleetMarshal Lambdas
                     (platform account)
                            │
          ┌─────────────────┼─────────────────┐
          │ AssumeRole      │ AssumeRole      │ chained AssumeRole
          ▼                 ▼                 ▼
   Path A — MBA        Path B — member   Path C — invited member
   FleetMarshalRole    OrgPolicyRole     FleetMarshal-SecurityRemediation
   (required, §9)      (optional GitOps) (optional auto-accept)
          │                 │                 │
          │ CreateOU        │ CreatePolicy    │ AcceptHandshake (INVITE)
          │ UpdateOU        │ AttachPolicy    │ LeaveOrganization
          │ DeleteOU        │ DetachPolicy    │
          │ MoveAccount     │ UpdatePolicy    │
          │ Invite/Remove   │ (to OUs)        │
          │ List/Describe   │ List/Describe   │
```

### Path A — Structure (MBA `FleetMarshalRole`, required)

**When:** Org Structure UI, landing-OU prepare, wave execute (`MoveAccount`, invite/remove), `LEAVE_DENIED` detach on the **source** MBA.

**IAM:** existing `EnableAdoption=true` `FleetMarshalOrgAdoption` policy, minus the non-existent `MoveOrganizationalUnit` action.

**Onboarding copy:** “Adoption writes (create OUs, move/invite accounts) must run in the **management account**. AWS does not allow delegating those APIs to a member account. Policy attach to OUs can be delegated separately.”

Do not add a second connection for “OU delegated admin.” There is nothing to assume.

### Path B — Policies (member `FleetMarshal-OrgPolicyRole`, optional, later)

**When:** SCP/RCP GitOps (`/policy/apply`, mirror-source attachments) should not use MBA credentials.

**Customer setup (two steps, both required):**

1. **From the MBA**, `organizations:PutResourcePolicy` naming the Security / Shared Services account as `Principal`, with an explicit action allowlist (section 5).
2. **In that member account**, deploy a role FleetMarshal can assume (same External ID pattern as `FleetMarshalRole`) whose identity policy allows those same `organizations:*` policy actions.

**Routing rule for a future implementation:**

| Operation | Session |
|---|---|
| `CreateOrganizationalUnit`, `UpdateOrganizationalUnit`, `DeleteOrganizationalUnit`, `MoveAccount`, `InviteAccountToOrganization`, `RemoveAccountFromOrganization` | Always Path A (MBA) |
| `CreatePolicy`, `UpdatePolicy`, `DeletePolicy`, `AttachPolicy`, `DetachPolicy`, `EnablePolicyType` | Path B if `connection.orgPolicyRoleArn` is set **and** a probe (`DescribeOrganization` from that role) succeeds; else Path A |
| Tree list/describe | Either; prefer Path A today (already cached on the connection) |
| `AcceptHandshake` (`INVITE`) | Path C only |

Store on the connection (when implemented):

```
orgPolicyRoleArn: arn:aws:iam::<member>:role/FleetMarshal-OrgPolicyRole | null
orgPolicyDelegation: none | pending | verified
```

`verified` = AssumeRole + `DescribeOrganization` + a dry `ListPolicies` from Path B. Fail closed to Path A with a banner: “Policy-delegated role not verified; using management-account role.”

**Do not** implement Path B in this research change. Default GitOps continues to use Path A (`FleetMarshalOrganizationsRemediation` on the MBA role already has Create/Attach/Detach policy).

### Path C — Invite accept (member scan role, optional)

Only if execute auto-accepts `INVITE` handshakes. Add `organizations:AcceptHandshake` to `FleetMarshal-SecurityRemediation` (member template), chained-assume from Path A, call `AcceptHandshake` in **us-east-1**. If the member role is missing or unreachable, the UI already has the human-accept fallback.

## 5. Sample resource-based delegation policy (Path B)

Replace `MANAGEMENT_ACCOUNT_ID`, `ORG_ID`, `ROOT_ID`, `DELEGATE_ACCOUNT_ID`. Attach from the MBA. Do not use `NotAction` / `NotResource`.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "FleetMarshalOrgPolicyDelegate",
      "Effect": "Allow",
      "Principal": {
        "AWS": "arn:aws:iam::DELEGATE_ACCOUNT_ID:root"
      },
      "Action": [
        "organizations:DescribeOrganization",
        "organizations:DescribeOrganizationalUnit",
        "organizations:DescribeAccount",
        "organizations:DescribePolicy",
        "organizations:DescribeEffectivePolicy",
        "organizations:DescribeResourcePolicy",
        "organizations:ListRoots",
        "organizations:ListAccounts",
        "organizations:ListAccountsForParent",
        "organizations:ListOrganizationalUnitsForParent",
        "organizations:ListChildren",
        "organizations:ListParents",
        "organizations:ListPolicies",
        "organizations:ListPoliciesForTarget",
        "organizations:ListTargetsForPolicy",
        "organizations:CreatePolicy",
        "organizations:UpdatePolicy",
        "organizations:DeletePolicy",
        "organizations:AttachPolicy",
        "organizations:DetachPolicy",
        "organizations:EnablePolicyType",
        "organizations:DisablePolicyType"
      ],
      "Resource": [
        "arn:aws:organizations::MANAGEMENT_ACCOUNT_ID:root/o-ORG_ID/ROOT_ID",
        "arn:aws:organizations::MANAGEMENT_ACCOUNT_ID:ou/o-ORG_ID/*",
        "arn:aws:organizations::MANAGEMENT_ACCOUNT_ID:account/o-ORG_ID/*",
        "arn:aws:organizations::MANAGEMENT_ACCOUNT_ID:organization/policy/*"
      ]
    }
  ]
}
```

Narrow later with `Condition.StringLikeIfExists.organizations:PolicyType` (`SERVICE_CONTROL_POLICY`, `RESOURCE_CONTROL_POLICY`, …) if a tenant should not manage every policy type.

## 6. Sample Path B role (not shipped)

Identity policy in the delegated member account; trust FleetMarshal’s platform account + External ID (same shape as `FleetMarshalRole`). **Do not** put this in `infra/`.

```yaml
# Design-only. Do not add to the Lambda stack.
FleetMarshalOrgPolicyRole:
  Type: AWS::IAM::Role
  Properties:
    RoleName: FleetMarshal-OrgPolicyRole
    AssumeRolePolicyDocument:
      Version: '2012-10-17'
      Statement:
        - Effect: Allow
          Principal:
            AWS: !Sub 'arn:aws:iam::${FleetMarshalAccountId}:root'
          Action: 'sts:AssumeRole'
          Condition:
            StringEquals:
              'sts:ExternalId': !Ref ExternalId
    Policies:
      - PolicyName: OrgPolicyActions
        PolicyDocument:
          Version: '2012-10-17'
          Statement:
            - Effect: Allow
              Action:
                - organizations:DescribeOrganization
                - organizations:DescribeOrganizationalUnit
                - organizations:DescribeAccount
                - organizations:DescribePolicy
                - organizations:ListRoots
                - organizations:ListAccounts
                - organizations:ListAccountsForParent
                - organizations:ListOrganizationalUnitsForParent
                - organizations:ListChildren
                - organizations:ListParents
                - organizations:ListPolicies
                - organizations:ListPoliciesForTarget
                - organizations:ListTargetsForPolicy
                - organizations:CreatePolicy
                - organizations:UpdatePolicy
                - organizations:DeletePolicy
                - organizations:AttachPolicy
                - organizations:DetachPolicy
                - organizations:EnablePolicyType
              Resource: '*'
```

## 7. What we will not do

- Will not add a “delegated OU admin” connection type or hide `EnableAdoption` on the MBA.
- Will not call `CreateOrganizationalUnit` / `MoveAccount` / `InviteAccountToOrganization` from any member role.
- Will not treat Account Factory sharing as a substitute for Path A.
- Will not use `NotAction` in an org resource policy.

## 8. Sources (retrieved 2026-08-27)

- [API operations by account type](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_reference_actions-by-account.html)
- [Delegated administrator for AWS Organizations](https://docs.aws.amazon.com/organizations/latest/userguide/orgs_delegate_policies.html)
- [Create a resource-based delegation policy](https://docs.aws.amazon.com/organizations/latest/userguide/orgs-policy-delegate.html) (supported action list)
- [CreateOrganizationalUnit](https://docs.aws.amazon.com/organizations/latest/APIReference/API_CreateOrganizationalUnit.html), [MoveAccount](https://docs.aws.amazon.com/organizations/latest/APIReference/API_MoveAccount.html), [InviteAccountToOrganization](https://docs.aws.amazon.com/organizations/latest/APIReference/API_InviteAccountToOrganization.html), [AcceptHandshake](https://docs.aws.amazon.com/organizations/latest/APIReference/API_AcceptHandshake.html)
- [Actions, resources, and condition keys for AWS Organizations](https://docs.aws.amazon.com/service-authorization/latest/reference/list_organizations.html)
- [Enable a delegated admin for Account Management](https://docs.aws.amazon.com/accounts/latest/reference/using-orgs-delegated-admin.html) (`account.amazonaws.com` ≠ OU admin)
- [re:Post: unsupported `CreateOrganizationalUnit` in delegation policy](https://repost.aws/questions/QUZ0ORr0QRR8q4LaVZDn-wEQ/delegated-administrative-policy-error-to-add-createorganisationalunit)
