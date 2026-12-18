"""Detect CI around a Terraform or OpenTofu repo and describe a FleetMarshal pipeline.

The module is pure: it reads a file tree (path to text) and returns a model.
It does not call GitHub, Terraform Cloud, or AWS. Callers pass a Terraform
Cloud API payload when they have one. Generation returns file contents for a
pull request. It does not write to a repository.
"""

from __future__ import annotations

import json
import posixpath
import re
from typing import Any, Callable
from urllib.parse import quote


class PipelineError(ValueError):
    """The tree or the model cannot produce the requested pipeline."""


SCHEMA = "fleetmarshal.pipeline/v1"
TFC_HOST = "app.terraform.io"
PROPOSAL_BRANCH_PREFIX = "fleetmarshal/"
APPLY_LABEL = "fleetmarshal-apply"
APPLY_ENVIRONMENT = "fleetmarshal-apply"

_PATH_RE = re.compile(
    r"^(?:\.|[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_][A-Za-z0-9_.-]*)*)$"
)
_VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:[-.][A-Za-z0-9.]+)?$")
_BUCKET_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_REGION_RE = re.compile(r"^[a-z]{2}-[a-z]+-\d+$")
_LOCK_RE = re.compile(r"^[A-Za-z0-9_.-]{3,255}$")
_CRON_RE = re.compile(r"^[0-9A-Za-z*/, -]+$")
_HOST_RE = re.compile(r"^(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,63}$")
_ORG_RE = re.compile(r"^[A-Za-z0-9_-]{1,90}$")
_ACCOUNT_RE = re.compile(r"\b(\d{12})\b")
_SECRET_NAME_RE = re.compile(r"(secret|password|token|credential|private)", re.I)

_SKIP_DIRS = {".terraform", ".git", "node_modules", "vendor", ".terragrunt-cache"}
_ENGINE_BASENAMES = {
    "Jenkinsfile": "jenkins",
    ".gitlab-ci.yml": "gitlab_ci",
    "bitbucket-pipelines.yml": "bitbucket_pipelines",
    "azure-pipelines.yml": "azure_pipelines",
    "azure-pipelines.yaml": "azure_pipelines",
    "atlantis.yaml": "atlantis",
    "atlantis.yml": "atlantis",
    "env0.yml": "env0",
    "env0.yaml": "env0",
}


def validate_repo(repo: str) -> str:
    if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise PipelineError("repo must look like owner/name")
    owner, name = repo.split("/", 1)
    if owner in {".", ".."} or name in {".", ".."}:
        raise PipelineError("repo must look like owner/name")
    return repo


def validate_branch(branch: str) -> str:
    if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9_./-]{1,200}", branch):
        raise PipelineError("branch contains unsupported characters")
    if branch.startswith("-") or ".." in branch.split("/"):
        raise PipelineError("branch contains unsupported characters")
    return branch


def validate_root_path(path: str) -> str:
    if not isinstance(path, str) or not _PATH_RE.fullmatch(path):
        raise PipelineError(f"unsupported Terraform root path: {path!r}")
    if any(part in _SKIP_DIRS for part in path.split("/")):
        raise PipelineError(f"unsupported Terraform root path: {path!r}")
    return path


def _literal(node: Any) -> Any:
    if isinstance(node, dict) and "literal" in node:
        return node["literal"]
    return None


def _is_sensitive_name(name: str) -> bool:
    return bool(_SECRET_NAME_RE.search(name or ""))


def _code_indexes(text: str) -> list[int]:
    """Indexes of characters that are not inside comments, strings, or heredocs."""
    indexes: list[int] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c == "#":
            nxt = text.find("\n", i)
            i = n if nxt < 0 else nxt
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            nxt = text.find("\n", i)
            i = n if nxt < 0 else nxt
            continue
        if c == "/" and i + 1 < n and text[i + 1] == "*":
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
            continue
        if c in "\"'":
            i = _skip_quoted(text, i)
            continue
        if c == "<" and text.startswith("<<", i):
            i = _skip_heredoc(text, i)
            continue
        indexes.append(i)
        i += 1
    return indexes


def _skip_quoted(text: str, i: int) -> int:
    quote = text[i]
    i += 1
    n = len(text)
    while i < n:
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == quote:
            return i + 1
        if text[i] == "\n":
            return i
        i += 1
    return n


def _skip_heredoc(text: str, i: int) -> int:
    match = re.match(r"<<[-~]?([A-Za-z0-9_]+)", text[i:])
    if not match:
        return min(len(text), i + 2)
    marker = match.group(1)
    line_end = text.find("\n", i)
    if line_end < 0:
        return len(text)
    rest = text[line_end + 1:]
    found = re.search(rf"(?m)^[ \t]*{re.escape(marker)}[ \t]*$", rest)
    if not found:
        return len(text)
    return line_end + 1 + found.end()


def parse_hcl_blocks(text: str) -> list[tuple[str, str]]:
    """Return top-level HCL blocks as (header, inner) pairs."""
    if not text:
        return []
    indexes = _code_indexes(text)
    blocks: list[tuple[str, str]] = []
    pos = 0
    while pos < len(indexes):
        if text[indexes[pos]] != "{":
            pos += 1
            continue
        open_at = indexes[pos]
        depth = 0
        end_at = None
        scan = pos
        while scan < len(indexes):
            ch = text[indexes[scan]]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    end_at = indexes[scan]
                    pos = scan + 1
                    break
            scan += 1
        if end_at is None:
            break
        line_start = text.rfind("\n", 0, open_at) + 1
        header = text[line_start:open_at].strip()
        if header.endswith("="):
            header = header[:-1].strip()
        if header:
            blocks.append((header, text[open_at + 1:end_at]))
    return blocks


def _assignments(text: str) -> dict[str, Any]:
    code = set(_code_indexes(text))
    depth = 0
    offset = 0
    found: dict[str, Any] = {}
    for line in text.splitlines(True):
        start_depth = depth
        opens = 0
        for index, ch in enumerate(line):
            absolute = offset + index
            if absolute not in code:
                continue
            if ch == "{":
                depth += 1
                opens += 1
            elif ch == "}":
                depth -= 1
        if start_depth == 0 and opens == 0:
            stripped = line.split("#", 1)[0].strip()
            match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", stripped)
            if match:
                found[match.group(1)] = _parse_value(match.group(2).rstrip(",").strip())
        offset += len(line)
    return found


def _parse_value(raw: str) -> dict[str, Any]:
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        inner = raw[1:-1]
        if "${" in inner or "%{" in inner or "\\" in raw:
            if "\\" not in raw and "${" not in inner and "%{" not in inner:
                return {"literal": inner}
            if "${" in inner or "%{" in inner:
                return {"ref": raw}
            return {"literal": inner.replace('\\"', '"').replace("\\\\", "\\")}
        return {"literal": inner}
    if raw in {"true", "false"}:
        return {"literal": raw == "true"}
    if re.fullmatch(r"-?\d+", raw):
        return {"literal": int(raw)}
    if raw.startswith("["):
        parts = re.findall(r'"([^"\\]*)"', raw)
        if parts and "${" not in raw:
            return {"literal": parts}
        return {"ref": raw}
    return {"ref": raw}


def _version_pin(value: str | None) -> str | None:
    if not value:
        return None
    text = value.strip().lstrip("v")
    if _VERSION_RE.fullmatch(text):
        return text
    match = re.fullmatch(r"=\s*v?([0-9]+\.[0-9]+\.[0-9]+(?:[-.][A-Za-z0-9.]+)?)", text)
    if match:
        return match.group(1)
    return None


def _safe_bucket(value: str | None) -> str | None:
    if isinstance(value, str) and _BUCKET_RE.fullmatch(value):
        return value
    return None


def _safe_region(value: str | None) -> str | None:
    if isinstance(value, str) and _REGION_RE.fullmatch(value):
        return value
    return None


def _safe_lock(value: str | None) -> str | None:
    if isinstance(value, str) and _LOCK_RE.fullmatch(value):
        return value
    return None


def _dir_of(path: str) -> str:
    parent = posixpath.dirname(path)
    return parent if parent not in {"", "/"} else "."


def _interesting_files(files: dict[str, str]) -> dict[str, str]:
    kept = {}
    for path, content in files.items():
        if not isinstance(path, str) or not isinstance(content, str):
            continue
        parts = [part for part in path.split("/") if part]
        if any(part in _SKIP_DIRS for part in parts):
            continue
        if ".." in parts:
            continue
        kept["/".join(parts)] = content
    return kept


def _group_by_dir(files: dict[str, str], suffix: str) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for path in files:
        if path.endswith(suffix):
            grouped.setdefault(_dir_of(path), []).append(path)
    return grouped


def _backend_from_terraform(inner: str) -> dict[str, Any] | None:
    for header, body in parse_hcl_blocks(inner):
        kind = None
        if header == "cloud" or header.startswith("cloud "):
            kind = "cloud"
        else:
            match = re.fullmatch(r'backend\s+"([^"]+)"', header)
            if match:
                kind = match.group(1)
        if not kind:
            continue
        values = _assignments(body)
        nested = {name: _assignments(block) for name, block in parse_hcl_blocks(body)}
        workspaces = nested.get("workspaces", {})
        info: dict[str, Any] = {"type": kind}
        for key in ("bucket", "key", "region", "hostname", "organization", "dynamodb_table"):
            lit = _literal(values.get(key))
            if isinstance(lit, str):
                info[key] = lit
        workspace = _literal(workspaces.get("name")) or _literal(values.get("workspace"))
        if isinstance(workspace, str):
            info["workspace"] = workspace
        tags = _literal(workspaces.get("tags")) or _literal(workspaces.get("tag_names"))
        if isinstance(tags, list):
            info["tags"] = [tag for tag in tags if isinstance(tag, str)]
        encrypt = _literal(values.get("encrypt"))
        if isinstance(encrypt, bool):
            info["encrypt"] = encrypt
        if kind in {"cloud", "remote"} and "hostname" not in info:
            info["hostname"] = TFC_HOST
            info["hostnameAssumed"] = True
        return info
    return None


def discover_roots(files: dict[str, str]) -> tuple[list[dict[str, Any]], list[str]]:
    """Find Terraform roots (a backend or cloud block) and other directories with .tf files."""
    files = _interesting_files(files)
    tf_dirs = _group_by_dir(files, ".tf")
    for path in list(files):
        if path.endswith(".tf.json"):
            tf_dirs.setdefault(_dir_of(path), []).append(path)
    roots = []
    candidates = []
    for directory, paths in sorted(tf_dirs.items()):
        backend = None
        backend_file = None
        required = None
        for path in sorted(paths):
            if not path.endswith(".tf"):
                continue
            for header, inner in parse_hcl_blocks(files[path]):
                if header != "terraform" and not header.startswith("terraform "):
                    continue
                found = _backend_from_terraform(inner)
                if found and backend is None:
                    backend = found
                    backend_file = path
                if required is None:
                    required = _literal(_assignments(inner).get("required_version"))
        version_file = files.get(f"{directory}/.terraform-version" if directory != "." else ".terraform-version")
        if version_file is None and directory != ".":
            version_file = None
        pin = _version_pin(version_file.strip() if isinstance(version_file, str) else None)
        if pin is None and isinstance(required, str):
            pin = _version_pin(required)
        if backend is None:
            candidates.append(directory)
            continue
        roots.append({
            "path": directory,
            "name": "root" if directory == "." else posixpath.basename(directory),
            "tool": "terraform",
            "version": pin,
            "versionConstraint": required if isinstance(required, str) and pin is None else None,
            "versionSource": (
                ".terraform-version" if pin and isinstance(version_file, str) else
                "required_version" if pin else None
            ),
            "backend": backend,
            "backendFile": backend_file,
            "triggers": [],
            "schedule": None,
            "variables": [],
            "secrets": [],
            "approvals": False,
            "policyChecks": [],
            "dependsOn": [],
            "accounts": [],
            "regions": [],
            "sources": [f"backend:{backend_file}"],
        })
    for path, content in files.items():
        if posixpath.basename(path) != "terragrunt.hcl":
            continue
        directory = _dir_of(path)
        if any(root["path"] == directory for root in roots):
            for root in roots:
                if root["path"] == directory:
                    root["tool"] = "terragrunt"
                    root["sources"].append(f"terragrunt:{path}")
            continue
        roots.append({
            "path": directory,
            "name": "root" if directory == "." else posixpath.basename(directory),
            "tool": "terragrunt",
            "version": None,
            "versionConstraint": None,
            "versionSource": None,
            "backend": {"type": "unknown"},
            "backendFile": None,
            "triggers": [],
            "schedule": None,
            "variables": [],
            "secrets": [],
            "approvals": False,
            "policyChecks": [],
            "dependsOn": [],
            "accounts": [],
            "regions": [],
            "sources": [f"terragrunt:{path}"],
        })
        if directory in candidates:
            candidates.remove(directory)
    _attach_providers(files, roots)
    _attach_terragrunt_dependencies(files, roots)
    return roots, candidates


def _attach_providers(files: dict[str, str], roots: list[dict[str, Any]]) -> None:
    by_path = {root["path"]: root for root in roots}
    for path, content in files.items():
        if not path.endswith(".tf"):
            continue
        root = by_path.get(_dir_of(path))
        if root is None:
            continue
        for header, inner in parse_hcl_blocks(content):
            if not (header == 'provider "aws"' or header.startswith('provider "aws"')):
                continue
            values = _assignments(inner)
            region = _safe_region(_literal(values.get("region")) if isinstance(_literal(values.get("region")), str) else None)
            if region and region not in root["regions"]:
                root["regions"].append(region)
            accounts = _literal(values.get("allowed_account_ids"))
            if isinstance(accounts, list):
                for account in accounts:
                    if isinstance(account, str) and _ACCOUNT_RE.fullmatch(account) and account not in root["accounts"]:
                        root["accounts"].append(account)
            for block_header, block_body in parse_hcl_blocks(inner):
                if block_header != "assume_role":
                    continue
                role_arn = _literal(_assignments(block_body).get("role_arn"))
                if isinstance(role_arn, str):
                    match = re.search(r"arn:aws:iam::(\d{12}):role/", role_arn)
                    if match and match.group(1) not in root["accounts"]:
                        root["accounts"].append(match.group(1))


def _attach_terragrunt_dependencies(files: dict[str, str], roots: list[dict[str, Any]]) -> None:
    known = {root["path"] for root in roots}
    by_path = {root["path"]: root for root in roots}
    for path, content in files.items():
        if posixpath.basename(path) != "terragrunt.hcl":
            continue
        directory = _dir_of(path)
        root = by_path.get(directory)
        if root is None:
            continue
        for header, inner in parse_hcl_blocks(content):
            if not header.startswith("dependency "):
                continue
            config_path = _literal(_assignments(inner).get("config_path"))
            if not isinstance(config_path, str):
                continue
            resolved = posixpath.normpath(posixpath.join(directory if directory != "." else "", config_path))
            if resolved in {".", ""}:
                resolved = "."
            if resolved.startswith("..") or resolved not in known:
                continue
            if resolved not in root["dependsOn"] and resolved != directory:
                root["dependsOn"].append(resolved)


def _engine(kind: str, paths: list[str], runs: bool, summary: str, **extra: Any) -> dict[str, Any]:
    item = {"kind": kind, "paths": paths, "runsTerraform": runs, "summary": summary}
    item.update(extra)
    return item


def _on_section(text: str) -> str:
    match = re.search(r"(?m)^on:[ \t]*(.*)$", text)
    if not match:
        return ""
    inline = match.group(1).strip()
    if inline:
        return inline
    lines = []
    for line in text[match.end():].splitlines():
        if line and not line[0].isspace():
            break
        lines.append(line)
    return "\n".join(lines)


def _triggers_from_on(section: str) -> tuple[list[str], list[str]]:
    triggers = []
    if re.search(r"\bpull_request\b", section):
        triggers.append("pull_request")
    if re.search(r"\bpush\b", section):
        triggers.append("push")
    if "schedule" in section:
        triggers.append("schedule")
    if "workflow_dispatch" in section:
        triggers.append("manual")
    crons = re.findall(r"cron:\s*['\"]([^'\"]+)['\"]", section)
    return triggers, crons


def _workflow_dirs(text: str) -> list[str]:
    found = re.findall(r"working-directory:\s*['\"]?([A-Za-z0-9_./-]+)", text)
    cleaned = []
    for item in found:
        item = item.rstrip("/")
        if item in {"", ".", "${{"}:
            continue
        if _PATH_RE.fullmatch(item):
            cleaned.append(item)
    return cleaned


def _commands_tool(text: str) -> str | None:
    if re.search(r"\bterragrunt\b", text):
        return "terragrunt"
    if re.search(r"\btofu\b", text) or "setup-opentofu" in text:
        return "opentofu"
    if re.search(r"\bterraform\b", text) or "setup-terraform" in text:
        return "terraform"
    return None


def _collect_names(text: str) -> tuple[list[str], list[str]]:
    secrets = []
    for name in re.findall(r"secrets\.([A-Z][A-Z0-9_]*)", text):
        if name not in secrets and name != "GITHUB_TOKEN":
            secrets.append(name)
    variables = []
    for name in re.findall(r"\bTF_VAR_([A-Za-z0-9_]+)\b", text):
        if name not in variables:
            variables.append(name)
    return secrets, variables


def detect_engines(files: dict[str, str]) -> list[dict[str, Any]]:
    files = _interesting_files(files)
    engines: list[dict[str, Any]] = []
    workflows = sorted(
        path for path in files
        if "/.github/workflows/" in f"/{path}" and path.endswith((".yml", ".yaml"))
    )
    if workflows:
        runs = False
        triggers: list[str] = []
        crons: list[str] = []
        directories: list[str] = []
        secrets: list[str] = []
        variables: list[str] = []
        approvals = False
        tool = None
        versions: list[str] = []
        for path in workflows:
            text = files[path]
            command = _commands_tool(text)
            if command:
                runs = True
                tool = tool or command
            section_triggers, section_crons = _triggers_from_on(_on_section(text))
            for item in section_triggers:
                if item not in triggers:
                    triggers.append(item)
            crons.extend(cron for cron in section_crons if cron not in crons)
            for directory in _workflow_dirs(text):
                if directory not in directories:
                    directories.append(directory)
            file_secrets, file_vars = _collect_names(text)
            secrets.extend(name for name in file_secrets if name not in secrets)
            variables.extend(name for name in file_vars if name not in variables)
            if re.search(r"(?m)^\s*environment:\s*['\"]?[A-Za-z0-9_-]+", text):
                approvals = True
            for version in re.findall(
                r"(?:terraform_version|terraform-version|tofu_version|tofu-version):\s*['\"]?v?([0-9][A-Za-z0-9.-]*)",
                text,
            ):
                pin = _version_pin(version)
                if pin and pin not in versions:
                    versions.append(pin)
        summary = (
            "GitHub Actions runs Terraform."
            if runs else
            "GitHub Actions workflows are present and do not run Terraform."
        )
        engines.append(_engine(
            "github_actions", workflows, runs, summary,
            triggers=triggers, crons=crons, directories=directories,
            secrets=secrets, variables=variables, approvals=approvals,
            tool=tool, versions=versions,
        ))

    for path in sorted(files):
        name = posixpath.basename(path)
        kind = _ENGINE_BASENAMES.get(name)
        if name.startswith("Jenkinsfile"):
            kind = "jenkins"
        if "/.spacelift/" in f"/{path}" or name.startswith("spacelift"):
            kind = kind or "spacelift"
        if "/.env0/" in f"/{path}":
            kind = kind or "env0"
        if "/.scalr/" in f"/{path}" or name.startswith("scalr"):
            kind = kind or "scalr"
        if kind is None:
            continue
        text = files[path]
        tool = _commands_tool(text)
        runs = tool is not None or kind == "atlantis"
        secrets, variables = _collect_names(text)
        extra: dict[str, Any] = {
            "triggers": [],
            "crons": [],
            "directories": [],
            "secrets": secrets,
            "variables": variables,
            "approvals": bool(re.search(r"\b(input|approval|when:\s*manual)\b", text)),
            "tool": tool,
            "versions": [],
        }
        if kind == "atlantis":
            projects = _parse_atlantis(text)
            extra["projects"] = projects
            extra["directories"] = [project["dir"] for project in projects if project.get("dir")]
            extra["versions"] = [project["version"] for project in projects if project.get("version")]
            extra["triggers"] = ["pull_request"]
            runs = True
        elif kind == "jenkins":
            if re.search(r"\bcron\s*\(", text) or re.search(r"\bpollSCM\b", text):
                extra["triggers"].append("schedule")
            if re.search(r"\bpollSCM\b|\bgithubPush\b", text):
                extra["triggers"].append("push")
            extra["triggers"].append("manual")
        elif kind == "gitlab_ci":
            if "merge_request" in text:
                extra["triggers"].append("pull_request")
            if re.search(r"(?m)^\s*(only|rules):", text):
                extra["triggers"].append("push")
            if "when: manual" in text:
                extra["approvals"] = True
        summary = f"{kind} {'runs Terraform' if runs else 'is present and does not mention Terraform'}."
        engines.append(_engine(kind, [path], runs, summary, **extra))

    if any(posixpath.basename(path) == "terragrunt.hcl" for path in files):
        paths = sorted(path for path in files if posixpath.basename(path) == "terragrunt.hcl")
        engines.append(_engine(
            "terragrunt", paths, True, "Terragrunt configures one or more roots.",
            triggers=[], directories=[_dir_of(path) for path in paths],
        ))
    return engines


def _parse_atlantis(text: str) -> list[dict[str, Any]]:
    index = re.search(r"(?m)^projects:\s*$", text)
    if not index:
        return []
    section = text[index.end():]
    stop = re.search(r"(?m)^[A-Za-z0-9_-]+:\s*$", section)
    if stop:
        section = section[:stop.start()]
    projects = []
    for chunk in re.split(r"(?m)^\s*-\s+", section)[1:]:
        directory = _yaml_scalar(chunk, "dir")
        version = _version_pin(_yaml_scalar(chunk, "terraform_version"))
        if directory and _PATH_RE.fullmatch(directory):
            projects.append({
                "name": _yaml_scalar(chunk, "name"),
                "dir": directory,
                "version": version,
            })
    return projects


def _yaml_scalar(text: str, key: str) -> str | None:
    match = re.search(rf"(?m)^\s*{re.escape(key)}:\s*['\"]?([^'\"\n#]+)", text)
    if not match:
        return None
    return match.group(1).strip()


def _tfe_resources(files: dict[str, str]) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {
        "workspaces": [],
        "variables": [],
        "policySets": [],
        "runTriggers": [],
        "variableSets": [],
        "provider": [],
    }
    for path, content in sorted(files.items()):
        if not path.endswith(".tf"):
            continue
        for header, inner in parse_hcl_blocks(content):
            values = _assignments(inner)
            workspace = re.fullmatch(r'resource\s+"tfe_workspace"\s+"([^"]+)"', header)
            variable = re.fullmatch(r'resource\s+"tfe_variable"\s+"([^"]+)"', header)
            policy = re.fullmatch(r'resource\s+"tfe_policy_set"\s+"([^"]+)"', header)
            trigger = re.fullmatch(r'resource\s+"tfe_run_trigger"\s+"([^"]+)"', header)
            varset = re.fullmatch(r'resource\s+"tfe_variable_set"\s+"([^"]+)"', header)
            if header == 'provider "tfe"' or header.startswith('provider "tfe"'):
                found["provider"].append({"path": path, "hostname": _literal(values.get("hostname"))})
            elif workspace:
                found["workspaces"].append({
                    "label": workspace.group(1),
                    "path": path,
                    "name": _literal(values.get("name")),
                    "organization": _literal(values.get("organization")),
                    "workingDirectory": _literal(values.get("working_directory")) or "",
                    "terraformVersion": _version_pin(
                        _literal(values.get("terraform_version"))
                        if isinstance(_literal(values.get("terraform_version")), str) else None
                    ),
                    "tags": _literal(values.get("tag_names")) if isinstance(_literal(values.get("tag_names")), list) else [],
                    "triggerPrefixes": (
                        _literal(values.get("trigger_prefixes"))
                        if isinstance(_literal(values.get("trigger_prefixes")), list) else []
                    ),
                })
            elif variable:
                key = _literal(values.get("key"))
                if not isinstance(key, str):
                    continue
                workspace_ref = values.get("workspace_id", {}).get("ref", "")
                label = None
                match = re.search(r"tfe_workspace\.([A-Za-z0-9_]+)\.id", str(workspace_ref))
                if match:
                    label = match.group(1)
                found["variables"].append({
                    "path": path,
                    "key": key,
                    "sensitive": bool(_literal(values.get("sensitive"))),
                    "workspaceLabel": label,
                })
            elif policy:
                found["policySets"].append({
                    "path": path,
                    "name": _literal(values.get("name")),
                    "kind": _literal(values.get("kind")) or "sentinel",
                })
            elif trigger:
                def _label(node: Any) -> str | None:
                    match = re.search(r"tfe_workspace\.([A-Za-z0-9_]+)\.id", str(node.get("ref", "")))
                    return match.group(1) if match else None
                found["runTriggers"].append({
                    "path": path,
                    "workspaceLabel": _label(values.get("workspace_id", {})),
                    "sourceLabel": _label(values.get("sourceable_id", {})),
                })
            elif varset:
                found["variableSets"].append({
                    "path": path,
                    "name": _literal(values.get("name")),
                })
    return found


def _ensure_root(roots: list[dict[str, Any]], candidates: list[str], directory: str, source: str) -> dict[str, Any] | None:
    directory = directory or "."
    if not _PATH_RE.fullmatch(directory):
        return None
    for root in roots:
        if root["path"] == directory:
            if source not in root["sources"]:
                root["sources"].append(source)
            return root
    if directory not in candidates and directory != ".":
        return None
    root = {
        "path": directory,
        "name": "root" if directory == "." else posixpath.basename(directory),
        "tool": "terraform",
        "version": None,
        "versionConstraint": None,
        "versionSource": None,
        "backend": {"type": "unknown"},
        "backendFile": None,
        "triggers": [],
        "schedule": None,
        "variables": [],
        "secrets": [],
        "approvals": False,
        "policyChecks": [],
        "dependsOn": [],
        "accounts": [],
        "regions": [],
        "sources": [source],
    }
    roots.append(root)
    if directory in candidates:
        candidates.remove(directory)
    return root


def _add_var(root: dict[str, Any], name: str, sensitive: bool, source: str) -> None:
    for existing in root["variables"]:
        if existing["name"] == name:
            existing["sensitive"] = existing["sensitive"] or sensitive
            return
    root["variables"].append({
        "name": name,
        "sensitive": sensitive or _is_sensitive_name(name),
        "source": source,
    })


def _add_secret(root: dict[str, Any], name: str, source: str) -> None:
    if any(item["name"] == name for item in root["secrets"]):
        return
    root["secrets"].append({"name": name, "source": source, "mapsTo": "ssm_or_secrets_manager"})


def _apply_tfvars(files: dict[str, str], roots: list[dict[str, Any]]) -> None:
    """Record tfvars names only. Values stay out of the model."""
    for path in sorted(files):
        if not path.endswith((".tfvars", ".auto.tfvars")):
            continue
        directory = _dir_of(path)
        targets = list(roots) if directory == "." else [root for root in roots if root["path"] == directory]
        for line in files[path].splitlines():
            stripped = line.split("#", 1)[0].strip()
            match = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*=", stripped)
            if not match:
                continue
            for root in targets:
                _add_var(root, match.group(1), _is_sensitive_name(match.group(1)), f"tfvars:{path}")


def _apply_engines(roots: list[dict[str, Any]], engines: list[dict[str, Any]]) -> None:
    known = {root["path"] for root in roots}
    for engine in engines:
        if not engine.get("runsTerraform"):
            continue
        raw_dirs = engine.get("directories") or []
        directories = [d for d in raw_dirs if d in known]
        if raw_dirs and not directories:
            targets = []
        elif directories:
            targets = [root for root in roots if root["path"] in directories]
        else:
            targets = list(roots)
        for root in targets:
            source = f"{engine['kind']}:{engine['paths'][0]}"
            if source not in root["sources"]:
                root["sources"].append(source)
            for trigger in engine.get("triggers") or []:
                if trigger not in root["triggers"]:
                    root["triggers"].append(trigger)
            if engine.get("approvals"):
                root["approvals"] = True
            if engine.get("tool") == "opentofu":
                root["tool"] = "opentofu"
            elif engine.get("tool") == "terragrunt" and root["tool"] != "terragrunt":
                root["tool"] = "terragrunt"
            versions = engine.get("versions") or []
            if root["version"] is None and len(versions) == 1:
                root["version"] = versions[0]
                root["versionSource"] = source
            for name in engine.get("variables") or []:
                _add_var(root, name, _is_sensitive_name(name), source)
            for name in engine.get("secrets") or []:
                _add_secret(root, name, source)
            crons = engine.get("crons") or []
            if len(crons) == 1 and root["schedule"] is None:
                root["schedule"] = crons[0]


def _apply_tfe(files: dict[str, str], roots: list[dict[str, Any]], candidates: list[str]) -> dict[str, Any]:
    parsed = _tfe_resources(files)
    label_dir = {}
    for workspace in parsed["workspaces"]:
        directory = workspace.get("workingDirectory") or ""
        if directory in {"", "."}:
            directory = "."
        elif not _PATH_RE.fullmatch(str(directory)):
            continue
        known_paths = {item["path"] for item in roots}
        if directory not in known_paths and directory not in candidates:
            parsed.setdefault("missing", []).append(workspace)
            continue
        label_dir[workspace["label"]] = directory
        root = _ensure_root(roots, candidates, directory, f"tfe_provider:{workspace['path']}")
        if root is None:
            parsed.setdefault("missing", []).append(workspace)
            continue
        backend = root["backend"]
        if isinstance(workspace.get("name"), str):
            root["name"] = workspace["name"]
            backend["workspace"] = workspace["name"]
        if workspace.get("terraformVersion"):
            root["version"] = workspace["terraformVersion"]
            root["versionSource"] = f"tfe_provider:{workspace['path']}"
        if backend.get("type") in {None, "unknown"}:
            root["backend"] = {
                "type": "cloud",
                "hostname": TFC_HOST,
                "hostnameAssumed": True,
                "organization": workspace.get("organization") if isinstance(workspace.get("organization"), str) else None,
                "workspace": workspace.get("name") if isinstance(workspace.get("name"), str) else None,
            }
            backend = root["backend"]
        elif isinstance(workspace.get("organization"), str):
            backend["organization"] = workspace["organization"]
    for variable in parsed["variables"]:
        directory = label_dir.get(variable.get("workspaceLabel"))
        root = next((item for item in roots if item["path"] == directory), None) if directory else None
        if root is None and len(roots) == 1:
            root = roots[0]
        if root is None:
            continue
        _add_var(root, variable["key"], bool(variable.get("sensitive")), f"tfe_provider:{variable['path']}")
    for policy in parsed["policySets"]:
        check = {"kind": policy.get("kind") or "sentinel", "name": policy.get("name"), "source": policy["path"]}
        for root in roots:
            if check not in root["policyChecks"]:
                root["policyChecks"].append(check)
    for trigger in parsed["runTriggers"]:
        source = label_dir.get(trigger.get("sourceLabel"))
        target = label_dir.get(trigger.get("workspaceLabel"))
        target_root = next((item for item in roots if item["path"] == target), None)
        if target_root and source and source not in target_root["dependsOn"] and source != target:
            target_root["dependsOn"].append(source)
            target_root["sources"].append(f"tfe_run_trigger:{trigger['path']}")
    if parsed["provider"] or parsed["workspaces"]:
        return parsed
    return parsed


def _cloud_engines(roots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    engines = []
    cloud_paths = []
    remote_paths = []
    tfe_paths = []
    for root in roots:
        for source in root["sources"]:
            if source.startswith("backend:") and root["backend"].get("type") == "cloud":
                cloud_paths.append(source.split(":", 1)[1])
            elif source.startswith("backend:") and root["backend"].get("type") == "remote":
                remote_paths.append(source.split(":", 1)[1])
            elif source.startswith("tfe_provider:"):
                tfe_paths.append(source.split(":", 1)[1])
    if cloud_paths:
        engines.append(_engine(
            "tfc_cloud", sorted(set(cloud_paths)), True,
            "A cloud block points this root at HCP Terraform or Terraform Enterprise.",
        ))
    if remote_paths:
        engines.append(_engine(
            "tfc_remote", sorted(set(remote_paths)), True,
            "A remote backend points this root at HCP Terraform or Terraform Enterprise.",
        ))
    if tfe_paths:
        engines.append(_engine(
            "tfe_provider", sorted(set(tfe_paths)), True,
            "tfe provider resources describe Terraform Cloud workspaces.",
        ))
    return engines


def _merge_tfc_api(roots: list[dict[str, Any]], api: dict[str, Any] | None, interview: list[str]) -> list[str]:
    used = []
    if not api:
        return used
    if not api.get("reachable"):
        reason = api.get("reason") or "the Terraform Cloud API did not answer"
        interview.append(
            f"Terraform Cloud API export was not used ({reason}). "
            "Workspace settings that live only in Terraform Cloud still need a token or the guided questions below."
        )
        return used
    used.append("tfc_api")
    by_dir = {root["path"]: root for root in roots}
    by_name = {root["name"]: root for root in roots}
    for workspace in api.get("workspaces") or []:
        directory = workspace.get("workingDirectory") or ""
        if directory in {"", "."}:
            directory = "."
        root = by_dir.get(directory) or by_name.get(workspace.get("name"))
        if root is None:
            interview.append(
                f"Terraform Cloud workspace {workspace.get('name') or '(unnamed)'} "
                "did not match a root in the repository."
            )
            continue
        source = "tfc_api"
        if source not in root["sources"]:
            root["sources"].insert(0, source)
        if workspace.get("terraformVersion") and _version_pin(str(workspace["terraformVersion"])):
            root["version"] = _version_pin(str(workspace["terraformVersion"]))
            root["versionSource"] = source
        backend = root["backend"]
        if isinstance(workspace.get("name"), str):
            backend["workspace"] = workspace["name"]
            root["name"] = workspace["name"]
        if isinstance(workspace.get("organization"), str):
            backend["organization"] = workspace["organization"]
        if isinstance(api.get("hostname"), str):
            backend["hostname"] = api["hostname"]
            backend.pop("hostnameAssumed", None)
        for variable in workspace.get("variables") or []:
            name = variable.get("name")
            if isinstance(name, str):
                _add_var(root, name, bool(variable.get("sensitive")), source)
        for prefix in workspace.get("triggerPrefixes") or []:
            if isinstance(prefix, str) and prefix not in root["sources"]:
                root["sources"].append(f"tfc_trigger_prefix:{prefix}")
    for policy in api.get("policySets") or []:
        check = {"kind": policy.get("kind") or "sentinel", "name": policy.get("name"), "source": "tfc_api"}
        for root in roots:
            if check not in root["policyChecks"]:
                root["policyChecks"].append(check)
    if api.get("policySets") is None:
        interview.append(
            "Terraform Cloud policy sets could not be read. Say whether Sentinel or OPA policies must be recreated."
        )
    return used


def _state_fields(state: dict[str, Any] | None) -> dict[str, str | None]:
    state = state or {}
    bucket = state.get("bucket") or state.get("stateBucket")
    region = state.get("region") or state.get("stateRegion")
    lock = state.get("lockTable") or state.get("lock_table")
    if bucket in {"", None}:
        bucket = None
    elif not _safe_bucket(bucket):
        raise PipelineError("stateBucket must be a DNS-style S3 bucket name")
    if region in {"", None}:
        region = None
    elif not _safe_region(region):
        raise PipelineError("stateRegion must look like us-east-1")
    if lock in {"", None}:
        lock = None
    elif not _safe_lock(lock):
        raise PipelineError("lockTable must be a DynamoDB table name")
    return {"bucket": bucket, "region": region, "lockTable": lock}


def _plan_state(root: dict[str, Any], state: dict[str, str | None]) -> None:
    backend = root.get("backend") or {}
    kind = backend.get("type")
    if kind == "s3":
        key = backend.get("key")
        key_ok = isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_./-]{1,200}", key or "") and ".." not in (key or "").split("/")
        reuse = bool(_safe_bucket(backend.get("bucket")) and key_ok and _safe_region(backend.get("region")))
    else:
        reuse = False
    if reuse:
        root["statePlan"] = "reuse"
        root["state"] = {
            "bucket": backend["bucket"],
            "key": backend["key"],
            "region": backend["region"],
            "lockTable": _safe_lock(backend.get("dynamodb_table")) or state.get("lockTable"),
        }
        return
    if state.get("bucket") and state.get("region"):
        slug = "root" if root["path"] == "." else root["path"]
        root["statePlan"] = "propose"
        root["state"] = {
            "bucket": state["bucket"],
            "key": f"fleetmarshal/{slug}/terraform.tfstate",
            "region": state["region"],
            "lockTable": state.get("lockTable"),
        }
        root["migration"] = "tfc" if kind in {"cloud", "remote"} else "backend_change"
        return
    root["statePlan"] = "blocked"
    root["state"] = {"bucket": None, "key": None, "region": None, "lockTable": state.get("lockTable")}


def _interview(roots: list[dict[str, Any]], engines: list[dict[str, Any]], tfc_used: list[str], parsed_tfe: dict[str, Any]) -> list[str]:
    notes = []
    if not roots:
        notes.append("No Terraform root with a backend block was found. Pass roots for directories you still want planned.")
    if not any(engine.get("runsTerraform") for engine in engines):
        notes.append("No CI file that runs Terraform was found. Say what currently plans and applies these roots.")
    for root in roots:
        label = root["path"]
        if not root.get("version"):
            constraint = root.get("versionConstraint")
            if constraint:
                notes.append(
                    f"{label} constrains Terraform to {constraint} and has no exact pin. "
                    "Set the TERRAFORM_VERSION repository variable."
                )
            else:
                notes.append(f"{label} has no Terraform version pin. Set the TERRAFORM_VERSION repository variable.")
        if not root.get("accounts"):
            notes.append(f"Could not tell which AWS account {label} applies to.")
        if not root.get("regions"):
            notes.append(f"Could not tell which AWS region {label} applies to.")
        if root.get("statePlan") == "blocked":
            notes.append(f"{label} needs a stateBucket and stateRegion in your account before FleetMarshal can propose a backend.")
        if root.get("migration") == "tfc":
            notes.append(
                f"{label} still uses HCP Terraform or Terraform Enterprise. "
                "The proposal includes an S3 backend and does not copy state. "
                "Pull state, init -migrate-state, and keep the old workspace until a plan is empty."
            )
        backend_file = root.get("backendFile")
        if root.get("statePlan") == "propose" and backend_file and not str(backend_file).endswith("/backend.tf") and backend_file != "backend.tf":
            notes.append(
                f"The backend for {label} is in {backend_file}. Move that block into backend.tf before the generated job can swap it."
            )
        if root.get("backend", {}).get("encrypt") is False:
            notes.append(
                f"{label} stores state with encrypt = false. A proposed backend turns encryption on. "
                "A reused backend is left as it is."
            )
        if root.get("tool") == "terragrunt":
            notes.append(f"Set the TERRAGRUNT_VERSION repository variable before {label} can run.")
        if not root.get("approvals"):
            notes.append(
                f"No approval gate was detected for {label}. "
                f"Adopt mode uses the GitHub environment {APPLY_ENVIRONMENT}. Add required reviewers there."
            )
        for check in root.get("policyChecks") or []:
            if check.get("kind") == "sentinel":
                notes.append(
                    f"Sentinel policy {check.get('name') or '(unnamed)'} is not translated. "
                    "Recreate it with OPA or conftest if you still need the check."
                )
                break
    for missing in parsed_tfe.get("missing") or []:
        notes.append(
            f"tfe workspace {missing.get('name') or missing.get('label')} "
            f"points at {missing.get('workingDirectory') or '.'}, which has no Terraform files in this tree."
        )
    if parsed_tfe.get("variableSets"):
        names = ", ".join(str(item.get("name")) for item in parsed_tfe["variableSets"] if item.get("name"))
        notes.append(
            f"Variable sets ({names or 'unnamed'}) were declared in the tfe provider. "
            "Confirm their members and map sensitive values to SSM or Secrets Manager. Values are not copied."
        )
    if "tfc_api" not in tfc_used and any(engine["kind"] in {"tfc_cloud", "tfc_remote", "tfe_provider"} for engine in engines):
        notes.append(
            "Terraform Cloud stores triggers, variable sets, run tasks, and agent pools outside the repository. "
            "Pass a token for a one-time API read, or answer the questions in this list. The token is not stored."
        )
    # Stable unique list.
    unique = []
    for note in notes:
        if note not in unique:
            unique.append(note)
    return unique


def analyze(
    files: dict[str, str],
    *,
    repo: str,
    branch: str,
    mode: str,
    state: dict[str, Any] | None = None,
    selected_roots: list[str] | None = None,
    tfc_api: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the neutral pipeline model from a repository snapshot."""
    repo = validate_repo(repo)
    branch = validate_branch(branch)
    if mode not in {"coexist", "adopt"}:
        raise PipelineError("mode must be coexist or adopt")
    state_fields = _state_fields(state)
    files = _interesting_files(files or {})
    roots, candidates = discover_roots(files)
    engines = detect_engines(files)
    parsed_tfe = _apply_tfe(files, roots, candidates)
    if parsed_tfe.get("provider") or parsed_tfe.get("workspaces"):
        pass
    engines.extend(_cloud_engines(roots))
    _apply_engines(roots, engines)
    _apply_tfvars(files, roots)
    if selected_roots is not None:
        chosen = []
        for path in selected_roots:
            path = validate_root_path(path)
            match = next((root for root in roots if root["path"] == path), None)
            if match is None:
                if path not in candidates:
                    raise PipelineError(f"unknown Terraform root: {path}")
                match = _ensure_root(roots, candidates, path, "selected")
            if match is not None:
                chosen.append(match)
        roots = chosen
    interview: list[str] = []
    tfc_used = _merge_tfc_api(roots, tfc_api, interview)
    for root in roots:
        _plan_state(root, state_fields)
        root["dependsOn"] = sorted(set(root["dependsOn"]))
        root["accounts"] = sorted(set(root["accounts"]))
        root["regions"] = sorted(set(root["regions"]))
    interview.extend(_interview(roots, engines, tfc_used, parsed_tfe))
    undetermined = list(interview)
    for engine in engines:
        if not engine.get("runsTerraform"):
            undetermined.append(f"{engine['paths'][0]} does not show a Terraform command.")
    return {
        "schema": SCHEMA,
        "repo": repo,
        "branch": branch,
        "mode": mode,
        "state": state_fields,
        "engines": engines,
        "roots": sorted(roots, key=lambda item: item["path"]),
        "candidates": sorted(candidates),
        "tfc": {
            "reachable": bool(tfc_api and tfc_api.get("reachable")),
            "sourcesUsed": tfc_used or (
                ["tfe_provider"] if parsed_tfe.get("workspaces") else
                ["cloud_block"] if any(root["backend"].get("type") in {"cloud", "remote"} for root in roots) else
                []
            ),
            "interview": interview,
        },
        "undetermined": undetermined,
    }


def fetch_tfc(hostname: str, organization: str, token: str, getter: Callable[[str, str], dict] | None = None) -> dict[str, Any]:
    """Read workspaces, variable names, and policy set names. Never returns variable values."""
    if not isinstance(hostname, str) or not _HOST_RE.fullmatch(hostname):
        raise PipelineError("Terraform Cloud hostname is not a hostname")
    if not isinstance(organization, str) or not _ORG_RE.fullmatch(organization):
        raise PipelineError("Terraform Cloud organization name is not valid")
    if not token or not isinstance(token, str):
        return {"reachable": False, "reason": "no token", "hostname": hostname, "organization": organization}
    getter = getter or _tfc_get
    base = f"https://{hostname}/api/v2/organizations/{quote(organization)}"
    try:
        payload = _follow(getter, f"{base}/workspaces?page[size]=100", token)
    except Exception:
        return {
            "reachable": False,
            "reason": "workspace list failed",
            "hostname": hostname,
            "organization": organization,
        }
    workspaces = []
    for item in payload:
        attrs = item.get("attributes") or {}
        name = attrs.get("name")
        workspace_id = item.get("id")
        variables = []
        if isinstance(workspace_id, str) and re.fullmatch(r"ws-[A-Za-z0-9]+", workspace_id):
            try:
                vpayload = _follow(getter, f"https://{hostname}/api/v2/workspaces/{workspace_id}/vars", token)
            except Exception:
                vpayload = []
            for var in vpayload:
                va = var.get("attributes") or {}
                key = va.get("key")
                if isinstance(key, str):
                    variables.append({
                        "name": key,
                        "sensitive": bool(va.get("sensitive")),
                        "category": va.get("category") if isinstance(va.get("category"), str) else None,
                    })
        workspaces.append({
            "name": name if isinstance(name, str) else None,
            "organization": organization,
            "workingDirectory": attrs.get("working-directory") or "",
            "terraformVersion": attrs.get("terraform-version"),
            "triggerPrefixes": attrs.get("trigger-prefixes") if isinstance(attrs.get("trigger-prefixes"), list) else [],
            "variables": variables,
        })
    policies = []
    policies_known = True
    try:
        ppayload = _follow(getter, f"{base}/policy-sets", token)
        for item in ppayload:
            attrs = item.get("attributes") or {}
            policies.append({
                "name": attrs.get("name") if isinstance(attrs.get("name"), str) else None,
                "kind": attrs.get("kind") if isinstance(attrs.get("kind"), str) else "sentinel",
            })
    except Exception:
        policies = None
        policies_known = False
    return {
        "reachable": True,
        "hostname": hostname,
        "organization": organization,
        "workspaces": workspaces,
        "policySets": policies,
        "policySetsKnown": policies_known,
    }


def _follow(getter: Callable[[str, str], dict], url: str, token: str, pages: int = 5) -> list[dict]:
    items: list[dict] = []
    seen = set()
    while url and len(seen) < pages:
        if url in seen:
            break
        seen.add(url)
        body = getter(url, token)
        data = body.get("data") if isinstance(body, dict) else None
        if isinstance(data, list):
            items.extend(item for item in data if isinstance(item, dict))
        elif isinstance(data, dict):
            items.append(data)
        links = body.get("links") if isinstance(body, dict) else None
        nxt = links.get("next") if isinstance(links, dict) else None
        url = nxt if isinstance(nxt, str) and nxt.startswith("https://") else ""
    return items


def _tfc_get(url: str, token: str) -> dict:
    import urllib.error
    import urllib.request

    if not url.startswith("https://"):
        raise PipelineError("terraform cloud URL must be https")
    request = urllib.request.Request(url, headers={  # noqa: S310 - scheme checked above  # nosec B310
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.api+json",
    })
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # noqa: S310 - scheme checked above  # nosec B310
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise PipelineError(f"terraform cloud http {exc.code}") from exc


def generate(model: dict[str, Any]) -> dict[str, str]:
    """Return files to propose. Raises PipelineError when adopt is missing state settings."""
    if model.get("schema") != SCHEMA:
        raise PipelineError("unknown pipeline schema")
    mode = model.get("mode")
    if mode not in {"coexist", "adopt"}:
        raise PipelineError("mode must be coexist or adopt")
    roots = model.get("roots") or []
    if mode == "adopt":
        problems = []
        for root in roots:
            if root.get("statePlan") == "blocked":
                problems.append(f"{root['path']} has no S3 state bucket")
            elif not (root.get("state") or {}).get("lockTable"):
                problems.append(f"{root['path']} has no DynamoDB lock table")
        if problems:
            raise PipelineError(
                "Adopt mode needs a state bucket, region, and lock table in your account. "
                + "; ".join(problems)
            )
    files = {
        "fleetmarshal/pipeline.json": json.dumps(model, indent=2, sort_keys=True) + "\n",
        "fleetmarshal/README.md": _readme(model),
    }
    if mode == "adopt" and roots:
        files[".github/workflows/fleetmarshal-plan.yml"] = _workflow(model, "plan")
        files[".github/workflows/fleetmarshal-apply.yml"] = _workflow(model, "apply")
        files[".github/workflows/fleetmarshal-drift.yml"] = _workflow(model, "drift")
        for root in roots:
            if root.get("statePlan") == "propose":
                slug = _slug(root["path"])
                files[f"fleetmarshal/proposed-backend/{slug}/backend.tf"] = _backend_tf(root)
    elif mode == "coexist" and roots and all(root.get("statePlan") == "reuse" for root in roots):
        files[".github/workflows/fleetmarshal-drift.yml"] = _workflow(model, "drift")
    return files


def proposal_text(model: dict[str, Any], paths: list[str]) -> tuple[str, str]:
    mode = model.get("mode")
    title = f"FleetMarshal pipeline proposal ({mode})"
    engines = model.get("engines") or []
    engine_lines = [
        f"- {engine['kind']}: {', '.join(engine.get('paths') or [])} — {engine.get('summary')}"
        for engine in engines
    ] or ["- none detected"]
    root_lines = []
    for root in model.get("roots") or []:
        backend = root.get("backend") or {}
        root_lines.append(
            f"- `{root['path']}` ({root.get('tool')}) backend `{backend.get('type')}` "
            f"state plan `{root.get('statePlan')}`"
        )
    notes = model.get("tfc", {}).get("interview") or []
    note_lines = [f"- {note}" for note in notes] or ["- none"]
    label_note = ""
    if mode == "adopt":
        label_note = (
            f"\nApply runs only when a merged pull request has the label `{APPLY_LABEL}` "
            f"and a reviewer approves the GitHub environment `{APPLY_ENVIRONMENT}`. "
            "Do not add that label on this proposal until an S3 plan for the migrated state is empty.\n"
        )
    body = (
        "FleetMarshal detected the CI that currently runs Terraform in this repository "
        "and proposes files it can review with you. Existing workflows, Jenkinsfiles, and "
        "Terraform Cloud settings are left in place. Nothing here disables or deletes them.\n\n"
        f"Mode: **{mode}**\n\n"
        "Detected:\n"
        + "\n".join(engine_lines)
        + "\n\nRoots:\n"
        + ("\n".join(root_lines) if root_lines else "- none")
        + "\n\nFiles in this pull request:\n"
        + "\n".join(f"- `{path}`" for path in paths)
        + "\n\nOpen questions:\n"
        + "\n".join(note_lines)
        + "\n"
        + label_note
        + "\nState stays in an S3 bucket you own. FleetMarshal does not copy Terraform Cloud state in this proposal.\n"
    )
    return title, body


def _slug(path: str) -> str:
    if path == ".":
        return "root"
    return path.replace("/", "-")


def _job_name(prefix: str, path: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_]", "_", "root" if path == "." else path)
    if slug[0].isdigit():
        slug = "r_" + slug
    return f"{prefix}_{slug}"


def _header(model: dict[str, Any], kind: str) -> list[str]:
    lines = [
        "# Generated by FleetMarshal. Review every line before you merge.",
        f"# Mode: {model.get('mode')}. Existing CI is not deleted or disabled.",
        f"# Workflow: {kind}.",
    ]
    for engine in model.get("engines") or []:
        if not engine.get("runsTerraform"):
            continue
        for path in engine.get("paths") or []:
            lines.append(f"# Replaces the Terraform behavior detected in {path} ({engine['kind']}).")
    if kind == "apply":
        lines.append(
            f"# Applies the plan saved for this pull request head. "
            f"Requires the label {APPLY_LABEL} and environment {APPLY_ENVIRONMENT}."
        )
    if kind == "drift":
        lines.append("# Read-only plan. This job does not apply and does not write state.")
    return lines


def _backend_tf(root: dict[str, Any]) -> str:
    state = root["state"]
    bucket = state["bucket"]
    key = state["key"]
    region = state["region"]
    lock = state.get("lockTable")
    for value, label in ((bucket, "bucket"), (key, "key"), (region, "region")):
        if not isinstance(value, str) or any(ch in value for ch in "\"\\\n\r$"):
            raise PipelineError(f"unsafe state {label}")
    lines = [
        "# Proposed S3 backend. FleetMarshal copies this over backend.tf in the runner only.",
        "# Your committed backend stays as it is until you replace it.",
        f"# Previous backend type: {(root.get('backend') or {}).get('type')}.",
        "# State migration is a separate step: pull the old state, init -migrate-state,",
        "# and do not delete the old workspace until a plan against this backend is empty.",
        "",
        "terraform {",
        '  backend "s3" {',
        f'    bucket         = "{bucket}"',
        f'    key            = "{key}"',
        f'    region         = "{region}"',
    ]
    if lock:
        if any(ch in lock for ch in "\"\\\n\r$"):
            raise PipelineError("unsafe lock table")
        lines.append(f'    dynamodb_table = "{lock}"')
    lines.extend([
        "    encrypt        = true",
        "  }",
        "}",
        "",
    ])
    return "\n".join(lines)


def _workflow(model: dict[str, Any], kind: str) -> str:
    roots = list(model.get("roots") or [])
    lines = _header(model, kind)
    lines.append("")
    if kind == "plan":
        lines.extend([
            "name: FleetMarshal plan",
            "on:",
            "  pull_request:",
            "    types: [opened, synchronize, reopened]",
            "",
        ])
    elif kind == "apply":
        lines.extend([
            "name: FleetMarshal apply",
            "on:",
            "  pull_request:",
            "    types: [closed]",
            "",
        ])
    else:
        cron = _drift_cron(model)
        lines.extend([
            "name: FleetMarshal drift",
            "on:",
            "  schedule:",
            f"    - cron: '{cron}'",
            "  workflow_dispatch:",
            "",
        ])
    lines.extend([
        "permissions:",
        "  id-token: write",
        "  contents: read",
        "  pull-requests: write",
        "",
        "jobs:",
    ])
    known = {root["path"] for root in roots}
    for root in roots:
        lines.extend(_job_lines(model, root, kind, known))
    lines.append("")
    return "\n".join(lines)


def _drift_cron(model: dict[str, Any]) -> str:
    crons = []
    for root in model.get("roots") or []:
        schedule = root.get("schedule")
        if isinstance(schedule, str) and schedule not in crons:
            crons.append(schedule)
    if len(crons) == 1 and _CRON_RE.fullmatch(crons[0]) and len(crons[0].split()) == 5:
        return crons[0]
    return "0 12 * * 1"


def _job_lines(model: dict[str, Any], root: dict[str, Any], kind: str, known: set[str]) -> list[str]:
    path = root["path"]
    validate_root_path(path)
    job = _job_name(kind, path)
    state = root.get("state") or {}
    tool = root.get("tool") or "terraform"
    if tool not in {"terraform", "opentofu", "terragrunt"}:
        raise PipelineError(f"unsupported tool {tool}")
    version = root.get("version") or ""
    if version and not _VERSION_RE.fullmatch(version):
        raise PipelineError(f"unsupported version {version}")
    region = state.get("region") or (model.get("state") or {}).get("region") or "us-east-1"
    if not _safe_region(region):
        raise PipelineError("state region is not set")
    bucket = state.get("bucket")
    if bucket and not _safe_bucket(bucket):
        raise PipelineError("state bucket is not set")
    lines = [f"  {job}:", f"    name: {kind} {path}"]
    if kind == "apply":
        lines.append(
            "    if: github.event.pull_request.merged == true && "
            f"contains(github.event.pull_request.labels.*.name, '{APPLY_LABEL}')"
        )
        lines.append(f"    environment: {APPLY_ENVIRONMENT}")
    needs = []
    if kind in {"plan", "apply"}:
        for dep in root.get("dependsOn") or []:
            if dep in known:
                needs.append(_job_name(kind, dep))
    lines.append("    runs-on: ubuntu-latest")
    if needs:
        joined = ", ".join(needs)
        lines.append(f"    needs: [{joined}]")
    if path != ".":
        lines.extend([
            "    defaults:",
            "      run:",
            f"        working-directory: {path}",
        ])
    lines.extend([
        "    steps:",
        "      - name: Check out the pull request",
        "        uses: actions/checkout@v4",
        "      - name: Configure AWS credentials with OIDC",
        "        uses: aws-actions/configure-aws-credentials@v4",
        "        with:",
        "          role-to-assume: ${{ vars.FLEETMARSHAL_PIPELINE_ROLE_ARN }}",
        f"          aws-region: {region}",
    ])
    if tool == "opentofu":
        quoted = f'"{version}"' if version else "${{ vars.OPENTOFU_VERSION }}"
        lines.extend([
            "      - name: Set up OpenTofu",
            "        uses: opentofu/setup-opentofu@v1",
            "        with:",
            f"          tofu_version: {quoted}",
        ])
    else:
        quoted = f'"{version}"' if version else "${{ vars.TERRAFORM_VERSION }}"
        lines.extend([
            "      - name: Set up Terraform",
            "        uses: hashicorp/setup-terraform@v3",
            "        with:",
            f"          terraform_version: {quoted}",
        ])
    if tool == "terragrunt":
        lines.extend([
            "      - name: Install Terragrunt",
            "        env:",
            "          TG_VERSION: ${{ vars.TERRAGRUNT_VERSION }}",
            "        run: |",
            '          test -n "$TG_VERSION"',
            '          curl -fsSL -o "$RUNNER_TEMP/terragrunt" "https://github.com/gruntwork-io/terragrunt/releases/download/v${TG_VERSION}/terragrunt_linux_amd64"',
            '          chmod +x "$RUNNER_TEMP/terragrunt"',
            '          sudo mv "$RUNNER_TEMP/terragrunt" /usr/local/bin/terragrunt',
        ])
    swap = "no"
    if root.get("statePlan") == "propose":
        backend_file = root.get("backendFile")
        if backend_file is None or str(backend_file).endswith("backend.tf"):
            swap = "copy"
        else:
            swap = "blocked"
    if kind != "drift" or root.get("statePlan") != "reuse":
        if swap == "copy":
            slug = _slug(path)
            dest = "backend.tf" if path == "." else f"{path}/backend.tf"
            lines.extend([
                "      - name: Use the proposed S3 backend in this runner only",
                "        working-directory: ${{ github.workspace }}",
                f"        run: cp fleetmarshal/proposed-backend/{slug}/backend.tf {dest}",
            ])
        elif swap == "blocked" and kind != "drift":
            backend_file = root.get("backendFile")
            lines.extend([
                "      - name: Stop until the backend block is in backend.tf",
                "        run: |",
                f"          echo \"Move the backend block out of {backend_file} into backend.tf.\"",
                "          exit 1",
            ])
    command = {"terraform": "terraform", "opentofu": "tofu", "terragrunt": "terragrunt"}[tool]
    if kind == "drift":
        lines.extend([
            "      - name: Plan and report drift",
            "        run: |",
            f"          {command} init -input=false",
            "          set +e",
            f"          {command} plan -input=false -lock=false -detailed-exitcode",
            "          code=$?",
            '          if [ "$code" -eq 0 ]; then',
            "            echo \"No drift.\"",
            '          elif [ "$code" -eq 2 ]; then',
            "            echo \"Drift detected. This job does not apply.\"",
            "            exit 2",
            "          else",
            '            exit "$code"',
            "          fi",
        ])
        return lines
    plan_rel = "tfplan" if path == "." else f"{path}/tfplan"
    show_rel = "plan.txt" if path == "." else f"{path}/plan.txt"
    sha_expr = "${{ github.event.pull_request.head.sha }}"
    key = f"fleetmarshal-plans/{_slug(path)}/{sha_expr}.tfplan"
    if kind == "plan":
        lines.extend([
            "      - name: Plan",
            "        run: |",
            f"          {command} init -input=false",
            f"          {command} plan -input=false -lock-timeout=5m -out=tfplan",
            f"          {command} show -no-color tfplan > plan.txt",
            "      - name: Save the reviewed plan",
            "        working-directory: ${{ github.workspace }}",
            "        env:",
            f"          TF_STATE_BUCKET: {bucket}",
            "        run: |",
            f"          aws s3 cp {plan_rel} \"s3://$TF_STATE_BUCKET/{key}\"",
            "      - name: Comment the plan on the pull request",
            "        if: github.event_name == 'pull_request'",
            "        working-directory: ${{ github.workspace }}",
            "        env:",
            "          GH_TOKEN: ${{ github.token }}",
            "        run: |",
            "          python3 - <<'PY'",
            "          from pathlib import Path",
            f"          text = Path({show_rel!r}).read_text(errors='replace')",
            "          fence = '~~~~' if '```' in text else '```'",
            f"          body = '## FleetMarshal plan (`{path}`)\\n\\n' + fence + '\\n' + text[:60000] + '\\n' + fence + '\\n'",
            "          Path('plan-comment.md').write_text(body)",
            "          PY",
            f"          gh pr comment \"${{{{ github.event.pull_request.number }}}}\" --body-file plan-comment.md",
        ])
    else:
        lines.extend([
            "      - name: Download the reviewed plan",
            "        working-directory: ${{ github.workspace }}",
            "        env:",
            f"          TF_STATE_BUCKET: {bucket}",
            "        run: |",
            f"          aws s3 cp \"s3://$TF_STATE_BUCKET/{key}\" {plan_rel}",
            "      - name: Apply the reviewed plan",
            "        run: |",
            f"          {command} init -input=false",
            f"          {command} apply -input=false -lock-timeout=5m tfplan",
        ])
    return lines


def _readme(model: dict[str, Any]) -> str:
    mode = model.get("mode")
    state = model.get("state") or {}
    lines = [
        "# FleetMarshal pipeline",
        "",
        "These files were proposed by FleetMarshal. They describe the CI that was detected",
        "in this repository and the GitHub Actions workflows that replace that behavior",
        "when you choose to adopt them. Merging this pull request does not delete or",
        "disable the CI that is already here.",
        "",
        f"Mode: `{mode}`.",
        "",
    ]
    if mode == "coexist":
        lines.extend([
            "Coexist keeps your current plan and apply path. FleetMarshal records the",
            "pipeline model and, when every root already uses an S3 backend, adds a",
            "read-only drift workflow. Drift does not apply.",
            "",
        ])
    else:
        lines.extend([
            "Adopt runs beside the current CI. Compare the two plans during that period.",
            "Turn off the old CI yourself after the plans match. FleetMarshal will not turn it off.",
            "",
            f"Apply is gated by the `{APPLY_LABEL}` label and by reviewers on the",
            f"`{APPLY_ENVIRONMENT}` GitHub environment. Create that environment and add",
            "required reviewers before you use the label.",
            "",
            "The apply job downloads the plan file saved for the pull request head.",
            "It does not create a new plan. If that object is missing, apply fails.",
            "",
        ])
    lines.extend([
        "Set these GitHub repository variables before the workflows can assume a role:",
        "",
        "- `FLEETMARSHAL_PIPELINE_ROLE_ARN`: IAM role that trusts GitHub OIDC for this repository.",
        "- `TERRAFORM_VERSION` or `OPENTOFU_VERSION`: required when a root has no exact version pin.",
        "",
    ])
    if state.get("bucket"):
        lines.append(f"State bucket you named: `{state['bucket']}` in `{state.get('region')}`.")
    if state.get("lockTable"):
        lines.append(f"Lock table you named: `{state['lockTable']}`.")
    lines.extend([
        "",
        "The role should read state for plan and write state for apply, limited to each",
        "root's key prefix. This proposal does not create that policy.",
        "",
        "Sensitive variables are named in `pipeline.json` and are not given values.",
        "Put them in SSM Parameter Store or Secrets Manager and export `TF_VAR_<name>`",
        "from the job. Do not commit them.",
        "",
        "If a root uses HCP Terraform, copy state with `terraform state pull` and",
        "`terraform init -migrate-state` into the proposed S3 backend. Keep the old",
        "workspace until a plan is empty. Do not delete it in this pull request.",
        "",
        "Detected CI and the questions FleetMarshal could not answer are in `pipeline.json`.",
        "",
    ])
    return "\n".join(lines)
