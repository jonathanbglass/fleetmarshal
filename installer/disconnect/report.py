"""Ed25519 signature over a canonical disconnect report."""
import base64
import json
from datetime import datetime, timezone

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from installer.validate import account_id, region


def canonical_bytes(report):
    return json.dumps(report, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def build_report(*, generated_at, account, region_name, removed, retained):
    removed = list(removed)
    github_left = any(
        item.get("type") == "github-installation" and item.get("status") not in ("deleted", "absent", "not_used")
        for item in removed
    )
    if not any(item.get("type") == "github-installation" for item in removed):
        github_left = False
    report = {
        "version": 1,
        "kind": "fleetmarshal-disconnect",
        "generatedAt": generated_at,
        "accountId": account_id(account),
        "region": region(region_name),
        "removed": removed,
        "retained": list(retained),
        "githubAccessRemaining": github_left,
    }
    return report


def retained_customer_resources(*, deploy_role_arn, state_bucket, kms_key_arn, repository):
    return [
        {"type": "iam-role", "arn": deploy_role_arn, "reason": "customer deploy role"},
        {"type": "s3-bucket", "name": state_bucket, "reason": "OpenTofu state, customer-owned"},
        {"type": "kms-key", "arn": kms_key_arn, "reason": "state encryption key, customer-owned"},
        {"type": "github-repository", "fullName": repository, "reason": "customer-owned source"},
    ]


def sign_report(report, private_key_pem):
    if not private_key_pem or "PRIVATE KEY" not in private_key_pem:
        raise ValueError("signing key is missing")
    key = serialization.load_pem_private_key(private_key_pem.encode("utf-8"), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("signing key must be Ed25519")
    signature = key.sign(canonical_bytes(report))
    public = key.public_key().public_bytes(
        serialization.Encoding.Raw,
        serialization.PublicFormat.Raw,
    )
    return {
        "report": report,
        "signature": {
            "alg": "Ed25519",
            "publicKey": base64.b64encode(public).decode("ascii"),
            "value": base64.b64encode(signature).decode("ascii"),
        },
    }


def verify_signed_report(envelope):
    signature = envelope.get("signature") or {}
    if signature.get("alg") != "Ed25519":
        return False
    try:
        public = Ed25519PublicKey.from_public_bytes(base64.b64decode(signature["publicKey"]))
        public.verify(base64.b64decode(signature["value"]), canonical_bytes(envelope["report"]))
    except Exception:
        return False
    return True


def generate_signing_key():
    key = Ed25519PrivateKey.generate()
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
