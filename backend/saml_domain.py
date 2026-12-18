"""Email-domain ownership for SAML routing and just-in-time join.

A domain row is active only when verificationStatus is "verified".
Rows written before that attribute existed stay inactive until an admin
publishes the TXT challenge and verifies them. Just-in-time join also
requires the Cognito provider name on the user to be the provider stored
on that verified row.
"""
import re

VERIFIED = "verified"
PENDING = "pending"
CHALLENGE_LABEL = "_fleetmarshal-challenge"
CHALLENGE_PREFIX = "fleetmarshal-domain-verification="

_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")


def normalize_domain(value):
    """Return a lowercase DNS name, or raise ValueError."""
    if not isinstance(value, str):
        raise ValueError("emailDomain must be a domain name you control, such as example.com")
    domain = value.strip().lower().rstrip(".")
    if (
        not domain
        or "@" in domain
        or any(char in domain for char in " /\\*?#")
        or len(domain) > 253
    ):
        raise ValueError("emailDomain must be a domain name you control, such as example.com")
    labels = domain.split(".")
    if len(labels) < 2 or any(_LABEL.fullmatch(label) is None for label in labels):
        raise ValueError("emailDomain must be a domain name you control, such as example.com")
    if labels[-1].isdigit():
        raise ValueError("emailDomain must be a domain name you control, such as example.com")
    return domain


def challenge_name(domain):
    return f"{CHALLENGE_LABEL}.{domain}"


def challenge_value(token):
    return f"{CHALLENGE_PREFIX}{token}"


def txt_matches(records, expected):
    """True when any TXT string equals the expected challenge value."""
    wanted = (expected or "").strip()
    if not wanted:
        return False
    for record in records or []:
        if str(record).strip().strip('"') == wanted:
            return True
    return False


def is_verified(item):
    return isinstance(item, dict) and item.get("verificationStatus") == VERIFIED


def idp_was_provisioned(item):
    """Whether Cognito already has this provider.

    New claims store idpProvisioned explicitly and stay false until DNS
    verification. Older rows created the provider immediately and omitted
    the flag.
    """
    if not isinstance(item, dict):
        return False
    if "idpProvisioned" in item:
        return bool(item.get("idpProvisioned"))
    return "verificationStatus" not in item


def blocks_other_tenant(item):
    """A verified domain, or one that already has a Cognito provider, cannot be taken."""
    return is_verified(item) or idp_was_provisioned(item)


def mapping_allows_jit(item, email_domain, idp_name):
    """JIT may bind only a verified domain row owned by this IdP."""
    if not item or not idp_name or not email_domain:
        return False
    if item.get("emailDomain") != email_domain:
        return False
    if item.get("idpName") != idp_name:
        return False
    if not is_verified(item):
        return False
    return bool(item.get("tenantId"))


def saml_idp_name_from_username(username):
    """Provider name from a Cognito SAML userName, or None.

    Cognito uses ``ProviderName_subject``. This app also stored the
    ``saml_ProviderName_subject`` form.
    """
    if not isinstance(username, str) or not username:
        return None
    if username.startswith("saml_") or username.startswith("SAML_"):
        parts = username.split("_", 2)
        if len(parts) >= 2 and parts[1]:
            return parts[1]
        return None
    if username.startswith("SAML-") and "_" in username:
        provider, rest = username.split("_", 1)
        if provider and rest:
            return provider
    return None


def jit_tenant_id(table, email_domain, idp_name):
    """Tenant for a verified domain mapped to this IdP, or None.

    Lookup is by the user's email domain only. A provider name that
    belongs to a different domain does not join that domain's tenant.
    """
    if not idp_name:
        return None
    try:
        domain = normalize_domain(email_domain) if email_domain else None
    except ValueError:
        return None
    if not domain:
        return None
    item = table.get_item(Key={"emailDomain": domain}).get("Item")
    if not mapping_allows_jit(item, domain, idp_name):
        return None
    return item["tenantId"]
