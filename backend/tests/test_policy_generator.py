"""Tests for terraform.tfvars generation and settings diffs."""
from policy_generator import get_settings_diff, generate_tfvars


def test_settings_diff_only_reports_changed_toggles():
    current = {
        'storage-2': True,
        'iam-5': True,
        'storage-3': False,
        'logging-3': True,
    }
    desired = {
        'storage-2': True,
        'iam-5': True,
        'storage-3': True,
        'logging-3': True,
    }
    changes = get_settings_diff(current, desired)
    assert changes == ['Enable EBS Encryption by Default (storage-3)']


def test_settings_diff_against_empty_lists_every_enable():
    changes = get_settings_diff({}, {'storage-3': True, 'iam-5': True})
    assert 'Enable EBS Encryption by Default (storage-3)' in changes
    assert 'Enable IAM Password Policy (iam-5)' in changes
    assert 'Enable S3 Block Public Access (storage-1)' not in changes


VALID_ORG = 'o-abc123def4'


def test_generate_tfvars_includes_ebs_flag():
    import re
    text = generate_tfvars(VALID_ORG, {'storage-3': True}, org_name='Demo')
    assert re.search(r'enable_ebs_encryption\s+= true', text)
    assert VALID_ORG in text


def test_generate_tfvars_includes_new_gitops_controls():
    import re
    from policy_generator import SETTING_TO_TFVAR

    settings = {sid: True for sid in (
        'iam-6', 'compute-1', 'compute-2', 'monitor-2', 'monitor-3', 'monitor-4',
        'logging-4', 'storage-4', 'account-1', 'org-1', 'org-2', 'org-3', 'org-4',
        'bedrock-4',
    )}
    text = generate_tfvars(VALID_ORG, settings)
    for sid, tf_var in SETTING_TO_TFVAR.items():
        expected = 'true' if settings.get(sid) else 'false'
        assert re.search(rf'{re.escape(tf_var)}\s+= {expected}', text), tf_var


def test_inline_main_tf_wires_new_modules():
    from policy_generator import _inline_main_tf, SETTING_TO_TFVAR, PER_ACCOUNT_PIPELINE_SETTINGS

    main = _inline_main_tf()
    for tf_var in SETTING_TO_TFVAR.values():
        assert tf_var in main, tf_var
    assert 'modules/ai-opt-out' in main
    assert 'modules/guardduty' in main
    assert 'modules/region-restriction' in main
    assert 'iam-5' in PER_ACCOUNT_PIPELINE_SETTINGS
    assert 'monitor-2' in PER_ACCOUNT_PIPELINE_SETTINGS
    assert 'storage-1' in PER_ACCOUNT_PIPELINE_SETTINGS
    assert 'logging-3' in PER_ACCOUNT_PIPELINE_SETTINGS
    assert 'org-1' not in PER_ACCOUNT_PIPELINE_SETTINGS
    assert 'bedrock-4' not in PER_ACCOUNT_PIPELINE_SETTINGS
    assert 'module.s3_bpa[0].aws_organizations_policy.enforce_s3_bpa' in main
    assert 'data "aws_organizations_policies" "scps"' in main
    assert '"${local.org_root_id}:${each.value}"' in main
    assert '"${each.value}:${local.org_root_id}"' not in main


def test_generate_providers_tf_includes_external_id():
    from policy_generator import generate_providers_tf

    text = generate_providers_tf(
        'arn:aws:iam::123456789012:role/FleetMarshalRole',
        external_id='00000000-0000-4000-8000-000000000001',
    )
    assert 'role_arn     = "arn:aws:iam::123456789012:role/FleetMarshalRole"' in text
    assert 'external_id  = "00000000-0000-4000-8000-000000000001"' in text
    assert 'session_name = "FleetMarshalPipeline"' in text


def test_generate_providers_tf_omits_external_id_when_unset():
    from policy_generator import generate_providers_tf

    text = generate_providers_tf('arn:aws:iam::1:role/FleetMarshalRole')
    assert 'external_id' not in text


def test_generate_tfvars_rejects_invalid_org_id():
    import pytest
    with pytest.raises(ValueError):
        generate_tfvars('o-abc', {'storage-3': True})
    with pytest.raises(ValueError):
        generate_tfvars('o-abc123def4/../../etc', {'storage-3': True})


def test_generate_tfvars_rejects_non_boolean_settings():
    import pytest
    with pytest.raises(ValueError):
        generate_tfvars(VALID_ORG, {'storage-3': 'true\nextra = true'})


def test_generate_tfvars_coerces_true_string():
    import re
    text = generate_tfvars(VALID_ORG, {'storage-3': 'true'}, org_name='Demo\nignored = true')
    assert re.search(r'enable_ebs_encryption\s+= true', text)
    assert '\nignored' not in text
    assert 'enable_ebs_encryption = "true"' not in text


def test_generate_backend_tf_rejects_invalid_org_id():
    import pytest
    from policy_generator import generate_backend_tf
    with pytest.raises(ValueError):
        generate_backend_tf('o-abc123"; malicious = "')


def test_validate_org_id_accepts_aws_format():
    from policy_generator import validate_org_id
    assert validate_org_id('o-exampleorg1') == 'o-exampleorg1'
