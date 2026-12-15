"""Connect a tenant to a GitHub repository that already holds Terraform or OpenTofu.

Discover reads the tree, detects the CI that runs it, and stores one pipeline
model. Propose writes that model back as a pull request on a fleetmarshal/*
branch. It does not push to the default branch and it does not delete CI.
"""

from __future__ import annotations

import json
import os
import time
import uuid

import boto3
from boto3.dynamodb.conditions import Key

from common.audit import log_action
from common.encoders import decimal_default
from common.logger import get_logger
from common.utils import TenantDisabledException, get_user_tenant
from github_repo import GitHubError, fetch_files, open_pull_request, resolve_token
from terraform_ci import (
    PipelineError,
    analyze,
    fetch_tfc,
    generate,
    proposal_text,
    validate_branch,
    validate_repo,
    validate_root_path,
)

log = get_logger(__name__)

TABLE_NAME = os.environ.get("TERRAFORM_REPOS_TABLE", "fleetmarshal-terraform-repos-dev")
MOCK_FILE = os.environ.get("TERRAFORM_REPOS_FILE", "terraform_repos.json")
MAX_SNAPSHOT_FILES = 300
MAX_SNAPSHOT_BYTES = 2_000_000

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}

dynamodb = boto3.resource("dynamodb")


def http(event, context):
    method = (event.get("httpMethod") or "GET").upper()
    path = event.get("path") or ""
    resource = event.get("resource") or ""
    target = f"{resource} {path}"
    repo_id = (event.get("pathParameters") or {}).get("id")
    try:
        if method == "GET" and not repo_id:
            return _list(event)
        if method == "POST" and not repo_id:
            return _create(event)
        if method == "GET" and repo_id:
            return _get(event, repo_id)
        if method == "PUT" and repo_id:
            return _update(event, repo_id)
        if method == "DELETE" and repo_id:
            return _delete(event, repo_id)
        if method == "POST" and repo_id and _endswith(target, "/discover"):
            return _discover(event, repo_id)
        if method == "POST" and repo_id and _endswith(target, "/propose"):
            return _propose(event, repo_id)
        return _response(404, {"error": "Not found"})
    except PipelineError as exc:
        return _response(400, {"error": str(exc)})
    except GitHubError as exc:
        if exc.status == 404:
            return _response(400, {"error": "That repository or branch was not found, or the GitHub credential cannot read it."})
        if exc.status == 409:
            return _response(409, {"error": exc.message})
        if exc.status in {401, 403}:
            return _response(400, {"error": "GitHub could not read or update that repository."})
        return _response(502, {"error": "GitHub could not read or update that repository."})
    except json.JSONDecodeError:
        return _response(400, {"error": "Request body is not JSON"})
    except TenantDisabledException as exc:
        return _response(403, {"error": str(exc)})
    except Exception as exc:
        message = str(exc)
        if message.startswith("Unauthorized") or "not found" in message.lower() and "User profile" in message:
            return _response(401, {"error": message})
        if "User profile not found" in message or message.startswith("Unauthorized"):
            return _response(401, {"error": message})
        log.exception("terraform repo request failed")
        return _response(500, {"error": "Could not complete the Terraform repository request."})


def _list(event):
    user = get_user_tenant(event)
    return _response(200, _for_tenant(user["tenantId"]))


def _create(event):
    user = get_user_tenant(event)
    denied = _require_admin(user)
    if denied:
        return denied
    fields, token, files = _read_body(event)
    repo = validate_repo(fields.get("repo") or "")
    branch = validate_branch(fields.get("branch") or "main")
    mode = _mode(fields.get("mode"))
    state = _state(fields)
    roots = _roots(fields.get("roots"))
    installation = _installation(fields.get("installationId"))
    if any(item.get("repo") == repo for item in _for_tenant(user["tenantId"])):
        return _response(409, {"error": "That repository is already connected."})
    item = {
        "id": str(uuid.uuid4()),
        "tenantId": user["tenantId"],
        "repo": repo,
        "branch": branch,
        "mode": mode,
        "stateBucket": state["bucket"],
        "stateRegion": state["region"],
        "lockTable": state["lockTable"],
        "installationId": installation,
        "roots": roots,
        "status": "connected",
        "pipeline": {},
        "createdAt": int(time.time()),
        "updatedAt": int(time.time()),
    }
    item = {key: value for key, value in item.items() if value not in (None, [], {})}
    item["roots"] = roots
    try:
        _fill_pipeline(item, files=files, token=token)
    finally:
        del token
    _save(item)
    _audit(user, item["id"], "terraform_repo_connected", {"repo": repo, "mode": mode})
    return _response(201, _public(item))


def _get(event, repo_id):
    user = get_user_tenant(event)
    item = _owned(user["tenantId"], repo_id)
    if item is None:
        return _response(404, {"error": "Terraform repository not found"})
    return _response(200, _public(item))


def _update(event, repo_id):
    user = get_user_tenant(event)
    denied = _require_admin(user)
    if denied:
        return denied
    item = _owned(user["tenantId"], repo_id)
    if item is None:
        return _response(404, {"error": "Terraform repository not found"})
    fields, token, files = _read_body(event)
    try:
        if "branch" in fields:
            item["branch"] = validate_branch(fields.get("branch") or "")
        if "mode" in fields:
            item["mode"] = _mode(fields.get("mode"))
        if any(key in fields for key in ("stateBucket", "stateRegion", "lockTable")):
            state = _state(fields, current=item)
            item["stateBucket"] = state["bucket"]
            item["stateRegion"] = state["region"]
            item["lockTable"] = state["lockTable"]
        if "roots" in fields:
            item["roots"] = _roots(fields.get("roots"))
        if "installationId" in fields:
            installation = _installation(fields.get("installationId"))
            if installation:
                item["installationId"] = installation
            else:
                item.pop("installationId", None)
        if files is not None or token:
            _fill_pipeline(item, files=files, token=token)
    finally:
        del token
    item["updatedAt"] = int(time.time())
    _save(item)
    return _response(200, _public(item))


def _delete(event, repo_id):
    user = get_user_tenant(event)
    denied = _require_admin(user)
    if denied:
        return denied
    item = _owned(user["tenantId"], repo_id)
    if item is None:
        return _response(404, {"error": "Terraform repository not found"})
    if _offline():
        rows = [row for row in _load_mock() if row.get("id") != repo_id]
        _write_mock(rows)
    else:
        dynamodb.Table(TABLE_NAME).delete_item(Key={"id": repo_id})
    _audit(user, repo_id, "terraform_repo_disconnected", {"repo": item.get("repo")})
    return {"statusCode": 204, "headers": CORS_HEADERS, "body": ""}


def _discover(event, repo_id):
    user = get_user_tenant(event)
    denied = _require_admin(user)
    if denied:
        return denied
    item = _owned(user["tenantId"], repo_id)
    if item is None:
        return _response(404, {"error": "Terraform repository not found"})
    fields, token, files = _read_body(event)
    try:
        _fill_pipeline(item, files=files, token=token)
    finally:
        del token
    item["updatedAt"] = int(time.time())
    _save(item)
    return _response(200, _public(item))


def _propose(event, repo_id):
    user = get_user_tenant(event)
    denied = _require_admin(user)
    if denied:
        return denied
    item = _owned(user["tenantId"], repo_id)
    if item is None:
        return _response(404, {"error": "Terraform repository not found"})
    fields, token, files = _read_body(event)
    dry_run = bool(fields.get("dryRun"))
    try:
        if any(key in fields for key in ("mode", "branch", "stateBucket", "stateRegion", "lockTable", "roots")):
            if "mode" in fields:
                item["mode"] = _mode(fields.get("mode"))
            if "branch" in fields:
                item["branch"] = validate_branch(fields.get("branch") or "")
            if any(key in fields for key in ("stateBucket", "stateRegion", "lockTable")):
                state = _state(fields, current=item)
                item["stateBucket"] = state["bucket"]
                item["stateRegion"] = state["region"]
                item["lockTable"] = state["lockTable"]
            if "roots" in fields:
                item["roots"] = _roots(fields.get("roots"))
        snapshot = _snapshot(item, files=files, token=token)
        model = _analyze_snapshot(item, snapshot["files"], token)
        for skipped in snapshot.get("skipped") or []:
            if skipped.get("path"):
                model["undetermined"].append(f"Did not read {skipped['path']}: {skipped['reason']}")
        generated = generate(model)
        title, body = proposal_text(model, sorted(generated))
        item["pipeline"] = model
        item["status"] = "ready"
        proposal = None
        if not dry_run:
            gh = resolve_token(item.get("installationId"))
            proposal = open_pull_request(
                item["repo"], item.get("branch") or "main", generated, title, body, gh,
            )
            item["lastProposal"] = {
                "branch": proposal["branch"],
                "prUrl": proposal.get("prUrl"),
                "prNumber": proposal.get("prNumber"),
                "commitSha": proposal.get("commitSha"),
                "createdAt": int(time.time()),
            }
            item["status"] = "proposed"
            _audit(user, repo_id, "terraform_repo_proposed", {
                "repo": item.get("repo"),
                "branch": proposal["branch"],
                "prNumber": proposal.get("prNumber"),
            })
    finally:
        del token
    item["updatedAt"] = int(time.time())
    _save(item)
    payload = _public(item)
    payload["proposal"] = {
        "dryRun": dry_run,
        "title": title,
        "files": sorted(generated),
    }
    if dry_run:
        payload["proposal"]["contents"] = generated
    else:
        payload["proposal"]["pullRequest"] = proposal
    return _response(200, payload)


def _fill_pipeline(item, *, files, token):
    snapshot = _snapshot(item, files=files, token=token)
    if snapshot is None:
        item["status"] = "connected"
        item["message"] = "Add a GitHub App installation or a file snapshot, then discover the repository."
        return
    model = _analyze_snapshot(item, snapshot["files"], token)
    for skipped in snapshot.get("skipped") or []:
        if skipped.get("path"):
            model["undetermined"].append(f"Did not read {skipped['path']}: {skipped['reason']}")
    item["pipeline"] = model
    item["status"] = "ready" if model.get("roots") or model.get("engines") else "connected"
    item.pop("message", None)


def _analyze_snapshot(item, files, token):
    state = {
        "bucket": item.get("stateBucket"),
        "region": item.get("stateRegion"),
        "lockTable": item.get("lockTable"),
    }
    selected = item.get("roots") or None
    preview = analyze(
        files,
        repo=item["repo"],
        branch=item.get("branch") or "main",
        mode=item.get("mode") or "coexist",
        state=state,
        selected_roots=selected,
    )
    api = _tfc_api(preview, token)
    if api is None:
        return preview
    return analyze(
        files,
        repo=item["repo"],
        branch=item.get("branch") or "main",
        mode=item.get("mode") or "coexist",
        state=state,
        selected_roots=selected,
        tfc_api=api,
    )


def _tfc_api(preview, token):
    if not token:
        return {"reachable": False, "reason": "no token"} if _uses_tfc(preview) else None
    hosts = set()
    orgs = set()
    for root in preview.get("roots") or []:
        backend = root.get("backend") or {}
        if backend.get("type") not in {"cloud", "remote"} and not any(
            source.startswith("tfe_provider:") for source in root.get("sources") or []
        ):
            continue
        if isinstance(backend.get("hostname"), str):
            hosts.add(backend["hostname"])
        if isinstance(backend.get("organization"), str):
            orgs.add(backend["organization"])
    if len(hosts) != 1 or len(orgs) != 1:
        return {
            "reachable": False,
            "reason": "the tree does not name one Terraform Cloud hostname and organization",
        }
    return fetch_tfc(next(iter(hosts)), next(iter(orgs)), token)


def _uses_tfc(model) -> bool:
    for root in model.get("roots") or []:
        if (root.get("backend") or {}).get("type") in {"cloud", "remote"}:
            return True
        if any(source.startswith("tfe_provider:") for source in root.get("sources") or []):
            return True
    return False


def _snapshot(item, *, files, token):
    if files is not None:
        _check_files(files)
        return {"files": files, "skipped": []}
    gh = resolve_token(item.get("installationId"))
    if not gh:
        return None
    return fetch_files(item["repo"], item.get("branch") or "main", gh)


def _check_files(files):
    if not isinstance(files, dict):
        raise PipelineError("files must be an object of path to text")
    if len(files) > MAX_SNAPSHOT_FILES:
        raise PipelineError("file snapshot has too many files")
    total = 0
    for path, content in files.items():
        if not isinstance(path, str) or not isinstance(content, str):
            raise PipelineError("files must be an object of path to text")
        total += len(content.encode("utf-8"))
        if total > MAX_SNAPSHOT_BYTES:
            raise PipelineError("file snapshot is too large")


def _read_body(event):
    raw = event.get("body") or "{}"
    if raw in ("", None):
        raw = "{}"
    data = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
    if not isinstance(data, dict):
        raise PipelineError("Request body must be a JSON object")
    token = data.pop("tfcToken", None)
    files = data.pop("files", None)
    return data, token, files


def _mode(value):
    if value not in {"coexist", "adopt"}:
        raise PipelineError("mode must be coexist or adopt")
    return value


def _roots(value):
    if value in (None, []):
        return []
    if not isinstance(value, list):
        raise PipelineError("roots must be a list of directory paths")
    return [validate_root_path(path) for path in value]


def _installation(value):
    if value in (None, ""):
        return None
    text = str(value)
    if not text.isdigit():
        raise PipelineError("installationId must be digits")
    return text


def _state(fields, current=None):
    current = current or {}
    bucket = fields.get("stateBucket", current.get("stateBucket"))
    region = fields.get("stateRegion", current.get("stateRegion"))
    lock = fields.get("lockTable", current.get("lockTable"))
    # validate by running the same checks analyze uses
    from terraform_ci import _state_fields
    parsed = _state_fields({"bucket": bucket, "region": region, "lockTable": lock})
    return parsed


def _require_admin(user):
    if user.get("role") != "Admin":
        return _response(403, {"error": "Admin role required"})
    return None


def _for_tenant(tenant_id):
    if _offline():
        return [row for row in _load_mock() if row.get("tenantId") == tenant_id]
    table = dynamodb.Table(TABLE_NAME)
    response = table.query(IndexName="TenantIndex", KeyConditionExpression=Key("tenantId").eq(tenant_id))
    return response.get("Items") or []


def _owned(tenant_id, repo_id):
    if _offline():
        for row in _load_mock():
            if row.get("id") == repo_id and row.get("tenantId") == tenant_id:
                return row
        return None
    item = dynamodb.Table(TABLE_NAME).get_item(Key={"id": repo_id}).get("Item")
    if not item or item.get("tenantId") != tenant_id:
        return None
    return item


def _save(item):
    stored = _dynamo_safe(item)
    if _offline():
        rows = [row for row in _load_mock() if row.get("id") != stored["id"]]
        rows.append(stored)
        _write_mock(rows)
        return
    dynamodb.Table(TABLE_NAME).put_item(Item=stored)


def _dynamo_safe(value):
    if isinstance(value, dict):
        return {key: _dynamo_safe(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_dynamo_safe(item) for item in value if item is not None]
    if isinstance(value, float):
        return str(value)
    return value


def _public(item):
    shown = dict(item)
    pipeline = shown.get("pipeline") or {}
    if isinstance(pipeline, str):
        shown["pipeline"] = json.loads(pipeline)
    return _dynamo_safe(shown)


def _offline():
    return bool(os.environ.get("IS_OFFLINE"))


def _load_mock():
    if not os.path.exists(MOCK_FILE):
        return []
    with open(MOCK_FILE, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    return data if isinstance(data, list) else []


def _write_mock(rows):
    with open(MOCK_FILE, "w", encoding="utf-8") as handle:
        json.dump(rows, handle)


def _audit(user, repo_id, action, details):
    try:
        log_action(
            user["tenantId"], repo_id, action, details,
            user.get("email", ""), "success", category="terraform_repo",
        )
    except Exception:
        log.warning("audit write failed", action=action)


def _endswith(target: str, suffix: str) -> bool:
    return target.rstrip("/").endswith(suffix)


def _response(status, body):
    return {
        "statusCode": status,
        "headers": CORS_HEADERS,
        "body": json.dumps(body, default=decimal_default),
    }
