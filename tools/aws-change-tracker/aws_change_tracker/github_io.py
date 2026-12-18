"""GitHub issue reads and writes for the digest and the cursor."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from aws_change_tracker.state import empty_state, parse_state_issue, render_state_issue

LABELS = (
    ("auto-generated", "5319e7", "Opened by maintainer automation"),
    ("enhancement-candidate", "0e8a16", "Possible FleetMarshal check from the AWS change tracker"),
    ("aws-change-tracker-state", "c5def5", "Cursor for the AWS change tracker"),
)
STATE_TITLE = "AWS change tracker state"
DIGEST_LABELS = ["auto-generated", "enhancement-candidate"]


class GitHubError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"GitHub API {status}: {message}")
        self.status = status


class GitHubClient:
    def __init__(self, token: str, repo: str, transport=None):
        self.token = token
        self.repo = repo
        self._transport = transport or _urllib_transport

    def ensure_labels(self) -> None:
        for name, color, description in LABELS:
            try:
                self._request(
                    "POST",
                    f"/repos/{self.repo}/labels",
                    {"name": name, "color": color, "description": description},
                )
            except GitHubError as exc:
                if exc.status == 422:
                    continue
                raise

    def load_state(self) -> tuple[dict, int | None]:
        issues = self._request(
            "GET",
            f"/repos/{self.repo}/issues",
            params={
                "state": "open",
                "labels": "aws-change-tracker-state",
                "per_page": 20,
            },
        )
        candidates = [item for item in issues or [] if "pull_request" not in item]
        if not candidates:
            return empty_state(), None
        chosen = sorted(candidates, key=lambda item: int(item["number"]))[0]
        return parse_state_issue(chosen.get("body") or ""), int(chosen["number"])

    def save_state(self, state: dict, number: int | None) -> int:
        body = render_state_issue(state)
        if number is None:
            created = self._request(
                "POST",
                f"/repos/{self.repo}/issues",
                {
                    "title": STATE_TITLE,
                    "body": body,
                    "labels": ["aws-change-tracker-state"],
                },
            )
            return int(created["number"])
        self._request(
            "PATCH",
            f"/repos/{self.repo}/issues/{number}",
            {"body": body},
        )
        return number

    def find_open_by_title(self, title: str, label: str) -> int | None:
        page = 1
        while page <= 5:
            issues = self._request(
                "GET",
                f"/repos/{self.repo}/issues",
                params={"state": "open", "labels": label, "per_page": 100, "page": page},
            )
            if not issues:
                return None
            for item in issues:
                if "pull_request" in item:
                    continue
                if item.get("title") == title:
                    return int(item["number"])
            if len(issues) < 100:
                return None
            page += 1
        return None

    def upsert_digest(self, title: str, body: str) -> str:
        existing = self.find_open_by_title(title, "enhancement-candidate")
        if existing is not None:
            self._request(
                "PATCH",
                f"/repos/{self.repo}/issues/{existing}",
                {"body": body},
            )
            return f"#{existing}"
        created = self._request(
            "POST",
            f"/repos/{self.repo}/issues",
            {"title": title, "body": body, "labels": DIGEST_LABELS},
        )
        return f"#{created['number']}"

    def search_fingerprint(self, fingerprint: str, ignore_numbers: set[int]) -> str | None:
        query = f'repo:{self.repo} is:issue "{fingerprint}"'
        data = self._request("GET", "/search/issues", params={"q": query, "per_page": 10})
        for item in data.get("items") or []:
            number = int(item.get("number") or 0)
            if number in ignore_numbers:
                continue
            return f"#{number}"
        return None

    def _request(self, method: str, path: str, body: dict | None = None, params: dict | None = None):
        url = "https://api.github.com" + path
        if params:
            url += "?" + urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
        status, payload = self._transport(method, url, body, self._headers())
        if status >= 400:
            message = ""
            if isinstance(payload, dict):
                message = str(payload.get("message") or "")
            raise GitHubError(status, message[:300])
        return payload

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "fleetmarshal-aws-change-tracker",
            "X-GitHub-Api-Version": "2022-11-28",
        }


def publish_live(*, dry_run: bool, client: GitHubClient, state_number: int | None, title: str, result) -> str | None:
    """File the digest and then save the cursor. Dry-run does neither."""
    if dry_run:
        return None
    ref = client.upsert_digest(title, result.digest)
    client.save_state(result.next_state, state_number)
    return ref


def _urllib_transport(method: str, url: str, body: dict | None, headers: dict):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method=method)  # noqa: S310 - https://api.github.com only  # nosec B310
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - https://api.github.com only  # nosec B310
            raw = response.read().decode("utf-8")
            payload = json.loads(raw) if raw else {}
            return response.status, payload
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            payload = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            payload = {"message": raw[:200]}
        return exc.code, payload
