"""Network fetchers for botocore tags, service models, and the public AWS docs."""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from aws_change_tracker.diff_models import diff_service_models
from aws_change_tracker.items import ChangeItem

USER_AGENT = "fleetmarshal-aws-change-tracker"
_RESPONSE_LIMIT = 5_000_000


def http_get(url: str, *, token: str | None = None, timeout: int = 60) -> str:
    headers = {"User-Agent": USER_AGENT}
    host = urllib.parse.urlsplit(url).hostname or ""
    if token and host == "api.github.com":
        headers["Authorization"] = f"Bearer {token}"
        headers["Accept"] = "application/vnd.github+json"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read(_RESPONSE_LIMIT + 1)
    if len(data) > _RESPONSE_LIMIT:
        raise RuntimeError(f"response exceeded {_RESPONSE_LIMIT} bytes")
    return data.decode("utf-8", "replace")


def list_botocore_tags(token: str | None = None) -> list[str]:
    payload = json.loads(
        http_get(
            "https://api.github.com/repos/boto/botocore/tags?per_page=100",
            token=token,
        )
    )
    return [item["name"] for item in payload if isinstance(item, dict) and item.get("name")]


def clone_botocore_data(tag: str, dest: Path) -> Path:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    _git(
        [
            "git",
            "clone",
            "--depth",
            "1",
            "--filter=blob:none",
            "--sparse",
            "--branch",
            tag,
            "https://github.com/boto/botocore.git",
            str(dest),
        ],
        env,
    )
    _git(["git", "-C", str(dest), "sparse-checkout", "set", "botocore/data"], env)
    data = dest / "botocore" / "data"
    if not data.is_dir():
        raise RuntimeError(f"botocore data directory missing for tag {tag}")
    return data


def diff_botocore_tags(old: str, new: str) -> list[ChangeItem]:
    with tempfile.TemporaryDirectory(prefix="fmct-botocore-") as tmp:
        root = Path(tmp)
        old_data = clone_botocore_data(old, root / "old")
        new_data = clone_botocore_data(new, root / "new")
        return diff_service_models(old_data, new_data, old_ref=old, new_ref=new)


def _git(args: list[str], env: dict) -> None:
    try:
        subprocess.run(args, check=True, timeout=600, env=env, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or "").strip().splitlines()
        tail = detail[-1][:200] if detail else "git failed"
        raise RuntimeError(tail) from exc
