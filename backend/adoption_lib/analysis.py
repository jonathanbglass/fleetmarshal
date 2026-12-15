"""
Pure analysis helpers for organization adoption.

No boto3. Unit-testable: tree walking, SCP disruption findings,
OU mapping, remediation steps, and Terraform generation.
"""
import json
import re


POLICY_TYPES = (
    'SERVICE_CONTROL_POLICY',
    'RESOURCE_CONTROL_POLICY',
    'TAG_POLICY',
    'BACKUP_POLICY',
    'AISERVICES_OPT_OUT_POLICY',
    'BEDROCK_POLICY',
    'DECLARATIVE_POLICY_EC2',
)

LEAVE_ACTIONS = frozenset({
    '*',
    'organizations:*',
    'organizations:LeaveOrganization',
})
INVITE_ACTIONS = frozenset({
    '*',
    'organizations:*',
    'organizations:InviteAccountToOrganization',
    'organizations:AcceptHandshake',
    'organizations:EnableHandshake',
})
REGION_CONDITION_KEYS = frozenset({
    'aws:RequestedRegion',
    'aws:RequestedRegion'.lower(),
})


def walk_nodes(structure):
    for node in structure or []:
        yield node
        yield from walk_nodes(node.get('children') or [])


def find_node(structure, node_id):
    for node in walk_nodes(structure):
        if node.get('id') == node_id:
            return node
    return None


def accounts_in(structure):
    return [n for n in walk_nodes(structure) if n.get('type') == 'ACCOUNT']


def ous_in(structure):
    return [n for n in walk_nodes(structure) if n.get('type') in ('ROOT', 'OU')]


def parent_map(structure, parent_id=None, acc=None):
    if acc is None:
        acc = {}
    for node in structure or []:
        acc[node['id']] = parent_id
        parent_map(node.get('children') or [], node['id'], acc)
    return acc


def ancestors(node_id, parents):
    chain = []
    current = parents.get(node_id)
    while current:
        chain.append(current)
        current = parents.get(current)
    return chain


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def statements_of(policy):
    content = policy.get('content')
    if isinstance(content, str):
        try:
            content = json.loads(content)
        except (TypeError, ValueError):
            return []
    if not isinstance(content, dict):
        return []
    return _as_list(content.get('Statement'))


def actions_of(statement):
    return [str(a) for a in _as_list(statement.get('Action') or statement.get('NotAction'))]


def resources_of(statement):
    return [str(r) for r in _as_list(statement.get('Resource') or '*')]


def is_aws_managed(policy):
    if policy.get('awsManaged'):
        return True
    name = (policy.get('name') or '').lower()
    return name in ('fullawsaccess', 'rcpfullawsaccess')


def is_deny(statement):
    return str(statement.get('Effect', '')).lower() == 'deny'


def denies_any(statement, action_set):
    if not is_deny(statement):
        return False
    return any(a in action_set for a in actions_of(statement))


def is_full_star_deny(statement):
    if not is_deny(statement):
        return False
    actions = actions_of(statement)
    resources = resources_of(statement)
    return '*' in actions and '*' in resources


def is_region_lock(statement):
    if not is_deny(statement):
        return False
    condition = statement.get('Condition') or {}
    for op, keys in condition.items():
        if not isinstance(keys, dict):
            continue
        if not str(op).startswith('StringNotEquals'):
            continue
        for key in keys:
            if key in ('aws:RequestedRegion', 'aws:requestedregion') or key.lower() == 'aws:requestedregion':
                return True
    return False


def normalize_deny(statement):
    return json.dumps({
        'Effect': 'Deny',
        'Action': sorted(actions_of(statement)),
        'Resource': sorted(resources_of(statement)),
        'Condition': statement.get('Condition') or {},
    }, sort_keys=True)


def policies_by_id(snapshot):
    return {p['id']: p for p in snapshot.get('policies') or [] if p.get('id')}


def attachments_for_target(snapshot, target_id, policy_type=None):
    out = []
    for att in snapshot.get('attachments') or []:
        if att.get('targetId') != target_id:
            continue
        if policy_type and att.get('policyType') != policy_type:
            continue
        out.append(att)
    return out


def inherited_policy_ids(snapshot, node_id, policy_type='SERVICE_CONTROL_POLICY'):
    parents = parent_map(snapshot.get('structure') or [])
    chain = [node_id] + ancestors(node_id, parents)
    ids = []
    seen = set()
    for target in chain:
        for att in attachments_for_target(snapshot, target, policy_type):
            pid = att.get('policyId')
            if pid and pid not in seen:
                seen.add(pid)
                ids.append(pid)
    return ids


def inherited_denies(snapshot, node_id):
    by_id = policies_by_id(snapshot)
    denies = []
    for pid in inherited_policy_ids(snapshot, node_id):
        policy = by_id.get(pid) or {}
        if is_aws_managed(policy):
            continue
        for stmt in statements_of(policy):
            if is_deny(stmt):
                denies.append({'policyId': pid, 'policyName': policy.get('name'), 'statement': stmt})
    return denies


def root_id(structure):
    for node in structure or []:
        if node.get('type') == 'ROOT':
            return node.get('id')
    if structure:
        return structure[0].get('id')
    return None


def eligible_accounts(source_snapshot, mgmt_account_id=None):
    """Member accounts that can theoretically migrate (excludes management)."""
    out = []
    for acc in accounts_in(source_snapshot.get('structure') or []):
        if mgmt_account_id and acc.get('id') == mgmt_account_id:
            continue
        out.append(acc)
    return out


def analyze_adoption(master_snapshot, source_snapshot, *,
                     selected_account_ids=None, mode='quarantine',
                     master_is_control_tower=False, source_is_control_tower=False,
                     source_mgmt_account_id=None,
                     master_adoption_iam=True, source_adoption_iam=True):
    """
    Return a list of finding dicts:
      {id, severity, accountId?, targetId?, title, detail, code}
    """
    findings = []
    source_structure = source_snapshot.get('structure') or []
    master_structure = master_snapshot.get('structure') or []
    source_mgmt = source_mgmt_account_id or source_snapshot.get('managementAccountId')
    selected = set(selected_account_ids) if selected_account_ids else {
        a['id'] for a in eligible_accounts(source_snapshot, source_mgmt)
    }

    iam_detail = (
        "Update CloudFormation stack FleetMarshal-MgmtRole in that management account, "
        "set EnableAdoption=true, then re-run discover. Read-only scans work without this; "
        "CreateOrganizationalUnit / InviteAccount / MoveAccount do not."
    )
    if master_adoption_iam is False:
        findings.append({
            'code': 'ADOPTION_IAM_MISSING',
            'severity': 'blocker',
            'title': 'Master management role is missing adoption IAM',
            'detail': iam_detail,
        })
    if source_adoption_iam is False:
        findings.append({
            'code': 'ADOPTION_IAM_MISSING',
            'severity': 'blocker',
            'title': 'Source management role is missing adoption IAM',
            'detail': iam_detail,
        })

    if source_is_control_tower:
        findings.append({
            'code': 'CT_ENROLLED',
            'severity': 'high',
            'title': 'Source organization is Control Tower managed',
            'detail': 'Enrolled accounts need unmanage before leave/join. Auto-execute will skip them.',
        })
    if master_is_control_tower:
        findings.append({
            'code': 'CT_ENROLLED',
            'severity': 'high',
            'title': 'Master organization is Control Tower managed',
            'detail': 'Imported accounts will not be enrolled automatically. Re-enroll via Account Factory after join.',
        })

    master_root = root_id(master_structure)
    master_root_denies = inherited_denies(master_snapshot, master_root) if master_root else []
    master_deny_keys = {normalize_deny(d['statement']) for d in master_root_denies}

    for acc in accounts_in(source_structure):
        acc_id = acc.get('id')
        if source_mgmt and acc_id == source_mgmt:
            severity = 'blocker' if acc_id in selected else 'info'
            findings.append({
                'code': 'MGMT_ACCOUNT',
                'severity': severity,
                'accountId': acc_id,
                'accountName': acc.get('name'),
                'title': 'Source management account cannot join another organization',
                'detail': f"{acc.get('name') or acc_id} is the source management account and is excluded from every wave.",
            })
            continue
        if acc_id not in selected:
            continue

        if acc.get('reachable') is False:
            findings.append({
                'code': 'UNREACHABLE',
                'severity': 'medium',
                'accountId': acc_id,
                'accountName': acc.get('name'),
                'title': 'Member role is not assumable',
                'detail': 'Account can still be moved at the org level, but workload impact cannot be verified.',
            })

        source_denies = inherited_denies(source_snapshot, acc_id)
        source_deny_keys = {normalize_deny(d['statement']) for d in source_denies}

        for d in source_denies:
            stmt = d['statement']
            if denies_any(stmt, LEAVE_ACTIONS):
                findings.append({
                    'code': 'LEAVE_DENIED',
                    'severity': 'blocker',
                    'accountId': acc_id,
                    'accountName': acc.get('name'),
                    'targetId': d.get('policyId'),
                    'title': 'SCP denies organizations:LeaveOrganization',
                    'detail': f"Policy {d.get('policyName') or d.get('policyId')} blocks leaving the source org.",
                })
            if is_full_star_deny(stmt):
                findings.append({
                    'code': 'FULL_STAR_DENY',
                    'severity': 'blocker',
                    'accountId': acc_id,
                    'accountName': acc.get('name'),
                    'targetId': d.get('policyId'),
                    'title': 'Full Deny * on *',
                    'detail': f"Policy {d.get('policyName') or d.get('policyId')} denies all actions.",
                })
            if is_region_lock(stmt):
                findings.append({
                    'code': 'REGION_LOCK',
                    'severity': 'high',
                    'accountId': acc_id,
                    'accountName': acc.get('name'),
                    'targetId': d.get('policyId'),
                    'title': 'Region-lock SCP',
                    'detail': f"Policy {d.get('policyName') or d.get('policyId')} denies based on aws:RequestedRegion.",
                })

        if mode == 'inherit-master':
            for d in master_root_denies:
                key = normalize_deny(d['statement'])
                if key not in source_deny_keys:
                    findings.append({
                        'code': 'NEW_DENY_INHERIT',
                        'severity': 'high',
                        'accountId': acc_id,
                        'accountName': acc.get('name'),
                        'targetId': d.get('policyId'),
                        'title': 'Master root SCP Deny is not on this account today',
                        'detail': f"On join, {d.get('policyName') or d.get('policyId')} will newly deny actions. Heuristic, not Access Analyzer.",
                    })
        else:
            # Root SCPs still apply on join regardless of landing-OU quarantine.
            for d in master_root_denies:
                key = normalize_deny(d['statement'])
                if key not in source_deny_keys:
                    findings.append({
                        'code': 'NEW_DENY_INHERIT',
                        'severity': 'high' if mode != 'quarantine' else 'medium',
                        'accountId': acc_id,
                        'accountName': acc.get('name'),
                        'targetId': d.get('policyId'),
                        'title': 'Master root SCP will apply on join (cannot be quarantined)',
                        'detail': f"Organization root SCPs always inherit. {d.get('policyName') or d.get('policyId')} is not present on the account today.",
                    })

        if mode != 'mirror-source':
            for d in source_denies:
                key = normalize_deny(d['statement'])
                if key not in master_deny_keys and not is_aws_managed({'name': d.get('policyName')}):
                    if denies_any(d['statement'], LEAVE_ACTIONS):
                        continue
                    findings.append({
                        'code': 'COVERAGE_GAP',
                        'severity': 'medium',
                        'accountId': acc_id,
                        'accountName': acc.get('name'),
                        'targetId': d.get('policyId'),
                        'title': 'Source guardrail will not travel with the account',
                        'detail': f"{d.get('policyName') or d.get('policyId')} is not recreated in Master under mode '{mode}'.",
                    })

        for d in master_root_denies:
            if denies_any(d['statement'], INVITE_ACTIONS):
                findings.append({
                    'code': 'INVITE_DENIED',
                    'severity': 'blocker',
                    'accountId': acc_id,
                    'accountName': acc.get('name'),
                    'title': 'Master SCP may block organization handshakes',
                    'detail': f"Policy {d.get('policyName') or d.get('policyId')} denies invite/handshake APIs.",
                })

    # De-duplicate identical codes per account
    seen = set()
    unique = []
    for f in findings:
        key = (f['code'], f.get('accountId'), f.get('targetId'), f.get('title'))
        if key in seen:
            continue
        seen.add(key)
        unique.append(f)
    return unique


def summarize_findings(findings):
    summary = {'blocker': 0, 'high': 0, 'medium': 0, 'info': 0}
    for f in findings:
        sev = f.get('severity') or 'info'
        summary[sev] = summary.get(sev, 0) + 1
    return summary


def default_ou_mapping(source_structure, landing_ou_id):
    """Map each source OU id -> synthetic dest key (resolved at prepare time)."""
    mapping = {}
    for ou in ous_in(source_structure):
        if ou.get('type') == 'ROOT':
            mapping[ou['id']] = landing_ou_id
        else:
            mapping[ou['id']] = f"pending:{ou['id']}"
    return mapping


def _tf_name(prefix, raw_id, name):
    slug = re.sub(r'[^a-zA-Z0-9_]', '_', (name or raw_id or 'ou').lower())
    slug = re.sub(r'_+', '_', slug).strip('_') or 'ou'
    short = re.sub(r'[^a-zA-Z0-9]', '', raw_id or '')[-8:] or 'id'
    ident = f"{prefix}_{slug}_{short}"
    if ident[0].isdigit():
        ident = f"ou_{ident}"
    return ident


def generate_org_structure_tf(structure, org_id):
    """
    Generate Terraform that imports existing OUs (no account close).
    Empty terraform plan when state matches live AWS after import.
    """
    lines = [
        f'# Generated by FleetMarshal for {org_id}',
        '# Manages OU structure only. close_on_deletion must stay false if accounts are ever added.',
        '',
        'data "aws_organizations_organization" "this" {}',
        '',
        'locals {',
        '  root_id = data.aws_organizations_organization.this.roots[0].id',
        '}',
        '',
    ]
    import_blocks = []
    parents = parent_map(structure)
    resource_names = {}

    for node in ous_in(structure):
        if node.get('type') == 'ROOT':
            resource_names[node['id']] = None
            continue
        res = _tf_name('ou', node['id'], node.get('name'))
        resource_names[node['id']] = res
        parent = parents.get(node['id'])
        if parent and resource_names.get(parent):
            parent_ref = f'aws_organizations_organizational_unit.{resource_names[parent]}.id'
        else:
            parent_ref = 'local.root_id'
        name = (node.get('name') or 'OU').replace('\\', '\\\\').replace('"', '\\"')
        lines.append(f'resource "aws_organizations_organizational_unit" "{res}" {{')
        lines.append(f'  name      = "{name}"')
        lines.append(f'  parent_id = {parent_ref}')
        lines.append('}')
        lines.append('')
        import_blocks.append(
            f'import {{\n  to = aws_organizations_organizational_unit.{res}\n  id = "{node["id"]}"\n}}\n'
        )

    tf = '\n'.join(lines).rstrip() + '\n'
    imports = '\n'.join(import_blocks)
    return tf, imports


def generate_org_structure_cfn(structure, org_id):
    """Export-only CloudFormation for OUs (v1 write-path is Terraform)."""
    lines = [
        "AWSTemplateFormatVersion: '2010-09-09'",
        f'Description: FleetMarshal export of OU structure for {org_id} (read/export only).',
        'Resources:',
    ]
    parents = parent_map(structure)
    logical = {}
    for node in ous_in(structure):
        if node.get('type') == 'ROOT':
            continue
        lid = _tf_name('Ou', node['id'], node.get('name')).replace('_', '')
        lid = lid[0].upper() + lid[1:]
        logical[node['id']] = lid
        parent = parents.get(node['id'])
        parent_ref = f'!Ref {logical[parent]}' if parent in logical else '!Ref AWS::NoValue'
        # Root parent must be supplied by the customer; use a parameter for the live root.
        name = node.get('name') or 'OU'
        lines.append(f'  {lid}:')
        lines.append('    Type: AWS::Organizations::OrganizationalUnit')
        lines.append('    Properties:')
        lines.append(f'      Name: "{name}"')
        if parent in logical:
            lines.append(f'      ParentId: {parent_ref}')
        else:
            lines.append('      ParentId: !Ref RootId')
    if len(lines) == 3:
        lines.append('  # No OUs found under root')
    header = [
        'Parameters:',
        '  RootId:',
        '    Type: String',
        '    Description: Master organization root id (r-xxxx)',
        '',
    ]
    return '\n'.join(header + lines) + '\n'


QUARANTINE_SCP_NAME = 'orgadopt-quarantine-deny-leave'
QUARANTINE_SCP_DOCUMENT = {
    'Version': '2012-10-17',
    'Statement': [{
        'Sid': 'DenyLeaveOrganization',
        'Effect': 'Deny',
        'Action': 'organizations:LeaveOrganization',
        'Resource': '*',
    }],
}

MODE_NOTES = {
    'quarantine': (
        'Create a landing OU and attach a narrow SCP that only denies '
        'organizations:LeaveOrganization. Source guardrails are not copied. '
        'Destination root SCPs still apply the moment an account joins, because '
        'root policies cannot be quarantined.'
    ),
    'inherit-master': (
        'Create a landing OU and attach no extra SCP. Accounts inherit destination '
        'root SCPs immediately. Use this only after NEW_DENY_INHERIT findings are accepted.'
    ),
    'mirror-source': (
        'Recreate customer source policies in the destination under new policy IDs '
        'and attach them to the mapped OUs. AWS-managed policies are not copied. '
        'Policy IDs cannot move between organizations.'
    ),
}

_SEVERITY_RANK = {'info': 0, 'medium': 1, 'high': 2, 'blocker': 3}


def policy_denies_leave(policy):
    for stmt in statements_of(policy):
        if denies_any(stmt, LEAVE_ACTIONS):
            return True
    return False


def build_waves(source_snapshot, *, scope=None, source_is_control_tower=False,
                master_is_control_tower=False, control_tower_account_ids=None):
    """Group eligible member accounts into execute waves.

    The source management account is never included. When either organization is
    marked Control Tower managed, every account goes to a manual wave.
    """
    mgmt = (source_snapshot or {}).get('managementAccountId')
    scope = scope or {'type': 'org'}
    if scope.get('type') == 'accounts' and scope.get('accountIds'):
        wanted = set(scope['accountIds'])
        accs = [a for a in eligible_accounts(source_snapshot, mgmt) if a['id'] in wanted]
    else:
        accs = eligible_accounts(source_snapshot, mgmt)

    if source_is_control_tower or master_is_control_tower:
        return [{
            'id': 'wave-ct',
            'label': 'Control Tower (manual unmanage before migrate)',
            'accountIds': [a['id'] for a in accs],
            'status': 'needs_manual_ct',
        }]

    ct_specific = set(control_tower_account_ids or [])
    ct_ids, unreachable, rest = [], [], []
    for acc in accs:
        if acc['id'] in ct_specific:
            ct_ids.append(acc['id'])
        elif acc.get('reachable') is False:
            unreachable.append(acc['id'])
        else:
            rest.append(acc['id'])
    waves = []
    if rest:
        waves.append({
            'id': 'wave-1',
            'label': 'Member accounts',
            'accountIds': rest,
            'status': 'pending',
        })
    if unreachable:
        waves.append({
            'id': 'wave-2',
            'label': 'Unreachable (org-level move only)',
            'accountIds': unreachable,
            'status': 'pending',
        })
    if ct_ids:
        waves.append({
            'id': 'wave-ct',
            'label': 'Control Tower (manual unmanage before migrate)',
            'accountIds': ct_ids,
            'status': 'needs_manual_ct',
        })
    return waves


def dest_ou_for_account(structure, mapping, account_id, landing_ou_id):
    parents = parent_map(structure or [])
    parent = parents.get(account_id)
    mapped = (mapping or {}).get(parent) if parent else None
    if mapped and not str(mapped).startswith('pending:'):
        return mapped
    return landing_ou_id


def _policy_targets(snapshot, policy_id):
    return [
        att for att in (snapshot or {}).get('attachments') or []
        if att.get('policyId') == policy_id
    ]


def _impacts(source_snapshot, findings):
    mgmt = (source_snapshot or {}).get('managementAccountId')
    rows = {}
    for acc in accounts_in((source_snapshot or {}).get('structure') or []):
        is_mgmt = acc.get('id') == mgmt
        rows[acc['id']] = {
            'accountId': acc.get('id'),
            'accountName': acc.get('name'),
            'managementAccount': is_mgmt,
            'codes': [],
            'highestSeverity': 'info',
            'summary': 'Excluded from every wave. A management account cannot join another organization.' if is_mgmt else 'No extra findings.',
        }
    for finding in findings or []:
        acc_id = finding.get('accountId')
        if not acc_id or acc_id not in rows:
            continue
        row = rows[acc_id]
        code = finding.get('code')
        if code and code not in row['codes']:
            row['codes'].append(code)
        if _SEVERITY_RANK.get(finding.get('severity'), 0) > _SEVERITY_RANK.get(row['highestSeverity'], 0):
            row['highestSeverity'] = finding.get('severity')
        row['summary'] = ', '.join(row['codes']) if row['codes'] else row['summary']
    return list(rows.values())


def build_remediation(master_snapshot, source_snapshot, findings, *,
                      mode='quarantine', mapping=None, landing_ou_name='Imported'):
    """SCP map and the CreatePolicy / AttachPolicy / detach steps a report should list.

    This does not call AWS. mirror-source entries carry the policy document so an
    operator can review it before any CreatePolicy call.
    """
    mapping = mapping or {}
    actions = []
    scp_map = []
    by_id = policies_by_id(source_snapshot or {})

    if mode == 'quarantine':
        actions.append({
            'api': 'CreatePolicy',
            'policyName': QUARANTINE_SCP_NAME,
            'policyType': 'SERVICE_CONTROL_POLICY',
            'required': True,
            'document': QUARANTINE_SCP_DOCUMENT,
            'note': 'Narrow quarantine SCP. Denies organizations:LeaveOrganization only. It does not deny workload APIs.',
        })
        actions.append({
            'api': 'AttachPolicy',
            'policyName': QUARANTINE_SCP_NAME,
            'targetId': landing_ou_name,
            'required': True,
            'note': 'Attach to the destination landing OU after CreatePolicy returns a new policy ID.',
        })

    for pid, policy in by_id.items():
        targets = _policy_targets(source_snapshot, pid)
        entry = {
            'sourcePolicyId': pid,
            'name': policy.get('name'),
            'type': policy.get('type'),
            'awsManaged': bool(is_aws_managed(policy)),
            'targets': [
                {'targetId': t.get('targetId'), 'targetType': t.get('targetType')}
                for t in targets
            ],
            'recommendedAction': 'skip',
            'reason': '',
        }
        if is_aws_managed(policy):
            entry['reason'] = (
                'AWS-managed policy. It stays in the source organization. '
                'The destination organization has its own AWS-managed policies.'
            )
        elif policy_denies_leave(policy):
            entry['recommendedAction'] = 'detach-before-member-leave'
            entry['reason'] = (
                'Denies organizations:LeaveOrganization (or a wildcard that includes it). '
                'Detach it before a member account calls LeaveOrganization. '
                'RemoveAccountFromOrganization, called by the source management account, '
                'is not blocked by member SCPs.'
            )
            for target in targets:
                actions.append({
                    'api': 'DetachPolicy',
                    'when': 'before member LeaveOrganization',
                    'policyId': pid,
                    'policyName': policy.get('name'),
                    'targetId': target.get('targetId'),
                    'targetType': target.get('targetType'),
                    'required': False,
                    'note': 'Not required when the source management account calls RemoveAccountFromOrganization.',
                })
        elif mode == 'mirror-source':
            dest_targets = []
            for target in targets:
                mapped = mapping.get(target.get('targetId'))
                dest_targets.append(mapped or f"pending:{target.get('targetId')}")
            entry['recommendedAction'] = 'CreatePolicy'
            entry['destPolicyName'] = f"orgadopt-{(policy.get('name') or pid)}"[:128]
            entry['document'] = policy.get('content')
            entry['attachTo'] = dest_targets
            entry['reason'] = (
                'mirror-source recreates this policy in the destination. '
                'The new policy gets a new ID. Do not try to move the source policy ID.'
            )
            actions.append({
                'api': 'CreatePolicy',
                'policyName': entry['destPolicyName'],
                'policyType': policy.get('type') or 'SERVICE_CONTROL_POLICY',
                'sourcePolicyId': pid,
                'required': True,
                'document': policy.get('content'),
            })
            for dest in dest_targets:
                actions.append({
                    'api': 'AttachPolicy',
                    'policyName': entry['destPolicyName'],
                    'targetId': dest,
                    'required': True,
                    'note': 'Attach after CreatePolicy returns the new destination policy ID.',
                })
        else:
            entry['recommendedAction'] = 'do-not-copy'
            entry['reason'] = (
                f"Mode {mode} does not recreate this source policy. "
                'See COVERAGE_GAP findings for the guardrails that will not travel.'
            )
        scp_map.append(entry)

    return {
        'mode': mode,
        'modeNotes': dict(MODE_NOTES),
        'selectedModeNote': MODE_NOTES.get(mode, ''),
        'landingOuName': landing_ou_name,
        'scpMap': scp_map,
        'actions': actions,
        'impacts': _impacts(source_snapshot, findings),
        'heuristic': True,
    }
