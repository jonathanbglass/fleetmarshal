"""GitHub REST calls for handoff. The token comes from the environment, never from argv.

An installation id uses the same GitHub App token as Terraform repository
connect (`backend/github_repo.py`). A personal token is the fallback.
"""
import json
import os
import re
import urllib.error
import urllib.request

_TOKEN_RE = re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]+")
API = "https://api.github.com"


class GitHubError(RuntimeError):
    def __init__(self, status, message):
        self.status = status
        super().__init__(f"GitHub API {status}: {message}")


def scrub(text):
    return _TOKEN_RE.sub("[redacted]", text or "")


def load_github_repo():
    """The shared GitHub App client. Imported lazily so the public CLI still runs without it."""
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[2] / "backend"
    backend_path = str(backend)
    if backend_path not in sys.path:
        sys.path.insert(0, backend_path)
    import github_repo
    return github_repo


class RepoApiClient:
    """Create a repository, set Actions variables, and dispatch workflows.

    `request` matches `github_repo.default_request`: (method, path, token, body) -> dict.
    """

    def __init__(self, token, request, error_type):
        self._token = token
        self._request = request
        self._error = error_type

    def _call(self, method, path, body=None):
        try:
            return self._request(method, path, self._token, body)
        except self._error:
            raise
        except Exception as exc:
            status = getattr(exc, "status", None)
            if status is None:
                raise
            raise self._error(status, scrub(str(exc))) from exc

    def create_repository(self, owner, name, private, template=""):
        if template:
            template_owner, template_repo = template.split("/", 1)
            self._call("POST", f"/repos/{template_owner}/{template_repo}/generate", {
                "owner": owner,
                "name": name,
                "private": private,
                "include_all_branches": False,
                "description": "FleetMarshal self-hosted",
            })
            return {"status": 201, "created": True, "fromTemplate": template}
        body = {
            "name": name,
            "private": private,
            "description": "FleetMarshal self-hosted",
            "auto_init": False,
        }
        try:
            self._call("POST", f"/orgs/{owner}/repos", body)
        except self._error as exc:
            if getattr(exc, "status", None) != 404:
                raise
            self._call("POST", "/user/repos", body)
        return {"status": 201, "created": True, "fromTemplate": ""}

    def set_actions_variable(self, owner, repo, name, value):
        body = {"name": name, "value": value}
        try:
            self._call("POST", f"/repos/{owner}/{repo}/actions/variables", body)
        except self._error as exc:
            if getattr(exc, "status", None) != 409:
                raise
            self._call("PATCH", f"/repos/{owner}/{repo}/actions/variables/{name}", body)
        return {"name": name, "status": 201}

    def dispatch_workflow(self, owner, repo, workflow, inputs=None, ref="main"):
        body = {"ref": ref}
        if inputs:
            body["inputs"] = inputs
        self._call(
            "POST",
            f"/repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches",
            body,
        )
        return {"workflow": workflow, "status": 204, "ref": ref}


def installation_client(installation_id, app_id=None, private_key=None, request=None):
    """Mint a token with github_repo.installation_token and wrap the shared HTTP client."""
    github_repo = load_github_repo()
    http = request or github_repo.default_request
    token = github_repo.installation_token(
        str(installation_id),
        app_id=app_id,
        private_key=private_key,
        request=http,
    )
    return RepoApiClient(token, http, github_repo.GitHubError)


def client_from_environment():
    installation = (
        os.environ.get("GITHUB_INSTALLATION_ID")
        or os.environ.get("FLEETMARSHAL_GITHUB_INSTALLATION_ID")
        or ""
    ).strip()
    if installation:
        return installation_client(installation)
    token = os.environ.get("FLEETMARSHAL_GITHUB_TOKEN", "").strip()
    if not token:
        raise GitHubError(401, "Set GITHUB_INSTALLATION_ID or FLEETMARSHAL_GITHUB_TOKEN")
    return RestGitHubClient(token)


def urllib_transport(method, url, headers, body):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 - callers pass https://api.github.com  # nosec B310
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - callers pass https://api.github.com  # nosec B310
            raw = response.read().decode("utf-8")
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code
    payload = json.loads(raw) if raw else {}
    return status, payload


class RestGitHubClient:
    def __init__(self, token, transport=None):
        if not token or not str(token).strip():
            raise GitHubError(401, "GitHub token is missing")
        self._token = str(token).strip()
        self._transport = transport or urllib_transport

    def _request(self, method, path, body=None, tolerate=()):
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "fleetmarshal-installer",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        status, payload = self._transport(method, API + path, headers, body)
        if status >= 400 and status not in tolerate:
            detail = payload.get("message") if isinstance(payload, dict) else ""
            raise GitHubError(status, scrub(str(detail))[:300])
        return status, payload

    def create_repository(self, owner, name, private, template=""):
        if template:
            template_owner, template_repo = template.split("/", 1)
            status, payload = self._request(
                "POST",
                f"/repos/{template_owner}/{template_repo}/generate",
                {
                    "owner": owner,
                    "name": name,
                    "private": private,
                    "include_all_branches": False,
                    "description": "FleetMarshal self-hosted",
                },
            )
            return {"status": status, "created": True, "fromTemplate": template, "payload": payload}
        body = {
            "name": name,
            "private": private,
            "description": "FleetMarshal self-hosted",
            "auto_init": False,
        }
        try:
            status, payload = self._request("POST", f"/orgs/{owner}/repos", body)
        except GitHubError as exc:
            if exc.status != 404:
                raise
            status, payload = self._request("POST", "/user/repos", body)
        return {"status": status, "created": True, "fromTemplate": "", "payload": payload}

    def set_actions_variable(self, owner, repo, name, value):
        body = {"name": name, "value": value}
        try:
            status, _payload = self._request(
                "POST",
                f"/repos/{owner}/{repo}/actions/variables",
                body,
                tolerate=(409,),
            )
        except GitHubError:
            raise
        if status == 409:
            status, _payload = self._request(
                "PATCH",
                f"/repos/{owner}/{repo}/actions/variables/{name}",
                {"name": name, "value": value},
            )
        return {"name": name, "status": status}

    def dispatch_workflow(self, owner, repo, workflow, inputs=None, ref="main"):
        body = {"ref": ref}
        if inputs:
            body["inputs"] = inputs
        status, _payload = self._request(
            "POST",
            f"/repos/{owner}/{repo}/actions/workflows/{workflow}/dispatches",
            body,
        )
        return {"workflow": workflow, "status": status, "ref": ref}
