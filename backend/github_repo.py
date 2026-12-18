"""Read a GitHub repository and open a pull request on a fleetmarshal/* branch.

The token is a GitHub App installation token when an installation id is
configured, otherwise the platform PAT from SSM. This module never commits
to the repository's default branch.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess  # openssl is a fixed argv list and shell is not used  # nosec B404
import tempfile
import time
import uuid
from urllib.parse import quote

from common.logger import get_logger
from terraform_ci import PipelineError, validate_branch, validate_repo

log = get_logger(__name__)

MAX_FILES = 80
MAX_FILE_BYTES = 200_000
_SKIP_DIRS = {".terraform", ".git", "node_modules", "vendor", ".terragrunt-cache"}
_EXACT_NAMES = {
    ".gitlab-ci.yml",
    ".terraform-version",
    "atlantis.yaml",
    "atlantis.yml",
    "azure-pipelines.yml",
    "azure-pipelines.yaml",
    "bitbucket-pipelines.yml",
    "env0.yml",
    "env0.yaml",
    "terragrunt.hcl",
}


class GitHubError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def is_interesting(path: str) -> bool:
    parts = [part for part in path.split("/") if part]
    if not parts or any(part in _SKIP_DIRS or part == ".." for part in parts):
        return False
    name = parts[-1]
    if name.startswith("Jenkinsfile") or name in _EXACT_NAMES:
        return True
    joined = "/".join(parts)
    if ".github/workflows/" in joined and name.endswith((".yml", ".yaml")):
        return True
    if any(f"/{marker}/" in f"/{joined}" for marker in (".spacelift", ".env0", ".scalr")):
        return True
    if name.endswith((".tf", ".tf.json", ".hcl", ".tfvars", ".auto.tfvars")):
        return True
    if name.endswith((".yml", ".yaml")) and name.startswith(("spacelift", "scalr", "env0")):
        return True
    return False


def fetch_files(repo: str, ref: str, token: str, request=None) -> dict:
    repo = validate_repo(repo)
    ref = validate_branch(ref)
    request = request or default_request
    tree = request("GET", f"/repos/{repo}/git/trees/{quote(ref, safe='/')}?recursive=1", token)
    skipped = []
    if tree.get("truncated"):
        skipped.append({"path": "", "reason": "the repository tree was truncated"})
    chosen = []
    for item in tree.get("tree") or []:
        if item.get("type") != "blob":
            continue
        path = item.get("path") or ""
        if not is_interesting(path):
            continue
        if (item.get("size") or 0) > MAX_FILE_BYTES:
            skipped.append({"path": path, "reason": "file is larger than 200 KB"})
            continue
        chosen.append(item)
    chosen.sort(key=lambda item: item["path"])
    if len(chosen) > MAX_FILES:
        for extra in chosen[MAX_FILES:]:
            skipped.append({"path": extra["path"], "reason": "over the 80 file read limit"})
        chosen = chosen[:MAX_FILES]
    files = {}
    for item in chosen:
        blob = request("GET", f"/repos/{repo}/git/blobs/{item['sha']}", token)
        if blob.get("encoding") != "base64":
            skipped.append({"path": item["path"], "reason": "unexpected encoding"})
            continue
        try:
            files[item["path"]] = base64.b64decode(blob.get("content") or "").decode("utf-8")
        except (UnicodeDecodeError, ValueError):
            skipped.append({"path": item["path"], "reason": "file is not UTF-8 text"})
    return {"files": files, "skipped": skipped}


def open_pull_request(repo, base, files, title, body, token, *, branch=None, request=None) -> dict:
    """Commit files on a new fleetmarshal/* branch and open a pull request."""
    repo = validate_repo(repo)
    base = validate_branch(base)
    branch = branch or f"fleetmarshal/propose-{uuid.uuid4().hex[:12]}"
    _proposal_branch(branch, base)
    if not isinstance(files, dict) or not files:
        raise PipelineError("the proposal has no files")
    for path in files:
        _safe_path(path)
    request = request or default_request
    ref = request("GET", f"/repos/{repo}/git/ref/heads/{quote(base, safe='/')}", token)
    head_sha = ref["object"]["sha"]
    try:
        request("POST", f"/repos/{repo}/git/refs", token, {
            "ref": f"refs/heads/{branch}",
            "sha": head_sha,
        })
    except GitHubError as exc:
        if exc.status == 422:
            raise GitHubError(409, "A proposal branch with that name already exists.") from exc
        raise
    commit = request("GET", f"/repos/{repo}/git/commits/{head_sha}", token)
    items = []
    for path in sorted(files):
        blob = request("POST", f"/repos/{repo}/git/blobs", token, {
            "content": files[path],
            "encoding": "utf-8",
        })
        items.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    tree = request("POST", f"/repos/{repo}/git/trees", token, {
        "base_tree": commit["tree"]["sha"],
        "tree": items,
    })
    new_commit = request("POST", f"/repos/{repo}/git/commits", token, {
        "message": title,
        "tree": tree["sha"],
        "parents": [head_sha],
    })
    request(
        "PATCH",
        f"/repos/{repo}/git/refs/heads/{quote(branch, safe='/')}",
        token,
        {"sha": new_commit["sha"]},
    )
    pull = request("POST", f"/repos/{repo}/pulls", token, {
        "title": title,
        "body": body,
        "head": branch,
        "base": base,
    })
    return {
        "branch": branch,
        "commitSha": new_commit.get("sha"),
        "prUrl": pull.get("html_url"),
        "prNumber": pull.get("number"),
    }


def resolve_token(installation_id=None, *, request=None) -> str:
    if installation_id:
        return installation_token(str(installation_id), request=request)
    from git_client import _get_github_pat
    return _get_github_pat()


def installation_token(installation_id: str, *, app_id=None, private_key=None, request=None) -> str:
    if not str(installation_id).isdigit():
        raise PipelineError("installationId must be digits")
    app_id = app_id or os.environ.get("GITHUB_APP_ID")
    private_key = private_key or _load_app_key()
    if not app_id or not private_key:
        raise PipelineError("GitHub App id and private key are not configured")
    token_jwt = app_jwt(str(app_id), private_key)
    request = request or default_request
    response = request(
        "POST",
        f"/app/installations/{installation_id}/access_tokens",
        token_jwt,
    )
    token = response.get("token")
    if not isinstance(token, str) or not token:
        raise PipelineError("GitHub App did not return an installation token")
    return token


def app_jwt(app_id: str, private_key_pem: str, now: int | None = None) -> str:
    issued = int(now if now is not None else time.time())
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64url(json.dumps({
        "iat": issued - 60,
        "exp": issued + 540,
        "iss": str(app_id),
    }, separators=(",", ":")).encode())
    signing = f"{header}.{payload}".encode()
    signature = _b64url(_rs256(private_key_pem, signing))
    return f"{header}.{payload}.{signature}"


def default_request(method: str, path: str, token: str, body=None):
    import urllib.error
    import urllib.request

    data = None
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "FleetMarshal",
    }
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"https://api.github.com{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310 - https://api.github.com only  # nosec B310
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        log.warning("github api failed", status=exc.code, method=method)
        raise GitHubError(exc.code, f"GitHub API returned {exc.code}") from exc


def _proposal_branch(branch: str, base: str) -> None:
    validate_branch(branch)
    if branch == base or not branch.startswith("fleetmarshal/"):
        raise PipelineError("proposal branch must stay under fleetmarshal/ and must not be the base branch")


def _safe_path(path: str) -> None:
    if not isinstance(path, str) or path.startswith("/") or ".." in path.split("/"):
        raise PipelineError(f"unsafe proposal path: {path!r}")
    if not path or len(path) > 300:
        raise PipelineError(f"unsafe proposal path: {path!r}")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _rs256(private_key_pem: str, payload: bytes) -> bytes:
    handle = tempfile.NamedTemporaryFile("w", delete=False)
    try:
        handle.write(private_key_pem)
        handle.close()
        os.chmod(handle.name, 0o600)
        proc = subprocess.run(  # noqa: S603  # nosec B603 B607
            ["openssl", "dgst", "-sha256", "-sign", handle.name],  # noqa: S607 - fixed argv, shell is not used  # nosec B607
            input=payload,
            capture_output=True,
            check=False,
        )
    finally:
        os.unlink(handle.name)
    if proc.returncode != 0:
        log.warning("github app jwt signing failed")
        raise PipelineError("could not sign the GitHub App JWT")
    return proc.stdout


def _load_app_key() -> str | None:
    inline = os.environ.get("GITHUB_APP_PRIVATE_KEY")
    if inline:
        return inline.replace("\\n", "\n")
    if os.environ.get("IS_OFFLINE"):
        return None
    name = os.environ.get("GITHUB_APP_PRIVATE_KEY_SSM_KEY", "/fleetmarshal/github-app-private-key")
    import boto3
    response = boto3.client("ssm").get_parameter(Name=name, WithDecryption=True)
    return response["Parameter"]["Value"]
