"""Organizations API operations shared by FleetMarshal and the orgadopt CLI.

Callers pass boto3 clients. This module does not read credentials and does not
close accounts.
"""
import json

from botocore.exceptions import ClientError

from adoption_lib.analysis import (
    POLICY_TYPES,
    QUARANTINE_SCP_DOCUMENT,
    QUARANTINE_SCP_NAME,
    ous_in,
    parent_map,
    root_id,
    walk_nodes,
)

ACCESS_DENIED_CODES = frozenset({
    'AccessDeniedException',
    'AccessDenied',
    'UnauthorizedOperation',
})

# Statuses that a later execute run does not need to repeat.
TERMINAL_ACCOUNT_STATUSES = frozenset({
    'moved',
    'already_in_place',
    'skipped',
    'skipped_control_tower',
})


def is_access_denied(error):
    code = ((getattr(error, 'response', None) or {}).get('Error') or {}).get('Code', '')
    return code in ACCESS_DENIED_CODES


def error_code(error):
    return ((getattr(error, 'response', None) or {}).get('Error') or {}).get('Code', '')


def error_message(error):
    return ((getattr(error, 'response', None) or {}).get('Error') or {}).get('Message', str(error))


def _collect(client, operation, result_key, **kwargs):
    """Yield result items, following NextToken. Non-dict responses yield nothing.

    MagicMock clients used by the in-app unit tests return non-dicts. Treating
    those as an empty page keeps the Lambda handlers on their existing path.
    """
    seen_tokens = set()
    token = None
    for _ in range(100):
        call_kwargs = dict(kwargs)
        if token:
            call_kwargs['NextToken'] = token
        resp = getattr(client, operation)(**call_kwargs)
        if not isinstance(resp, dict):
            return
        for item in resp.get(result_key) or []:
            yield item
        token = resp.get('NextToken')
        if not token or token in seen_tokens:
            return
        seen_tokens.add(token)


def probe_adoption_iam(org, child_id):
    """True when organizations:ListParents is allowed for child_id.

    FleetMarshal grants ListParents only on the EnableAdoption policy. Read-only
    discover uses ListRoots and ListAccounts, so a failed probe means prepare
    and execute will be denied.
    """
    if not child_id:
        return True
    try:
        org.list_parents(ChildId=child_id)
        return True
    except ClientError as exc:
        if is_access_denied(exc):
            return False
        # InvalidInput and similar still mean the call was authorized.
        return True
    except Exception:
        return True


def discover_organization(org, sts):
    """Live org tree for the account that owns this Organizations client."""
    mgmt_account_id = sts.get_caller_identity()['Account']
    roots = org.list_roots().get('Roots') or []
    structure = []
    for root in roots:
        structure.append({
            'id': root['Id'],
            'name': root.get('Name') or 'Root',
            'type': 'ROOT',
            'children': _children(org, root['Id']),
        })
    org_info = {}
    try:
        described = org.describe_organization()
        if isinstance(described, dict):
            org_info = described.get('Organization') or {}
    except Exception:
        org_info = {}
    return {
        'organizationId': structure[0]['id'] if structure else 'unknown',
        'awsOrgId': org_info.get('Id'),
        'managementAccountId': mgmt_account_id,
        'structure': structure,
    }


def _children(org, parent_id):
    nodes = []
    for ou in _collect(org, 'list_organizational_units_for_parent', 'OrganizationalUnits', ParentId=parent_id):
        nodes.append({
            'id': ou['Id'],
            'name': ou.get('Name'),
            'type': 'OU',
            'children': _children(org, ou['Id']),
        })
    for acc in _collect(org, 'list_accounts_for_parent', 'Accounts', ParentId=parent_id):
        nodes.append({
            'id': acc['Id'],
            'name': acc.get('Name'),
            'email': acc.get('Email'),
            'status': acc.get('Status'),
            'type': 'ACCOUNT',
        })
    return nodes


def collect_policies(org, structure, policy_types=None, on_error=None):
    """Inventory every org policy and per-target attachment."""
    types = policy_types or POLICY_TYPES
    policies = []
    seen = set()
    for ptype in types:
        try:
            for policy in _collect(org, 'list_policies', 'Policies', Filter=ptype):
                pid = policy.get('Id')
                if not pid or pid in seen:
                    continue
                seen.add(pid)
                item = {
                    'id': pid,
                    'name': policy.get('Name'),
                    'type': ptype,
                    'awsManaged': policy.get('AwsManaged', False),
                }
                try:
                    described = org.describe_policy(PolicyId=pid)
                    content = {}
                    if isinstance(described, dict):
                        content = (described.get('Policy') or {}).get('Content')
                    if isinstance(content, str):
                        try:
                            content = json.loads(content)
                        except ValueError:
                            pass
                    item['content'] = content
                except ClientError:
                    item['content'] = None
                policies.append(item)
        except ClientError as exc:
            if on_error:
                on_error(f'list_policies {ptype} skipped: {exc}')

    attachments = []
    for node in walk_nodes(structure):
        ntype = node.get('type')
        if ntype not in ('ROOT', 'OU', 'ACCOUNT'):
            continue
        for ptype in types:
            try:
                for policy in _collect(
                    org, 'list_policies_for_target', 'Policies',
                    TargetId=node['id'], Filter=ptype,
                ):
                    attachments.append({
                        'targetId': node['id'],
                        'targetType': ntype,
                        'policyId': policy.get('Id'),
                        'policyType': ptype,
                    })
            except ClientError:
                continue
    return policies, attachments


def detect_control_tower(snapshot, landing_zones=None):
    """Heuristic Control Tower signals.

    ``landing_zones`` is the list returned by controltower:ListLandingZones,
    or None when that API was not called. Account-name hints flag individual
    accounts. Guardrail policy names or a landing zone flag the whole org.
    """
    reasons = []
    account_ids = []
    for policy in (snapshot or {}).get('policies') or []:
        name = policy.get('name') or ''
        lowered = name.lower()
        if 'aws-guardrails' in lowered or 'controltower' in lowered or 'control-tower' in lowered:
            reasons.append(f'policy:{name}')
    for node in walk_nodes((snapshot or {}).get('structure') or []):
        if node.get('type') != 'ACCOUNT':
            continue
        if (node.get('name') or '') in ('Audit', 'Log Archive'):
            account_ids.append(node['id'])
    if landing_zones:
        reasons.append('controltower:ListLandingZones')
    return {
        'organization': bool(reasons),
        'reasons': reasons,
        'accountIds': account_ids,
        'heuristic': landing_zones is None or not reasons,
    }


def _find_unique_child_ou(org, parent_id, name):
    matches = [
        ou for ou in _collect(
            org, 'list_organizational_units_for_parent', 'OrganizationalUnits', ParentId=parent_id,
        )
        if ou.get('Name') == name
    ]
    if len(matches) > 1:
        raise ValueError(
            f"Multiple organizational units named {name!r} exist under {parent_id}. "
            'Rename one of them, then re-run prepare.'
        )
    return matches[0] if matches else None


def _ensure_quarantine_scp(org, landing_id, dry_run):
    actions = []
    existing = None
    for policy in _collect(org, 'list_policies', 'Policies', Filter='SERVICE_CONTROL_POLICY'):
        if policy.get('Name') == QUARANTINE_SCP_NAME:
            existing = policy
            break
    if existing:
        policy_id = existing.get('Id')
        actions.append({
            'action': 'reuse-policy', 'api': 'CreatePolicy', 'policyId': policy_id,
            'name': QUARANTINE_SCP_NAME, 'dryRun': dry_run,
        })
    elif dry_run:
        policy_id = None
        actions.append({
            'action': 'create-policy', 'api': 'CreatePolicy', 'policyId': None,
            'name': QUARANTINE_SCP_NAME, 'dryRun': True,
        })
    else:
        created = org.create_policy(
            Name=QUARANTINE_SCP_NAME,
            Description='orgadopt quarantine: deny organizations:LeaveOrganization on the landing OU',
            Type='SERVICE_CONTROL_POLICY',
            Content=json.dumps(QUARANTINE_SCP_DOCUMENT),
        )
        summary = {}
        if isinstance(created, dict):
            summary = (created.get('Policy') or {}).get('PolicySummary') or {}
        policy_id = summary.get('Id')
        actions.append({
            'action': 'create-policy', 'api': 'CreatePolicy', 'policyId': policy_id,
            'name': QUARANTINE_SCP_NAME, 'dryRun': False,
        })

    target = landing_id or 'pending:landing'
    if landing_id and policy_id:
        attached = False
        for policy in _collect(
            org, 'list_policies_for_target', 'Policies',
            TargetId=landing_id, Filter='SERVICE_CONTROL_POLICY',
        ):
            if policy.get('Id') == policy_id or policy.get('Name') == QUARANTINE_SCP_NAME:
                attached = True
                break
        if attached:
            actions.append({
                'action': 'reuse-attachment', 'api': 'AttachPolicy',
                'policyId': policy_id, 'targetId': landing_id, 'dryRun': dry_run,
            })
        elif dry_run:
            actions.append({
                'action': 'attach-policy', 'api': 'AttachPolicy',
                'policyId': policy_id, 'targetId': landing_id, 'dryRun': True,
            })
        else:
            org.attach_policy(PolicyId=policy_id, TargetId=landing_id)
            actions.append({
                'action': 'attach-policy', 'api': 'AttachPolicy',
                'policyId': policy_id, 'targetId': landing_id, 'dryRun': False,
            })
    else:
        actions.append({
            'action': 'attach-policy', 'api': 'AttachPolicy',
            'policyId': policy_id, 'targetId': target, 'dryRun': True,
        })
    return policy_id, actions


def prepare_landing(org, *, master_root, landing_name, source_structure,
                    mirror_ous=True, attach_quarantine=False, dry_run=False):
    """Create or reuse the destination landing OU and optional mirrored tree.

    Read-only when dry_run is true. OU names are not unique in AWS, so a name
    is reused only when exactly one child under that parent already has it.
    ClientError from AWS propagates unchanged.
    """
    if not master_root:
        raise ValueError('Destination organization root id is missing. Re-run discover.')
    landing_name = (landing_name or 'Imported')[:128]
    actions = []
    existing = _find_unique_child_ou(org, master_root, landing_name)
    if existing:
        landing_id = existing.get('Id')
        actions.append({
            'action': 'reuse', 'id': landing_id, 'name': landing_name,
            'parentId': master_root, 'dryRun': dry_run,
        })
    elif dry_run:
        landing_id = None
        actions.append({
            'action': 'create', 'id': None, 'name': landing_name,
            'parentId': master_root, 'dryRun': True,
        })
    else:
        created = org.create_organizational_unit(ParentId=master_root, Name=landing_name)
        landing_id = (created.get('OrganizationalUnit') or {}).get('Id')
        actions.append({
            'action': 'create', 'id': landing_id, 'name': landing_name,
            'parentId': master_root, 'dryRun': False,
        })

    source_root = root_id(source_structure)
    mapping = {}
    if source_root:
        mapping[source_root] = landing_id or 'pending:landing'

    quarantine_policy_id = None
    if attach_quarantine:
        quarantine_policy_id, quarantine_actions = _ensure_quarantine_scp(org, landing_id, dry_run)
        actions.extend(quarantine_actions)

    if mirror_ous:
        mirrored, mirror_actions = _mirror_tree(
            org, source_structure, source_root, landing_id, dry_run,
        )
        mapping.update(mirrored)
        actions.extend(mirror_actions)

    return {
        'landingOuId': landing_id,
        'mapping': mapping,
        'actions': actions,
        'quarantinePolicyId': quarantine_policy_id,
        'dryRun': dry_run,
    }


def _mirror_tree(org, source_structure, source_root, landing_id, dry_run):
    parents = parent_map(source_structure)
    pending = [node for node in ous_in(source_structure) if node.get('type') == 'OU']

    def depth(ou):
        seen = set()
        current = ou.get('id')
        steps = 0
        while current and current not in seen:
            seen.add(current)
            parent = parents.get(current)
            if not parent or parent == source_root:
                break
            current = parent
            steps += 1
        return steps

    pending.sort(key=depth)
    created = {source_root: landing_id} if source_root else {}
    mapping = {}
    actions = []
    for ou in pending:
        parent = parents.get(ou['id'])
        dest_parent = created.get(parent)
        name = (ou.get('name') or 'OU')[:128]
        unresolved_parent = not dest_parent or str(dest_parent).startswith('pending:')
        if unresolved_parent:
            dest_id = f"pending:{ou['id']}"
            actions.append({
                'action': 'create', 'id': None, 'name': name, 'parentId': dest_parent,
                'sourceOuId': ou['id'], 'dryRun': True,
            })
        else:
            existing = _find_unique_child_ou(org, dest_parent, name)
            if existing:
                dest_id = existing.get('Id')
                actions.append({
                    'action': 'reuse', 'id': dest_id, 'name': name, 'parentId': dest_parent,
                    'sourceOuId': ou['id'], 'dryRun': dry_run,
                })
            elif dry_run:
                dest_id = f"pending:{ou['id']}"
                actions.append({
                    'action': 'create', 'id': None, 'name': name, 'parentId': dest_parent,
                    'sourceOuId': ou['id'], 'dryRun': True,
                })
            else:
                created_ou = org.create_organizational_unit(ParentId=dest_parent, Name=name)
                dest_id = (created_ou.get('OrganizationalUnit') or {}).get('Id')
                actions.append({
                    'action': 'create', 'id': dest_id, 'name': name, 'parentId': dest_parent,
                    'sourceOuId': ou['id'], 'dryRun': False,
                })
        created[ou['id']] = dest_id
        mapping[ou['id']] = dest_id
    return mapping, actions


def _result(account_id, status, *, retryable, actions, **extra):
    body = {
        'accountId': account_id,
        'status': status,
        'retryable': retryable,
        'actions': actions,
    }
    body.update(extra)
    return body


def _describe_member(org, account_id):
    try:
        described = org.describe_account(AccountId=account_id)
    except ClientError as exc:
        if error_code(exc) == 'AccountNotFoundException':
            return None
        raise
    if not isinstance(described, dict):
        return None
    return described.get('Account') or None


def _parent_of(org, account_id):
    listed = org.list_parents(ChildId=account_id)
    if not isinstance(listed, dict):
        return None
    parents = listed.get('Parents') or []
    if not parents:
        return None
    return parents[0].get('Id')


def _open_invite(org, account_id):
    try:
        handshakes = _collect(
            org, 'list_handshakes_for_organization', 'Handshakes',
            Filter={'ActionType': 'INVITE'},
        )
    except ClientError:
        return None
    for handshake in handshakes:
        if handshake.get('State') not in ('OPEN', 'REQUESTED'):
            continue
        for party in handshake.get('Parties') or []:
            if str(party.get('Id')) == str(account_id):
                return handshake
    return None


def migrate_account(source_org, dest_org, account_id, *,
                    dest_ou_id, source_mgmt_account_id, dest_root_id,
                    dry_run=True, is_control_tower=False, include_control_tower=False,
                    member_client_factory=None, plan_label='',
                    accept_attempts=4, sleeper=None):
    """Move one member account from the source org into a destination OU.

    Dry-run is the default and only calls read APIs. Apply order is invite,
    remove from the source org, accept the handshake from the member account,
    then MoveAccount. The source management account is always skipped. This
    function never calls CloseAccount.
    """
    actions = []
    if str(account_id) == str(source_mgmt_account_id):
        return _result(
            account_id, 'skipped', retryable=False, actions=actions,
            reason='Source management account cannot join another organization.',
        )
    if is_control_tower and not include_control_tower:
        return _result(
            account_id, 'skipped_control_tower', retryable=False, actions=actions,
            reason='Control Tower managed. Unmanage the account, then re-run with --include-control-tower.',
        )
    if not dry_run and not dest_ou_id:
        return _result(
            account_id, 'failed', retryable=True, actions=actions,
            error='Landing OU is missing. Run prepare --apply before execute --apply.',
        )

    try:
        dest_account = _describe_member(dest_org, account_id)
        source_account = _describe_member(source_org, account_id)
    except ClientError as exc:
        return _result(
            account_id, 'failed', retryable=True, actions=actions,
            error=error_message(exc), code=error_code(exc),
        )

    if dest_account:
        try:
            parent = _parent_of(dest_org, account_id)
        except ClientError as exc:
            return _result(
                account_id, 'failed', retryable=True, actions=actions,
                error=error_message(exc), code=error_code(exc),
            )
        if parent and dest_ou_id and parent == dest_ou_id:
            actions.append({'api': 'DescribeAccount', 'dryRun': dry_run, 'note': 'already in destination OU'})
            return _result(account_id, 'already_in_place', retryable=False, actions=actions, destinationOuId=dest_ou_id)
        actions.append({
            'api': 'MoveAccount', 'dryRun': dry_run,
            'sourceParentId': parent, 'destinationParentId': dest_ou_id,
        })
        if dry_run:
            return _result(account_id, 'dry_run', retryable=False, actions=actions, destinationOuId=dest_ou_id)
        try:
            dest_org.move_account(
                AccountId=account_id,
                SourceParentId=parent or dest_root_id,
                DestinationParentId=dest_ou_id,
            )
        except ClientError as exc:
            return _result(
                account_id, 'failed', retryable=True, actions=actions,
                error=error_message(exc), code=error_code(exc), destinationOuId=dest_ou_id,
            )
        return _result(account_id, 'moved', retryable=False, actions=actions, destinationOuId=dest_ou_id)

    handshake = _open_invite(dest_org, account_id)
    if handshake:
        actions.append({
            'api': 'InviteAccountToOrganization', 'dryRun': dry_run,
            'note': 'reuse open handshake', 'handshakeId': handshake.get('Id'),
        })
    else:
        actions.append({'api': 'InviteAccountToOrganization', 'dryRun': dry_run, 'target': account_id})
    if source_account:
        actions.append({'api': 'RemoveAccountFromOrganization', 'dryRun': dry_run, 'accountId': account_id})
    else:
        actions.append({
            'api': 'RemoveAccountFromOrganization', 'dryRun': dry_run,
            'note': 'account is not in the source organization',
        })
    actions.append({
        'api': 'AcceptHandshake', 'dryRun': dry_run,
        'note': 'Called from the member account after it has left the source organization.',
    })
    actions.append({
        'api': 'MoveAccount', 'dryRun': dry_run,
        'destinationParentId': dest_ou_id or 'pending:landing',
    })
    if dry_run:
        return _result(
            account_id, 'dry_run', retryable=False, actions=actions,
            handshakeId=(handshake or {}).get('Id'), destinationOuId=dest_ou_id,
        )

    if sleeper is None:
        import time
        sleeper = time.sleep

    if not handshake:
        try:
            invited = dest_org.invite_account_to_organization(
                Target={'Id': account_id, 'Type': 'ACCOUNT'},
                Notes=(f'orgadopt {plan_label}')[:1024],
            )
            handshake = invited.get('Handshake') if isinstance(invited, dict) else {}
        except ClientError as exc:
            if error_code(exc) == 'DuplicateHandshakeException':
                handshake = _open_invite(dest_org, account_id) or {}
            else:
                return _result(
                    account_id, 'failed', retryable=True, actions=actions,
                    error=error_message(exc), code=error_code(exc), destinationOuId=dest_ou_id,
                )
    handshake_id = (handshake or {}).get('Id')

    if source_account:
        try:
            source_org.remove_account_from_organization(AccountId=account_id)
        except ClientError as exc:
            if error_code(exc) != 'AccountNotFoundException':
                return _result(
                    account_id, 'failed', retryable=True, actions=actions,
                    error=error_message(exc), code=error_code(exc),
                    handshakeId=handshake_id, destinationOuId=dest_ou_id,
                )

    if member_client_factory is None:
        return _result(
            account_id, 'awaiting_accept', retryable=True, actions=actions,
            handshakeId=handshake_id, destinationOuId=dest_ou_id,
            reason='No member role is available. Accept the handshake from the member account, then re-run execute.',
        )

    accepted = False
    last_error = None
    for attempt in range(max(1, accept_attempts)):
        try:
            member = member_client_factory(account_id)
            if not handshake_id:
                handshake = _open_invite(dest_org, account_id) or {}
                handshake_id = handshake.get('Id')
            if not handshake_id:
                raise ClientError(
                    {'Error': {'Code': 'HandshakeNotFoundException', 'Message': 'No open invite handshake.'}},
                    'AcceptHandshake',
                )
            member.accept_handshake(HandshakeId=handshake_id)
            accepted = True
            break
        except ClientError as exc:
            last_error = exc
            message = error_message(exc).lower()
            if error_code(exc) in ('HandshakeAlreadyAcceptedException',) or 'already accepted' in message:
                accepted = True
                break
            if attempt + 1 < accept_attempts:
                sleeper(min(2 ** attempt, 8))
                continue
        except Exception as exc:
            last_error = exc
            break
    if not accepted:
        err = error_message(last_error) if isinstance(last_error, ClientError) else str(last_error or 'accept failed')
        code = error_code(last_error) if isinstance(last_error, ClientError) else None
        return _result(
            account_id, 'awaiting_accept', retryable=True, actions=actions,
            handshakeId=handshake_id, destinationOuId=dest_ou_id,
            error=err, code=code,
            reason='Handshake was not accepted. Fix the member role or accept it in the member account, then re-run execute.',
        )

    try:
        parent = _parent_of(dest_org, account_id)
    except ClientError as exc:
        return _result(
            account_id, 'failed', retryable=True, actions=actions,
            handshakeId=handshake_id, destinationOuId=dest_ou_id,
            error=error_message(exc), code=error_code(exc),
        )
    if parent and parent == dest_ou_id:
        return _result(
            account_id, 'moved', retryable=False, actions=actions,
            handshakeId=handshake_id, destinationOuId=dest_ou_id,
        )
    try:
        dest_org.move_account(
            AccountId=account_id,
            SourceParentId=parent or dest_root_id,
            DestinationParentId=dest_ou_id,
        )
    except ClientError as exc:
        return _result(
            account_id, 'failed', retryable=True, actions=actions,
            handshakeId=handshake_id, destinationOuId=dest_ou_id,
            error=error_message(exc), code=error_code(exc),
        )
    return _result(
        account_id, 'moved', retryable=False, actions=actions,
        handshakeId=handshake_id, destinationOuId=dest_ou_id,
    )


def migrate_account_in_app(source_org, dest_org, account_id, *,
                           dest_ou_id, source_mgmt_account_id, dest_root_id, plan_id):
    """In-app wave step: invite, remove, MoveAccount from the destination root.

    The Lambda path does not assume a role in the member account, so it cannot
    call AcceptHandshake. Preserved so existing API clients see the same statuses.
    """
    if str(account_id) == str(source_mgmt_account_id):
        return {'accountId': account_id, 'status': 'skipped', 'reason': 'management account'}
    notes = []
    try:
        handshake = dest_org.invite_account_to_organization(
            Target={'Id': account_id, 'Type': 'ACCOUNT'},
            Notes=f'FleetMarshal adoption plan {plan_id}',
        )
        handshake_id = (handshake.get('Handshake') or {}).get('Id') if isinstance(handshake, dict) else None
        removed = False
        try:
            source_org.remove_account_from_organization(AccountId=account_id)
            removed = True
        except ClientError as rem_err:
            notes.append(str(rem_err))
        moved = False
        move_error = None
        try:
            dest_org.move_account(
                AccountId=account_id,
                SourceParentId=dest_root_id,
                DestinationParentId=dest_ou_id,
            )
            moved = True
        except ClientError as mv_err:
            move_error = error_message(mv_err)
        status = 'moved' if moved else ('invited' if handshake_id else 'error')
        return {
            'accountId': account_id,
            'status': status,
            'handshakeId': handshake_id,
            'removedFromSource': removed,
            'destinationOuId': dest_ou_id,
            'moveError': move_error,
            'notes': notes[-3:],
        }
    except ClientError as exc:
        return {
            'accountId': account_id,
            'status': 'error',
            'error': error_message(exc),
            'code': error_code(exc),
            'accessDenied': is_access_denied(exc),
        }
