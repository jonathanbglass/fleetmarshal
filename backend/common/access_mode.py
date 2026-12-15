"""Connection write gate.

New connections default to read-only. A connection only leaves that mode
when accessMode is set to manage. Rows written before this field existed
have no accessMode and stay eligible for writes.
"""
import json

READ_ONLY = "read-only"
MANAGE = "manage"

_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


def parse_access_mode(value, default=READ_ONLY):
    if value is None or value == "":
        return default
    text = str(value).strip().lower().replace("_", "-")
    if text in ("read-only", "readonly"):
        return READ_ONLY
    if text == "manage":
        return MANAGE
    raise ValueError("accessMode must be read-only or manage")


def is_read_only(connection):
    if not connection:
        return False
    mode = connection.get("accessMode")
    if mode is None or mode == "":
        return False
    return str(mode).strip().lower().replace("_", "-") != "manage"


def read_only_denial(connection):
    if not is_read_only(connection):
        return None
    return {
        "error": "This connection is read-only. Write access is not held.",
        "code": "READ_ONLY_CONNECTION",
        "accessMode": READ_ONLY,
    }


def read_only_http_response(connection, headers=None):
    denial = read_only_denial(connection)
    if not denial:
        return None
    return {
        "statusCode": 403,
        "headers": headers or _CORS,
        "body": json.dumps(denial),
    }
