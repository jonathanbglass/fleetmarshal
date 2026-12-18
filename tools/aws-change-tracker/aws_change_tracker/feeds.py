"""Parsers for the AWS What's New RSS feed, Security Hub controls, and Config rules."""

from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET  # fixed AWS RSS URL; a DTD is rejected before parse  # nosec B405
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from aws_change_tracker.items import ChangeItem, collapse

SECURITYHUB_PAGE = (
    "https://docs.aws.amazon.com/securityhub/latest/userguide/securityhub-controls-reference.html"
)
SECURITYHUB_BASE = "https://docs.aws.amazon.com/securityhub/latest/userguide/"
CONFIG_PAGE = "https://docs.aws.amazon.com/config/latest/developerguide/managed-rules-by-aws-config.html"
CONFIG_BASE = "https://docs.aws.amazon.com/config/latest/developerguide/"
WHATS_NEW_FEED = "https://aws.amazon.com/about-aws/whats-new/recent/feed/"

_SECURITYHUB_ROW = re.compile(
    r'<a href="\./([^"]+)">([A-Za-z][A-Za-z0-9]*\.\d+)</a>\s*</td>\s*<td[^>]*>\s*([^<]+?)\s*</td>',
    re.IGNORECASE | re.DOTALL,
)
_CONFIG_RULE = re.compile(
    r'<a href="\./([a-z0-9][a-z0-9-]*)\.html">\1</a>',
    re.IGNORECASE,
)


def parse_rss(
    xml_text: str,
    *,
    cursor: datetime | None,
    now: datetime,
    lookback_days: int,
) -> tuple[list[ChangeItem], datetime | None]:
    """Return RSS items newer than the cursor, and the newest pubDate in that window.

    With no cursor, the window starts `lookback_days` before `now`. Items without
    an https aws.amazon.com link are skipped because a candidate must cite one.
    """
    if cursor is None:
        threshold = now - timedelta(days=lookback_days)
    else:
        threshold = cursor
    if threshold.tzinfo is None:
        threshold = threshold.replace(tzinfo=timezone.utc)

    # ElementTree does not load external entities, and a DTD is still rejected
    # so a tampered feed cannot expand entities. http_get caps the body size.
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        raise ValueError("RSS feed contains a DTD")
    root = ET.fromstring(xml_text)  # noqa: S314 - DTD rejected above  # nosec B314
    items: list[ChangeItem] = []
    newest: datetime | None = None
    for node in root.findall(".//item"):
        title = _xml_text(node, "title")
        link = _xml_text(node, "link")
        guid = _xml_text(node, "guid")
        published = _parse_pub_date(_xml_text(node, "pubDate"))
        if published is None or published <= threshold:
            continue
        if not _aws_https(link):
            continue
        slug = _rss_slug(link, guid)
        summary = collapse(_xml_text(node, "description"), 500)
        items.append(
            ChangeItem(
                item_id=f"rss:{slug}",
                source="whats-new",
                kind="announcement",
                title=collapse(title, 180),
                summary=summary,
                services=_guess_services(f"{title} {summary}"),
                source_urls=[link],
                published=published.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )
        )
        if newest is None or published > newest:
            newest = published
    return items, newest


def parse_securityhub(html: str) -> list[dict]:
    rows = []
    seen: set[str] = set()
    for href, control_id, title in _SECURITYHUB_ROW.findall(html):
        if control_id in seen:
            continue
        seen.add(control_id)
        rows.append(
            {
                "id": control_id,
                "title": collapse(title, 240),
                "url": urllib.parse.urljoin(SECURITYHUB_BASE, href),
            }
        )
    return rows


def parse_config_rules(html: str) -> list[dict]:
    rows = []
    seen: set[str] = set()
    for name in _CONFIG_RULE.findall(html):
        if name in seen:
            continue
        seen.add(name)
        rows.append(
            {
                "id": name,
                "title": name,
                "url": urllib.parse.urljoin(CONFIG_BASE, f"{name}.html"),
            }
        )
    return rows


def catalog_delta(
    previous_ids: set[str] | None,
    rows: list[dict],
    *,
    source: str,
    id_prefix: str,
    page_url: str,
    added_kind: str,
    removed_kind: str,
    added_title: str,
    removed_title: str,
) -> tuple[list[ChangeItem], list[str]]:
    """Diff a control catalog. A missing previous set is a baseline: no items."""
    current = {row["id"]: row for row in rows}
    ids = sorted(current)
    if previous_ids is None:
        return [], ids
    items: list[ChangeItem] = []
    for control_id in sorted(set(current) - previous_ids):
        row = current[control_id]
        items.append(
            ChangeItem(
                item_id=f"{id_prefix}:{control_id}",
                source=source,
                kind=added_kind,
                title=added_title.format(control_id=control_id, title=row["title"]),
                summary=row["title"],
                services=_guess_services(f"{control_id} {row['title']}"),
                source_urls=[row["url"]],
            )
        )
    for control_id in sorted(previous_ids - set(current)):
        items.append(
            ChangeItem(
                item_id=f"{id_prefix}:removed:{control_id}",
                source=source,
                kind=removed_kind,
                title=removed_title.format(control_id=control_id),
                summary=f"{control_id} is no longer listed on the official catalog page.",
                services=_guess_services(control_id),
                source_urls=[page_url],
            )
        )
    return items, ids


def _xml_text(node: ET.Element, tag: str) -> str:
    child = node.find(tag)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def _parse_pub_date(value: str) -> datetime | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _aws_https(url: str) -> bool:
    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme == "https" and (parsed.hostname or "").lower() == "aws.amazon.com"


def _rss_slug(link: str, guid: str) -> str:
    path = urllib.parse.urlsplit(link).path.strip("/")
    slug = path.split("/")[-1] if path else ""
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", slug).strip("-")
    if len(slug) >= 3:
        return slug[:80]
    fallback = re.sub(r"[^A-Za-z0-9._-]+", "-", guid).strip("-")
    return (fallback or "item")[:80]


def _guess_services(text: str) -> list[str]:
    lowered = text.lower()
    found = []
    for name in (
        "s3",
        "iam",
        "kms",
        "ec2",
        "rds",
        "dynamodb",
        "cloudtrail",
        "guardduty",
        "config",
        "vpc",
        "bedrock",
        "organizations",
        "lambda",
        "cloudwatch",
    ):
        if name in lowered:
            found.append(name)
    return found
