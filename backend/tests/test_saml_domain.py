"""Domain-claim rules used by SAML routing and just-in-time join."""
import pytest

from saml_domain import (
    blocks_other_tenant,
    challenge_name,
    challenge_value,
    idp_was_provisioned,
    is_verified,
    jit_tenant_id,
    mapping_allows_jit,
    normalize_domain,
    saml_idp_name_from_username,
    txt_matches,
)


def test_normalize_domain_accepts_a_hostname_and_rejects_a_claim():
    assert normalize_domain(' Example.COM. ') == 'example.com'
    for value in ('', 'com', '*.example.com', 'user@example.com', 'example.com/path', 'localhost', 12):
        with pytest.raises(ValueError):
            normalize_domain(value)


def test_only_a_verified_matching_idp_allows_jit():
    item = {
        'emailDomain': 'example.com',
        'tenantId': 't-1',
        'idpName': 'SAML-example-com',
        'verificationStatus': 'verified',
    }
    assert is_verified(item)
    assert mapping_allows_jit(item, 'example.com', 'SAML-example-com')
    assert not mapping_allows_jit(dict(item, verificationStatus='pending'), 'example.com', 'SAML-example-com')
    assert not mapping_allows_jit(item, 'example.com', 'SAML-other-com')
    assert not mapping_allows_jit(item, 'other.example', 'SAML-example-com')
    assert not is_verified({'emailDomain': 'example.com', 'tenantId': 't-1'})


def test_legacy_rows_count_as_provisioned_but_not_verified():
    legacy = {'emailDomain': 'example.com', 'idpName': 'SAML-example-com'}
    assert idp_was_provisioned(legacy)
    assert blocks_other_tenant(legacy)
    pending = {'verificationStatus': 'pending', 'idpProvisioned': False}
    assert not idp_was_provisioned(pending)
    assert not blocks_other_tenant(pending)


def test_username_parser_accepts_both_cognito_forms():
    assert saml_idp_name_from_username('saml_SAML-example-com_abc') == 'SAML-example-com'
    assert saml_idp_name_from_username('SAML-example-com_subject') == 'SAML-example-com'
    assert saml_idp_name_from_username('alice@example.com') is None
    assert saml_idp_name_from_username('saml_') is None


def test_txt_match_ignores_wrapping_quotes():
    expected = challenge_value('token')
    assert challenge_name('example.com') == '_fleetmarshal-challenge.example.com'
    assert txt_matches([f'"{expected}"'], expected)
    assert not txt_matches(['other'], expected)


class _Table:
    def __init__(self, item):
        self.item = item

    def get_item(self, Key):
        if self.item and self.item.get('emailDomain') == Key['emailDomain']:
            return {'Item': self.item}
        return {}


def test_jit_tenant_lookup_uses_the_email_domain_only():
    item = {
        'emailDomain': 'example.com',
        'tenantId': 't-1',
        'idpName': 'SAML-example-com',
        'verificationStatus': 'verified',
    }
    assert jit_tenant_id(_Table(item), 'example.com', 'SAML-example-com') == 't-1'
    assert jit_tenant_id(_Table(item), 'other.example', 'SAML-example-com') is None
    assert jit_tenant_id(_Table(item), 'example.com', None) is None
