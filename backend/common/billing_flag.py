"""Whether this installation calls a payment provider.

Self-hosted copies set BILLING_ENABLED=false. The hosted default stays on
when the variable is unset, which matches Lambda environments created
before the flag existed.
"""
import json
import os

_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


def billing_enabled():
    value = os.environ.get("BILLING_ENABLED", "true").strip().lower()
    return value not in {"0", "false", "no", "off"}


def billing_disabled_response(headers=None):
    return {
        "statusCode": 404,
        "headers": headers or _CORS,
        "body": json.dumps({
            "error": "Billing is turned off for this installation.",
            "code": "BILLING_DISABLED",
        }),
    }
