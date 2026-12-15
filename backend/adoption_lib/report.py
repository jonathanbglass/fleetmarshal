"""Markdown and JSON disruption reports. No boto3 and no AWS calls."""
from datetime import datetime, timezone

CONSTRAINTS = [
    'An account can belong to one organization at a time. AWS does not merge organizations.',
    'The source management account cannot join the destination organization. It is excluded from every wave. This tool never closes it and never closes the source organization.',
    'Service control policies, resource control policies, and other organization policies do not travel with an account. They must be recreated in the destination under new policy IDs.',
    'The moment an account joins, it inherits service control policies attached to the destination root. A landing OU cannot quarantine root policies.',
    'InviteAccountToOrganization can be sent while the account is still in the source organization. AcceptHandshake must be called from the member account after it has left. Handshakes expire after 15 days.',
    'RemoveAccountFromOrganization is called by the source management account. Member SCPs, including a deny on organizations:LeaveOrganization, do not apply to the management account.',
    'After the account joins, it lands in the destination root. MoveAccount then places it in the mapped OU.',
    'Control Tower enrolled accounts need to be unmanaged before they leave, then re-enrolled in the destination. This tool flags them and does not move them unless you opt in.',
    'This report is a heuristic over policy JSON. It is not IAM Access Analyzer, and it is not a guarantee.',
]


def _iso_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def report_document(plan, generated_at=None):
    """Machine-readable report. Credentials are not included."""
    source = plan.get('source') or {}
    dest = plan.get('destination') or {}
    source_snap = source.get('snapshot') or {}
    dest_snap = dest.get('snapshot') or {}
    remediation = plan.get('remediation') or {}
    return {
        'tool': 'orgadopt',
        'generatedAt': generated_at or _iso_now(),
        'heuristic': True,
        'sameEngineAs': 'FleetMarshal Migrate (/adoption API, adoption_lib)',
        'mode': plan.get('mode'),
        'modeComparison': remediation.get('modeNotes') or {},
        'selectedModeNote': remediation.get('selectedModeNote') or '',
        'landingOuName': plan.get('landingOuName'),
        'landingOuId': plan.get('landingOuId'),
        'source': {
            'managementAccountId': source_snap.get('managementAccountId') or source.get('accountId'),
            'organizationId': source_snap.get('awsOrgId') or source_snap.get('organizationId'),
            'controlTower': source.get('controlTower') or {},
            'profile': source.get('profile'),
        },
        'destination': {
            'managementAccountId': dest_snap.get('managementAccountId') or dest.get('accountId'),
            'organizationId': dest_snap.get('awsOrgId') or dest_snap.get('organizationId'),
            'controlTower': dest.get('controlTower') or {},
            'profile': dest.get('profile'),
        },
        'findingsSummary': plan.get('findingsSummary') or {},
        'findings': plan.get('findings') or [],
        'impacts': remediation.get('impacts') or [],
        'scpMap': remediation.get('scpMap') or [],
        'requiredSteps': remediation.get('actions') or [],
        'mapping': plan.get('mapping') or {},
        'waves': plan.get('waves') or [],
        'constraints': list(CONSTRAINTS),
    }


def _cell(value):
    return str(value if value is not None else '').replace('|', '/').replace('\n', ' ')


def _accounts_in_wave(waves):
    count = 0
    for wave in waves or []:
        count += len(wave.get('accountIds') or [])
    return count


def render_markdown(plan, generated_at=None):
    doc = report_document(plan, generated_at=generated_at)
    summary = doc['findingsSummary']
    lines = [
        '# Organization adoption report',
        '',
        'This is the same adoption engine as FleetMarshal Migrate. Findings are a heuristic, not Access Analyzer.',
        '',
        f"- Generated: {doc['generatedAt']}",
        f"- Mode: `{doc['mode']}`",
        f"- Landing OU: {doc['landingOuName'] or '(unset)'}"
        + (f" (`{doc['landingOuId']}`)" if doc.get('landingOuId') else ''),
        f"- Source management account: `{doc['source']['managementAccountId']}`",
        f"- Destination management account: `{doc['destination']['managementAccountId']}`",
        f"- Findings: blocker {summary.get('blocker', 0)}, high {summary.get('high', 0)}, "
        f"medium {summary.get('medium', 0)}, info {summary.get('info', 0)}",
        f"- Accounts in waves: {_accounts_in_wave(doc['waves'])}",
        '',
        '## What the mode does',
        '',
        doc['selectedModeNote'] or '(no mode note)',
        '',
        '| Mode | Effect |',
        '|---|---|',
    ]
    for mode, note in (doc['modeComparison'] or {}).items():
        lines.append(f"| `{mode}` | {_cell(note)} |")

    lines += [
        '',
        '## Findings',
        '',
        'Blockers stop `execute --apply` until you pass `--acknowledge-blockers`.',
        'A `LEAVE_DENIED` blocker means a member account cannot call `LeaveOrganization` itself.',
        'This CLI removes the account with `RemoveAccountFromOrganization` from the source management account, which member SCPs do not block.',
        'Acknowledge a blocker only after you have read it.',
        '',
    ]
    findings = doc['findings']
    if not findings:
        lines.append('No findings.')
    for finding in findings:
        account = finding.get('accountId') or 'org'
        lines.append(
            f"- `{_cell(finding.get('severity'))}` `{_cell(finding.get('code'))}` "
            f"`{_cell(account)}`: {_cell(finding.get('title'))} {_cell(finding.get('detail'))}"
        )

    lines += [
        '',
        '## Per-account impact',
        '',
        '| Account | Name | Severity | Management | Findings |',
        '|---|---|---|---|---|',
    ]
    for row in doc['impacts']:
        lines.append(
            f"| `{_cell(row.get('accountId'))}` | {_cell(row.get('accountName'))} | "
            f"{_cell(row.get('highestSeverity'))} | "
            f"{'yes' if row.get('managementAccount') else 'no'} | {_cell(row.get('summary'))} |"
        )
    if not doc['impacts']:
        lines.append('| (none) | | | | |')

    lines += [
        '',
        '## SCP map',
        '',
        'Source policy IDs stay in the source organization. Recommended actions create new policies in the destination or detach a leave-deny before a member calls LeaveOrganization.',
        '',
        '| Source policy | Name | Type | Action | Why |',
        '|---|---|---|---|---|',
    ]
    for entry in doc['scpMap']:
        lines.append(
            f"| `{_cell(entry.get('sourcePolicyId'))}` | {_cell(entry.get('name'))} | "
            f"{_cell(entry.get('type'))} | `{_cell(entry.get('recommendedAction'))}` | "
            f"{_cell(entry.get('reason'))} |"
        )
    if not doc['scpMap']:
        lines.append('| (no source policies) | | | | |')

    lines += [
        '',
        '## Required policy steps',
        '',
        'Review these before prepare or execute. `prepare --apply` creates the landing OU and, in quarantine mode, the narrow leave-deny SCP. It does not recreate customer source policies.',
        '',
    ]
    if not doc['requiredSteps']:
        lines.append('No policy steps for this mode.')
    for index, step in enumerate(doc['requiredSteps'], start=1):
        target = step.get('targetId') or step.get('policyId') or ''
        lines.append(
            f"{index}. `{step.get('api')}` {step.get('policyName') or step.get('policyId') or ''} "
            f"{('on `' + str(target) + '`') if target else ''}".rstrip()
        )
        if step.get('note'):
            lines.append(f"   - {step['note']}")
        if step.get('required') is False:
            lines.append('   - Optional for this CLI, because removal is done by the source management account.')

    lines += ['', '## Waves', '']
    if not doc['waves']:
        lines.append('No waves. Run discover and analyze.')
    for wave in doc['waves']:
        ids = ', '.join(f"`{i}`" for i in (wave.get('accountIds') or [])) or '(none)'
        lines.append(f"- `{wave.get('id')}` ({wave.get('status')}): {wave.get('label')}. Accounts: {ids}")

    ct_source = (doc['source'].get('controlTower') or {})
    ct_dest = (doc['destination'].get('controlTower') or {})
    if ct_source.get('organization') or ct_dest.get('organization') or ct_source.get('accountIds') or ct_dest.get('accountIds'):
        lines += [
            '',
            '## Control Tower',
            '',
            f"- Source organization flagged: {bool(ct_source.get('organization'))}. Reasons: {', '.join(ct_source.get('reasons') or []) or 'none'}.",
            f"- Destination organization flagged: {bool(ct_dest.get('organization'))}. Reasons: {', '.join(ct_dest.get('reasons') or []) or 'none'}.",
            f"- Accounts flagged by name (Audit, Log Archive): {', '.join(ct_source.get('accountIds') or []) or 'none'}.",
            '- Execute skips Control Tower waves unless you pass `--include-control-tower`.',
        ]

    lines += ['', '## AWS constraints', '']
    for item in doc['constraints']:
        lines.append(f'- {item}')
    lines.append('')
    return '\n'.join(lines)
