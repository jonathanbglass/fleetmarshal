"""Guard the mgmt-role template against invalid Organizations actions.

AWS has no organizations:MoveOrganizationalUnit API. OU structure writes
are management-account only (docs/DELEGATED_ORG_ADMIN.md).
"""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = [
    REPO_ROOT / 'infrastructure' / 'fleetmarshal-mgmt-role.yaml',
    REPO_ROOT / 'frontend' / 'public' / 'cf' / 'fleetmarshal-mgmt-role.yaml',
]

STRUCTURE_ACTIONS = (
    'organizations:CreateOrganizationalUnit',
    'organizations:UpdateOrganizationalUnit',
    'organizations:DeleteOrganizationalUnit',
    'organizations:MoveAccount',
    'organizations:InviteAccountToOrganization',
    'organizations:RemoveAccountFromOrganization',
)


def test_templates_exist():
    missing = [str(p) for p in TEMPLATES if not p.is_file()]
    assert not missing, missing


def test_no_move_organizational_unit_action():
    for path in TEMPLATES:
        text = path.read_text()
        assert 'MoveOrganizationalUnit' not in text, path


def test_enable_adoption_keeps_structure_writes():
    for path in TEMPLATES:
        text = path.read_text()
        assert 'EnableAdoption' in text, path
        for action in STRUCTURE_ACTIONS:
            assert action in text, f'{path} missing {action}'
