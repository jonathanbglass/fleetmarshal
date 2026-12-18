"""Post-deploy checks: the site, the API, Cognito auth, and one scan."""
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

from installer.cognito_srp import AwsSrp


def _result(name, status, message):
    return {"name": name, "status": status, "message": message}


def check_site(get, app_url):
    if not app_url:
        return _result("site", "fail", "SMOKE_APP_URL is unset. Set it to the CloudFront URL or the custom site URL.")
    status, body = get(app_url)
    text = body.lower()
    if status != 200 or ("<html" not in text and "fleetmarshal" not in text):
        return _result(
            "site",
            "fail",
            f"GET {app_url} returned {status}. Wait until the frontend workflow finishes, then re-run the smoke test.",
        )
    return _result("site", "ok", f"{app_url} returned 200")


def check_api(get, api_url):
    if not api_url:
        return _result("api", "fail", "SMOKE_API_URL is unset. Use the service_endpoint output, including the stage.")
    url = api_url.rstrip("/") + "/saml/resolve-idp?email=smoke@example.com"
    status, body = get(url)
    if status != 200 or "ssoEnabled" not in body:
        return _result(
            "api",
            "fail",
            f"GET {url} returned {status}. The API did not answer the public identity lookup. Confirm SMOKE_API_URL is the execute-api stage URL.",
        )
    return _result("api", "ok", "public identity lookup returned 200")


def check_auth(cognito, get, api_url, username, password, client_id, user_pool_id):
    missing = [
        name for name, value in (
            ("SMOKE_USERNAME", username),
            ("SMOKE_PASSWORD", password),
            ("SMOKE_CLIENT_ID", client_id),
            ("SMOKE_USER_POOL_ID", user_pool_id),
        ) if not value
    ]
    if missing:
        return _result(
            "auth",
            "fail",
            "Auth is not configured. Set " + ", ".join(missing) + ". "
            "Sign-in uses USER_SRP_AUTH. Put the password in SMOKE_PASSWORD, not on the command line.",
        )
    try:
        token = cognito.sign_in(username, password, client_id)
    except Exception as exc:
        code = getattr(exc, "response", {}).get("Error", {}).get("Code", exc.__class__.__name__)
        hint = ""
        if code in {"NEW_PASSWORD_REQUIRED", "SMS_MFA", "SOFTWARE_TOKEN_MFA"}:
            hint = " Set a permanent password and turn off MFA for the smoke user."
        return _result(
            "auth",
            "fail",
            f"Cognito rejected the smoke user ({code}). Check the user, SMOKE_USER_POOL_ID, and SMOKE_CLIENT_ID. "
            "The app client allows SRP and refresh-token auth." + hint,
        )
    if not token:
        return _result("auth", "fail", "Cognito returned no token. Check the app client auth flows and re-run.")
    status, body = get(
        api_url.rstrip("/") + "/profile",
        headers={"Authorization": token},
    )
    if status != 200:
        return _result(
            "auth",
            "fail",
            f"GET /profile returned {status} with the Cognito token. Confirm the API authorizer uses this user pool.",
        )
    return _result("auth", "ok", "signed in and GET /profile returned 200")


def check_scan(post, api_url, connection_id, token):
    if not connection_id:
        return _result(
            "scan",
            "fail",
            "SMOKE_CONNECTION_ID is unset. Connect a test account in the app, copy its connection id, and re-run.",
        )
    if not token:
        return _result("scan", "fail", "Scan needs the token from a successful auth check. Fix auth first.")
    status, body = post(
        api_url.rstrip("/") + f"/scan/{connection_id}",
        headers={"Authorization": token},
        body="{}",
    )
    if status != 202:
        return _result(
            "scan",
            "fail",
            f"POST /scan/{connection_id} returned {status}. Connect the test account with FleetMarshalRole and an external ID, then re-run. Body: {body[:180]}",
        )
    return _result("scan", "ok", f"scan accepted for connection {connection_id}")


def run_smoke(get, post, cognito, settings):
    auth = check_auth(
        cognito,
        get,
        settings.get("api_url", ""),
        settings.get("username", ""),
        settings.get("password", ""),
        settings.get("client_id", ""),
        settings.get("user_pool_id", ""),
    )
    token = ""  # filled only after a successful sign-in  # nosec B105
    if auth["status"] == "ok":
        token = cognito.sign_in(settings["username"], settings["password"], settings["client_id"])
    return [
        check_site(get, settings.get("app_url", "")),
        check_api(get, settings.get("api_url", "")),
        auth,
        check_scan(post, settings.get("api_url", ""), settings.get("connection_id", ""), token),
    ]


def format_report(checks):
    lines = [f"{item['status']:4}  {item['name']:8}  {item['message']}" for item in checks]
    failed = [item for item in checks if item["status"] == "fail"]
    lines.append(f"{len(failed)} check(s) failed." if failed else "smoke passed.")
    return "\n".join(lines) + "\n"


class UrllibHttp:
    def get(self, url, headers=None):
        return self._request("GET", url, headers, None)

    def post(self, url, headers=None, body=None):
        return self._request("POST", url, headers, body)

    def _request(self, method, url, headers, body):
        request = urllib.request.Request(url, data=None if body is None else body.encode("utf-8"), method=method)  # noqa: S310 - operator URL, including http for a local API  # nosec B310
        for key, value in (headers or {}).items():
            if key.lower() == "authorization":
                request.add_header("Authorization", f"Bearer {value}")
            else:
                request.add_header(key, value)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - operator URL, including http for a local API  # nosec B310
                return response.status, response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode("utf-8", errors="replace")


class CognitoSrp:
    """Signs in with USER_SRP_AUTH. The password is an environment variable, not an auth parameter."""

    def __init__(self, client, user_pool_id):
        self._client = client
        self._pool_id = user_pool_id
        self._token = ""  # cached token starts empty  # nosec B105

    def sign_in(self, username, password, client_id):
        if self._token:
            return self._token
        token = AwsSrp(username, password, self._pool_id, client_id, self._client).authenticate()
        if token:
            self._token = token
        return token


def command(argv=None):
    import argparse

    parser = argparse.ArgumentParser(
        prog="installer smoke",
        description="After deploy, check the site, the API, auth, and a scan of a test account.",
    )
    parser.add_argument("--allow-skip", action="store_true")
    parser.add_argument("--app-url", default="")
    parser.add_argument("--api-url", default="")
    parser.add_argument("--username", default="")
    parser.add_argument("--client-id", default="")
    parser.add_argument("--connection-id", default="")
    args = parser.parse_args(argv)
    settings = {
        "app_url": args.app_url or os.environ.get("SMOKE_APP_URL", ""),
        "api_url": args.api_url or os.environ.get("SMOKE_API_URL", ""),
        "username": args.username or os.environ.get("SMOKE_USERNAME", ""),
        "password": os.environ.get("SMOKE_PASSWORD", ""),
        "client_id": args.client_id or os.environ.get("SMOKE_CLIENT_ID", ""),
        "user_pool_id": os.environ.get("SMOKE_USER_POOL_ID", ""),
        "connection_id": args.connection_id or os.environ.get("SMOKE_CONNECTION_ID", ""),
    }
    if args.allow_skip and not settings["app_url"]:
        sys.stdout.write(
            "smoke skipped. Set SMOKE_APP_URL, SMOKE_API_URL, SMOKE_USERNAME, SMOKE_PASSWORD, "
            "SMOKE_CLIENT_ID, SMOKE_USER_POOL_ID, and SMOKE_CONNECTION_ID to run it.\n"
        )
        return
    http = UrllibHttp()
    import boto3
    region_name = os.environ.get("AWS_REGION") or os.environ.get("SMOKE_REGION") or "us-east-1"
    cognito = CognitoSrp(boto3.client("cognito-idp", region_name=region_name), settings["user_pool_id"])
    checks = run_smoke(http.get, http.post, cognito, settings)
    sys.stdout.write(format_report(checks))
    if any(item["status"] == "fail" for item in checks):
        raise SystemExit(1)
