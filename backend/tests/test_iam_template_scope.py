"""Guard role templates against the audit's IAM findings."""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MGMT_TEMPLATES = [
    REPO_ROOT / 'infrastructure' / 'fleetmarshal-mgmt-role.yaml',
    REPO_ROOT / 'frontend' / 'public' / 'cf' / 'fleetmarshal-mgmt-role.yaml',
]
MEMBER_TEMPLATES = [
    REPO_ROOT / 'infrastructure' / 'fleetmarshal-member-role.yaml',
    REPO_ROOT / 'frontend' / 'public' / 'templates' / 'fleetmarshal-member-role.yaml',
]
INFRA_MGMT = MGMT_TEMPLATES[0]


def test_mgmt_templates_have_no_named_user_or_self_trust_edit():
    for path in MGMT_TEMPLATES:
        text = path.read_text()
        assert 'jonathan_home_admin_user' not in text
        assert 'UpdateAssumeRolePolicy' not in text
        assert 'iam:PutRolePolicy' not in text
        assert 'iam:DeleteRolePolicy' not in text
        assert 'IamSelfReadForStackUpdates' in text


def test_infrastructure_config_role_is_scoped():
    text = INFRA_MGMT.read_text()
    assert 'Sid: ConfigRecorderCreateRole' in text
    assert 'arn:aws:iam::${AWS::AccountId}:role/FleetMarshal-ConfigRecorderRole' in text
    assert 'iam:PermissionsBoundary' in text
    assert 'arn:aws:iam::aws:policy/service-role/AWS_ConfigRole' in text
    assert 'iam:PassedToService' in text
    assert 'config.amazonaws.com' in text
    assert 'iam:PolicyARN' in text
    assert 'role/AWSControlTowerExecution' in text
    assert 'iam:CreateRole' in text
    # CreateRole is no longer paired with Resource: '*' in the same statement.
    create_at = text.index('Sid: ConfigRecorderCreateRole')
    next_sid = text.index('Sid:', create_at + 10)
    create_block = text[create_at:next_sid]
    assert "Resource: '*'" not in create_block
    assert 'Resource: !Sub' in create_block


def test_member_templates_trust_fleetmarshal_role_and_scope_config_iam():
    for path in MEMBER_TEMPLATES:
        text = path.read_text()
        assert ':root' not in text
        assert "arn:aws:iam::${ConnectedAccountId}:role/FleetMarshalRole" in text
        assert 'Sid: ConfigRecorderCreateRole' in text
        assert 'Sid: ConfigRecorderPassRole' in text
        assert 'iam:PassedToService' in text
        assert 'config.amazonaws.com' in text
        assert 'iam:PermissionsBoundary' in text
        create_at = text.index('Sid: ConfigRecorderCreateRole')
        next_sid = text.index('Sid:', create_at + 10)
        create_block = text[create_at:next_sid]
        assert "Resource: '*'" not in create_block
        assert 'FleetMarshal-ConfigRecorderRole' in create_block


def _statement(text, sid):
    start = text.index(sid)
    next_statement = text.find('statement {', start)
    next_dynamic = text.find('dynamic "statement"', start)
    ends = [pos for pos in (next_statement, next_dynamic) if pos != -1]
    return text[start:min(ends)] if ends else text[start:]


def test_lambda_assume_role_is_only_the_customer_management_role():
    """Lambda calls AssumeRole for the connection role only.

    FleetMarshal-SecurityRemediation is a second hop made with
    FleetMarshalRole's credentials. svcFleetMarshal is assumed by the
    policies pipeline role, not by this Lambda role. OrganizationAccountAccessRole
    appears inside an SCP document and is not assumed.
    """
    text = (REPO_ROOT / 'infra' / 'iam.tf').read_text()
    block = _statement(text, 'AssumeCustomerRoles')
    assert 'arn:aws:iam::*:role/FleetMarshalRole' in block
    assert 'resources = ["*"]' not in block
    assert '"*"' not in block
    assert 'FleetMarshal-SecurityRemediation' not in block
    assert 'svcFleetMarshal' not in block
    assert 'OrganizationAccountAccessRole' not in block


def test_pipeline_organizations_read_cannot_write_policies():
    """SCP writes run as FleetMarshalRole via providers.tf assume_role."""
    text = (REPO_ROOT / 'infrastructure' / 'oidc' / 'main.tf').read_text()
    start = text.index('name = "OrganizationsRead"')
    block = text[start:text.index('data "aws_caller_identity"', start)]
    for action in (
        'organizations:CreatePolicy',
        'organizations:UpdatePolicy',
        'organizations:AttachPolicy',
        'organizations:DetachPolicy',
        'organizations:DeletePolicy',
    ):
        assert action not in block
    assert 'organizations:ListAccounts' in block
    assert 'organizations:DescribeOrganization' in block
    assert 'organizations:ListPolicies' in block
    assert 'assume_role' in (REPO_ROOT / 'backend' / 'policy_generator.py').read_text()
