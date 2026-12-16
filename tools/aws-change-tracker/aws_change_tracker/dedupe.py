"""Duplicate detection against earlier digests and GitHub issue search."""

from __future__ import annotations

import re


def fingerprint_in_text(fingerprint: str, text: str) -> bool:
    """True when the fingerprint appears as its own token.

    `fmct:securityhub:S3.1` must not match `fmct:securityhub:S3.10`.
    """
    if not fingerprint or not text:
        return False
    pattern = rf"(?<![A-Za-z0-9]){re.escape(fingerprint)}(?![A-Za-z0-9._:-])"
    return re.search(pattern, text) is not None


def duplicate_reason(fingerprint: str, previous_text: str, search) -> str | None:
    """Return a short duplicate label, or None when the fingerprint is new.

    `search(fingerprint)` looks at open and closed issues and returns a
    reference such as `#12`, or None. The previous digest is checked first.
    """
    if fingerprint_in_text(fingerprint, previous_text):
        return "previous digest"
    if search is None:
        return None
    return search(fingerprint)
