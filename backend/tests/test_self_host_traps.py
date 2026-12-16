"""Guards for self-host deploy traps that are easy to reintroduce."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _text(relative):
    return (ROOT / relative).read_text()


def test_frontend_workflow_bakes_account_id_and_template_url():
    workflow = _text('.github/workflows/deploy-frontend.yml')
    assert 'VITE_FLEETMARSHAL_ACCOUNT_ID' in workflow
    assert 'VITE_MGMT_ROLE_TEMPLATE_URL' in workflow
    assert 'VITE_DEMO_ADMIN_EMAILS' in workflow
    assert 'aws sts get-caller-identity' in workflow
    assert 'cloudfront_domain_name' in workflow
    assert 'fleetmarshal-mgmt-role.yaml' in workflow


def test_oidc_module_can_reuse_an_existing_provider():
    main = _text('infrastructure/oidc/main.tf')
    variables = _text('infrastructure/oidc/variables.tf')
    assert 'variable "create_oidc_provider"' in variables
    assert 'data "aws_iam_openid_connect_provider" "github"' in main
    assert 'local.github_oidc_provider_arn' in main


def test_install_docs_name_the_role_the_code_assumes():
    install = _text('INSTALL.md')
    stackset = _text('infrastructure/deploy_stackset.md')
    assert 'FleetMarshal-SecurityRemediation' in install
    assert 'RoleName: FleetMarshal-SecurityAudit' not in install
    assert 'FleetMarshal-SecurityAudit' not in stackset
    assert 'FleetMarshal-SecurityRemediation' in stackset
    sample = _text('sample-remote-role.yaml')
    assert 'RoleName: FleetMarshal-SecurityAudit' not in sample
    assert 'FleetMarshal-SecurityRemediation' in sample
