"""Read fleetmarshal.yaml. The file is a small YAML subset: comments, scalars, and maps."""
from pathlib import Path


class ConfigError(ValueError):
    pass


def parse_config(text):
    root = {}
    stack = [(-1, root)]
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        if ":" not in line:
            raise ConfigError(f"line {number}: expected key: value")
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if not key or " " in key:
            raise ConfigError(f"line {number}: invalid key")
        while len(stack) > 1 and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if not isinstance(parent, dict):
            raise ConfigError(f"line {number}: cannot nest under a value")
        if value == "":
            child = {}
            parent[key] = child
            stack.append((indent, child))
            continue
        parent[key] = _scalar(value, number)
    return root


def _scalar(value, number):
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        return value[1:-1]
    lowered = value.lower()
    if lowered in {"true", "false", "yes", "no", "on", "off"}:
        return lowered in {"true", "yes", "on"}
    if value.isdigit():
        return int(value)
    return value


def load_config(path):
    file = Path(path)
    if not file.is_file():
        return {}
    return parse_config(file.read_text())


def _text(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def shell_assignments(data):
    """Env assignments for settings this file owns. Empty strings are omitted."""
    dns = data.get("dns") or {}
    ses = data.get("ses") or {}
    waf = data.get("waf") or {}
    landing = data.get("landing_zone") or {}
    pairs = [
        ("AWS_REGION", data.get("region", "")),
        ("BILLING_ENABLED", data.get("billing", False)),
        ("ENABLE_GOOGLE_IDP", data.get("google_idp", False)),
        ("TF_STATE_KEY", data.get("state_key", "")),
        ("APP_URL", data.get("app_url", "")),
        ("DOMAIN_NAME", dns.get("domain_name", "")),
        ("ROUTE53_ZONE_ID", dns.get("zone_id", "")),
        ("FRONTEND_HOSTNAME", dns.get("frontend_hostname", "")),
        ("API_HOSTNAME", dns.get("api_hostname", "")),
        ("ENABLE_SES_DOMAIN", ses.get("enabled", False)),
        ("SES_DOMAIN", ses.get("domain", "")),
        ("ENABLE_SES_MAIL_FROM", ses.get("mail_from", False)),
        ("SES_MAIL_FROM_DOMAIN", ses.get("mail_from_domain", "")),
        ("SES_FROM_EMAIL", ses.get("from_email", "")),
        ("SES_FROM_NAME", ses.get("from_name", "")),
        ("SENDER_EMAIL", ses.get("sender_email", "")),
        ("SES_WAIT_FOR_VERIFICATION", ses.get("wait_for_verification", False)),
        ("ENABLE_WAF", waf.get("enabled", False)),
        ("WAF_RATE_LIMIT", waf.get("rate_limit", "")),
        ("LANDING_ZONE_ENABLED", landing.get("enabled", False)),
    ]
    rendered = []
    for key, value in pairs:
        if value is False or value == 0:
            rendered.append((key, _text(value)))
            continue
        if value is None or value == "":
            continue
        rendered.append((key, _text(value)))
    return rendered


def summary(data):
    dns = data.get("dns") or {}
    ses = data.get("ses") or {}
    waf = data.get("waf") or {}
    landing = data.get("landing_zone") or {}
    return {
        "region": data.get("region") or "us-east-1",
        "billing": bool(data.get("billing", False)),
        "googleIdp": bool(data.get("google_idp", False)),
        "dns": bool(dns.get("domain_name") or dns.get("zone_id") or dns.get("frontend_hostname") or dns.get("api_hostname")),
        "ses": bool(ses.get("enabled", False)),
        "waf": bool(waf.get("enabled", False)),
        "landingZone": bool(landing.get("enabled", False)),
    }
