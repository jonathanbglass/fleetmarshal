"""Security-relevance matching for API names and announcement text."""

from __future__ import annotations

import re

# Whole words only. Short fragments such as "key" or "log" as a substring
# match too many unrelated API names, so camel-case is split first.
SECURITY_WORDS = frozenset(
    {
        "acl",
        "analyzer",
        "auth",
        "authenticated",
        "authorization",
        "checksum",
        "cloudtrail",
        "compliance",
        "credential",
        "credentials",
        "encrypt",
        "encrypted",
        "encryption",
        "firewall",
        "guardduty",
        "guardrail",
        "guardrails",
        "https",
        "identity",
        "imds",
        "inspector",
        "integrity",
        "kms",
        "log",
        "logging",
        "macie",
        "mfa",
        "password",
        "permission",
        "permissions",
        "policy",
        "principal",
        "public",
        "replication",
        "restrict",
        "restricted",
        "retention",
        "scp",
        "secret",
        "secrets",
        "security",
        "signing",
        "ssl",
        "sse",
        "tls",
        "trail",
        "versioning",
    }
)

# Substrings checked on the lowercased name with separators removed.
# These are specific enough that a generic "key" or "access" does not match.
COMPACT_HINTS = (
    "accesskey",
    "blockpublic",
    "bucketkey",
    "cloudtrail",
    "guardduty",
    "kmskey",
    "objectlock",
    "publicaccess",
    "publicread",
    "publicwrite",
    "securityhub",
    "serversideencryption",
)

# New botocore service folders worth a digest line even when individual
# operation names are generic (CreateDetector, for example).
SECURITY_SERVICES = frozenset(
    {
        "accessanalyzer",
        "acm",
        "acm-pca",
        "cloudtrail",
        "config",
        "detective",
        "fms",
        "guardduty",
        "iam",
        "identitystore",
        "inspector",
        "inspector2",
        "kms",
        "macie",
        "macie2",
        "network-firewall",
        "networkfirewall",
        "organizations",
        "secretsmanager",
        "securityhub",
        "securitylake",
        "shield",
        "sso",
        "waf",
        "wafv2",
    }
)

_CAMEL_BOUNDARY = re.compile(r"([a-z0-9])([A-Z])")
_ACRONYM_BOUNDARY = re.compile(r"([A-Z]+)([A-Z][a-z])")


def words(name: str) -> set[str]:
    spaced = _CAMEL_BOUNDARY.sub(r"\1 \2", name or "")
    spaced = _ACRONYM_BOUNDARY.sub(r"\1 \2", spaced)
    return {part.lower() for part in re.split(r"[^A-Za-z0-9]+", spaced) if part}


def is_security_name(name: str) -> bool:
    if words(name) & SECURITY_WORDS:
        return True
    compact = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    return any(hint in compact for hint in COMPACT_HINTS)


def is_security_service(name: str) -> bool:
    compact = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    if compact in {re.sub(r"[^a-z0-9]", "", item) for item in SECURITY_SERVICES}:
        return True
    return is_security_name(name)
