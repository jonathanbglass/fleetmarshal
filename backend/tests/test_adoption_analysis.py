"""Unit tests for adoption_analysis — disruption findings and IaC generation."""
import json
from adoption_analysis import (
    analyze_adoption,
    summarize_findings,
    generate_org_structure_tf,
    eligible_accounts,
)


def _scp(pid, name, statements, aws_managed=False):
    return {
        'id': pid,
        'name': name,
        'type': 'SERVICE_CONTROL_POLICY',
        'awsManaged': aws_managed,
        'content': {'Version': '2012-10-17', 'Statement': statements},
    }


def _tree(root_id, ou_id, accounts, mgmt_id):
    children = [{
        'id': ou_id, 'name': 'Workloads', 'type': 'OU',
        'children': [
            {'id': a, 'name': a, 'type': 'ACCOUNT', 'reachable': True}
            for a in accounts
        ],
    }, {
        'id': mgmt_id, 'name': 'Mgmt', 'type': 'ACCOUNT', 'reachable': True,
    }]
    return [{
        'id': root_id, 'name': 'Root', 'type': 'ROOT', 'children': children,
    }]


def test_mgmt_account_is_blocker():
    source = {
        'managementAccountId': '999',
        'structure': _tree('r-s', 'ou-s', ['111'], '999'),
        'policies': [],
        'attachments': [],
    }
    master = {
        'structure': _tree('r-m', 'ou-m', ['333'], '888'),
        'policies': [],
        'attachments': [],
    }
    findings = analyze_adoption(master, source, source_mgmt_account_id='999')
    codes = {f['code'] for f in findings}
    assert 'MGMT_ACCOUNT' in codes
    mgmt = next(f for f in findings if f['code'] == 'MGMT_ACCOUNT')
    assert mgmt['severity'] == 'info'
    eligible = eligible_accounts(source, '999')
    assert [a['id'] for a in eligible] == ['111']


def test_leave_denied_is_blocker():
    leave = _scp('p-leave', 'DenyLeave', [{
        'Effect': 'Deny', 'Action': 'organizations:LeaveOrganization', 'Resource': '*',
    }])
    source = {
        'managementAccountId': '999',
        'structure': _tree('r-s', 'ou-s', ['111'], '999'),
        'policies': [leave],
        'attachments': [{'targetId': 'r-s', 'policyId': 'p-leave', 'policyType': 'SERVICE_CONTROL_POLICY'}],
    }
    master = {'structure': _tree('r-m', 'ou-m', ['333'], '888'), 'policies': [], 'attachments': []}
    findings = analyze_adoption(master, source, selected_account_ids=['111'])
    leave_findings = [f for f in findings if f['code'] == 'LEAVE_DENIED']
    assert leave_findings
    assert leave_findings[0]['severity'] == 'blocker'
    assert summarize_findings(findings)['blocker'] >= 1


def test_missing_adoption_iam_is_blocker():
    source = {
        'managementAccountId': '999',
        'structure': _tree('r-s', 'ou-s', ['111'], '999'),
        'policies': [],
        'attachments': [],
    }
    master = {
        'structure': _tree('r-m', 'ou-m', ['333'], '888'),
        'policies': [],
        'attachments': [],
    }
    findings = analyze_adoption(master, source, selected_account_ids=['111'],
                                master_adoption_iam=False, source_adoption_iam=False)
    iam = [f for f in findings if f['code'] == 'ADOPTION_IAM_MISSING']
    assert len(iam) == 2
    assert summarize_findings(findings)['blocker'] >= 2
    assert any('EnableAdoption' in f['detail'] for f in iam)


def test_new_deny_inherit_from_master_root():
    master_scp = _scp('p-bpa', 'BPA', [{
        'Effect': 'Deny', 'Action': 's3:PutBucketAcl', 'Resource': '*',
    }])
    source = {
        'managementAccountId': '999',
        'structure': _tree('r-s', 'ou-s', ['111'], '999'),
        'policies': [],
        'attachments': [],
    }
    master = {
        'structure': _tree('r-m', 'ou-m', ['333'], '888'),
        'policies': [master_scp],
        'attachments': [{'targetId': 'r-m', 'policyId': 'p-bpa', 'policyType': 'SERVICE_CONTROL_POLICY'}],
    }
    findings = analyze_adoption(master, source, selected_account_ids=['111'], mode='quarantine')
    assert any(f['code'] == 'NEW_DENY_INHERIT' and f['accountId'] == '111' for f in findings)


def test_coverage_gap_when_not_mirroring():
    src_scp = _scp('p-src', 'SourceGuard', [{
        'Effect': 'Deny', 'Action': 'iam:CreateUser', 'Resource': '*',
    }])
    source = {
        'managementAccountId': '999',
        'structure': _tree('r-s', 'ou-s', ['111'], '999'),
        'policies': [src_scp],
        'attachments': [{'targetId': 'r-s', 'policyId': 'p-src', 'policyType': 'SERVICE_CONTROL_POLICY'}],
    }
    master = {'structure': _tree('r-m', 'ou-m', ['333'], '888'), 'policies': [], 'attachments': []}
    findings = analyze_adoption(master, source, selected_account_ids=['111'], mode='quarantine')
    assert any(f['code'] == 'COVERAGE_GAP' for f in findings)
    mirrored = analyze_adoption(master, source, selected_account_ids=['111'], mode='mirror-source')
    assert not any(f['code'] == 'COVERAGE_GAP' for f in mirrored)


def test_full_star_deny_and_region_lock():
    scp = _scp('p-bad', 'Lockdown', [
        {'Effect': 'Deny', 'Action': '*', 'Resource': '*'},
        {
            'Effect': 'Deny', 'Action': '*', 'Resource': '*',
            'Condition': {'StringNotEquals': {'aws:RequestedRegion': ['us-east-1']}},
        },
    ])
    source = {
        'managementAccountId': '999',
        'structure': _tree('r-s', 'ou-s', ['111'], '999'),
        'policies': [scp],
        'attachments': [{'targetId': 'ou-s', 'policyId': 'p-bad', 'policyType': 'SERVICE_CONTROL_POLICY'}],
    }
    master = {'structure': _tree('r-m', 'ou-m', ['333'], '888'), 'policies': [], 'attachments': []}
    findings = analyze_adoption(master, source, selected_account_ids=['111'])
    codes = {f['code'] for f in findings}
    assert 'FULL_STAR_DENY' in codes
    assert 'REGION_LOCK' in codes
    assert 'LEAVE_DENIED' in codes  # Action * includes LeaveOrganization


def test_generate_org_structure_tf_skips_root_resource():
    structure = _tree('r-m', 'ou-work', ['111'], '888')
    tf, imports = generate_org_structure_tf(structure, 'o-master')
    assert 'data "aws_organizations_organization" "this"' in tf
    assert 'aws_organizations_organizational_unit' in tf
    assert 'ou-work' in imports
    assert 'close_on_deletion' in tf.split('\n')[1] or 'close_on_deletion' in tf
    # Root is data source, not a resource
    assert 'r-m' not in imports
