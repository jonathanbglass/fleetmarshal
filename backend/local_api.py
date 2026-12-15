#!/usr/bin/env python3
"""Local stand-in for serverless-offline.

Sets IS_OFFLINE and dispatches infra/catalog.json routes to the Lambda
handlers on http://localhost:3000. Handlers that only mock data when
IS_OFFLINE is set work without AWS. Handlers without that branch still
call AWS.

    cd backend && python3 local_api.py

Environment:
    PORT              listen port (default 3000)
    LOCAL_USER_EMAIL  email placed on the Cognito claims (default dev@example.com)
"""
from __future__ import annotations

import importlib
import json
import os
import re
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BACKEND_DIR = Path(__file__).resolve().parent
REPO_ROOT = BACKEND_DIR.parent
CATALOG_PATH = REPO_ROOT / "infra" / "catalog.json"

os.environ.setdefault("AWS_EC2_METADATA_DISABLED", "true")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ["IS_OFFLINE"] = "true"

_TABLE_DEFAULTS = {
    "APPROVED_SETTINGS_TABLE": "fleetmarshal-approved-settings-dev",
    "CONNECTIONS_TABLE": "fleetmarshal-connections-dev",
    "SCAN_RESULTS_TABLE": "fleetmarshal-scan-results-dev",
    "TENANTS_TABLE": "fleetmarshal-tenants-dev",
    "USERS_TABLE": "fleetmarshal-users-dev",
    "AUDIT_TRAIL_TABLE": "fleetmarshal-audit-trail-dev",
    "INVITATIONS_TABLE": "fleetmarshal-invitations-dev",
    "SNAPSHOTS_TABLE": "fleetmarshal-remediation-snapshots-dev",
    "COST_SNAPSHOTS_TABLE": "fleetmarshal-cost-snapshots-dev",
    "SAML_CONFIG_TABLE": "fleetmarshal-saml-config-dev",
    "ADOPTION_PLANS_TABLE": "fleetmarshal-adoption-plans-dev",
    "JOBS_TABLE": "fleetmarshal-async-jobs-dev",
    "INVENTORY_TABLE": "fleetmarshal-org-state-inventory-dev",
    "TERRAFORM_REPOS_TABLE": "fleetmarshal-terraform-repos-dev",
    "LOG_LEVEL": "INFO",
    "NOTIFICATION_THRESHOLD": "80",
}
for key, value in _TABLE_DEFAULTS.items():
    os.environ.setdefault(key, value)

os.chdir(BACKEND_DIR)
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type,Authorization,X-Amz-Date,X-Api-Key,X-Amz-Security-Token",
    "Access-Control-Allow-Methods": "GET,POST,PUT,DELETE,OPTIONS",
}


def _compile(path: str) -> re.Pattern[str]:
    parts = []
    for part in path.split("/"):
        if part.startswith("{") and part.endswith("}"):
            name = part[1:-1]
            parts.append(rf"(?P<{name}>[^/]+)")
        else:
            parts.append(re.escape(part))
    return re.compile("^/" + "/".join(parts) + "$")


def load_routes():
    catalog = json.loads(CATALOG_PATH.read_text())
    routes = []
    for key, fn in catalog.items():
        for route in fn.get("routes", []):
            routes.append({
                "function": key,
                "method": route["method"].upper(),
                "path": route["path"],
                "handler": fn["handler"],
                "pattern": _compile(route["path"]),
                "params": sum(1 for part in route["path"].split("/") if part.startswith("{")),
            })
    routes.sort(key=lambda item: (item["params"], -len(item["path"])))
    return routes


ROUTES = load_routes()
_HANDLERS: dict[str, object] = {}


def get_handler(spec: str):
    if spec not in _HANDLERS:
        module_name, func_name = spec.rsplit(".", 1)
        module = importlib.import_module(module_name)
        _HANDLERS[spec] = getattr(module, func_name)
    return _HANDLERS[spec]


def match_route(method: str, path: str):
    for route in ROUTES:
        if route["method"] != method:
            continue
        found = route["pattern"].match(path)
        if found:
            return route, found.groupdict()
    return None, {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, status: int, body: bytes, headers: dict | None = None) -> None:
        merged = dict(CORS)
        for key, value in (headers or {}).items():
            if value is None:
                continue
            merged[str(key)] = str(value)
        payload = body if body is not None else b""
        self.send_response(status)
        for key, value in merged.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def _read_body(self) -> str:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return ""
        return self.rfile.read(length).decode("utf-8")

    def _dispatch(self) -> None:
        parsed = urlparse(self.path)
        route, params = match_route(self.command, parsed.path)
        if route is None:
            self._send(404, json.dumps({"error": "Not found"}).encode("utf-8"), {"Content-Type": "application/json"})
            return

        raw_body = self._read_body()
        query = parse_qs(parsed.query, keep_blank_values=True)
        single = {key: values[-1] for key, values in query.items()}
        headers = {key: value for key, value in self.headers.items()}
        email = os.environ.get("LOCAL_USER_EMAIL", "dev@example.com")
        event = {
            "httpMethod": self.command,
            "path": parsed.path,
            "resource": "/" + route["path"],
            "pathParameters": params or None,
            "queryStringParameters": single or None,
            "multiValueQueryStringParameters": query or None,
            "headers": headers,
            "body": raw_body if raw_body else None,
            "isBase64Encoded": False,
            "requestContext": {
                "httpMethod": self.command,
                "path": parsed.path,
                "authorizer": {"claims": {"email": email}},
            },
        }
        try:
            result = get_handler(route["handler"])(event, None) or {}
        except Exception:
            traceback.print_exc()
            self._send(
                500,
                json.dumps({"error": "handler failed"}).encode("utf-8"),
                {"Content-Type": "application/json"},
            )
            return

        status = int(result.get("statusCode", 200))
        body = result.get("body") or ""
        if not isinstance(body, str):
            body = json.dumps(body)
        self._send(status, body.encode("utf-8"), result.get("headers") or {})

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send(204, b"")

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch()

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch()

    def do_PUT(self) -> None:  # noqa: N802
        self._dispatch()

    def do_DELETE(self) -> None:  # noqa: N802
        self._dispatch()


def main() -> None:
    if "--routes" in sys.argv:
        print(f"{len(ROUTES)} routes from {CATALOG_PATH}")
        return
    port = int(os.environ.get("PORT", "3000"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"FleetMarshal local API on http://127.0.0.1:{port} (IS_OFFLINE=true, {len(ROUTES)} routes)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
