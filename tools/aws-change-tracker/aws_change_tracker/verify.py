"""Confirm a candidate citation is one of the item's own https URLs and that it loads."""

from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request

ALLOWED_HOSTS = frozenset({"docs.aws.amazon.com", "aws.amazon.com", "github.com"})


def host_of(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    return (parsed.hostname or "").lower()


def url_is_allowed(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme == "https" and host_of(url) in ALLOWED_HOSTS


def normalize_citation(url: str) -> str:
    return (url or "").strip()


def citation_allowed_for_item(url: str, source_urls: list[str]) -> bool:
    candidate = normalize_citation(url)
    allowed = {normalize_citation(item) for item in source_urls}
    return bool(candidate) and candidate in allowed and url_is_allowed(candidate)


def verify_url(url: str, *, allowed_for_item: list[str], opener=None) -> bool:
    """Return True when `url` is on the item, on the host allowlist, and responds."""
    if not citation_allowed_for_item(url, allowed_for_item):
        return False
    open_fn = opener or urllib.request.urlopen  # noqa: S310 - caller already requires https and an allowlisted host
    request = urllib.request.Request(  # noqa: S310 - https allowlist is checked before this call
        normalize_citation(url),
        headers={"User-Agent": "fleetmarshal-aws-change-tracker"},
        method="GET",
    )
    try:
        with open_fn(request, timeout=20) as response:
            status = getattr(response, "status", None)
            if status is None:
                status = response.getcode()
            if status is None or not (200 <= int(status) < 400):
                return False
            final = response.geturl() if hasattr(response, "geturl") else url
            return url_is_allowed(final)
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return False
