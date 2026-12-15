"""Shared checks for install inputs. No account ids or hostnames are built in."""
import re

_REGION = re.compile(r"^[a-z]{2}(-[a-z0-9]+)+$")
_BUCKET = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_GITHUB_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_ROLE_ARN = re.compile(r"^arn:aws:iam::\d{12}:role/[A-Za-z0-9+=,.@_/-]+$")
_ACCOUNT = re.compile(r"^\d{12}$")
_STATE_KEY = re.compile(r"^[A-Za-z0-9._/-]{3,200}$")
_ROLE_NAME = re.compile(r"^[A-Za-z0-9+=,.@_-]{1,64}$")


class InputError(ValueError):
    pass


def region(value):
    text = (value or "").strip()
    if not _REGION.fullmatch(text):
        raise InputError("region must look like us-east-1")
    return text


def bucket_name(value, label="bucket name"):
    text = (value or "").strip()
    if not _BUCKET.fullmatch(text) or ".." in text or text.startswith("xn--"):
        raise InputError(f"{label} must be a DNS-compatible S3 bucket name")
    parts = text.split(".")
    if len(parts) == 4 and all(part.isdigit() for part in parts):
        raise InputError(f"{label} must not look like an IP address")
    return text


def github_name(value, label):
    text = (value or "").strip()
    if not _GITHUB_NAME.fullmatch(text):
        raise InputError(f"{label} must be a GitHub user or repository name")
    return text


def role_arn(value, label="role ARN"):
    text = (value or "").strip()
    if not _ROLE_ARN.fullmatch(text) or text.endswith(":root") or ":root" in text:
        raise InputError(f"{label} must be an IAM role ARN")
    return text


def account_id(value):
    text = (value or "").strip()
    if not _ACCOUNT.fullmatch(text):
        raise InputError("account id must be 12 digits")
    return text


def state_key(value):
    text = (value or "").strip() or "fleetmarshal/terraform.tfstate"
    if not _STATE_KEY.fullmatch(text) or ".." in text or text.startswith("/"):
        raise InputError("state key must be a relative object key")
    return text


def role_name(value, label="role name"):
    text = (value or "").strip()
    if not _ROLE_NAME.fullmatch(text):
        raise InputError(f"{label} contains unsupported characters")
    return text


def https_url(value, label="template URL"):
    text = (value or "").strip()
    if not text.startswith("https://") or " " in text:
        raise InputError(f"{label} must be an https URL")
    rest = text[len("https://"):]
    host = rest.split("/")[0]
    if not host or "@" in host or host.startswith("localhost") or host.startswith("127."):
        raise InputError(f"{label} host is not usable from CloudFormation")
    return text


def external_id(value):
    text = (value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9+=,.@:_-]{16,122}", text):
        raise InputError("external id must be 16 to 122 characters from the STS external-id set")
    return text
