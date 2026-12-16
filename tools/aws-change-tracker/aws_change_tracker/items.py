"""Change notices shared by collectors, the model pipeline, and the digest."""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass

_TAG = re.compile(r"<[^>]+>")


def collapse(text: str, limit: int = 500) -> str:
    """Strip tags and collapse whitespace. Truncate to `limit` characters."""
    cleaned = html.unescape(_TAG.sub(" ", text or ""))
    cleaned = " ".join(cleaned.split())
    if limit and len(cleaned) > limit:
        return cleaned[: limit - 3].rstrip() + "..."
    return cleaned


@dataclass
class ChangeItem:
    item_id: str
    source: str
    kind: str
    title: str
    summary: str
    services: list[str]
    source_urls: list[str]
    published: str | None = None
    score: int = 0

    def fingerprint(self) -> str:
        return f"fmct:{self.item_id}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> ChangeItem:
        return cls(
            item_id=str(data["item_id"]),
            source=str(data.get("source") or ""),
            kind=str(data.get("kind") or ""),
            title=str(data.get("title") or ""),
            summary=str(data.get("summary") or ""),
            services=[str(part) for part in (data.get("services") or [])],
            source_urls=[str(url) for url in (data.get("source_urls") or [])],
            published=data.get("published"),
            score=int(data.get("score") or 0),
        )
