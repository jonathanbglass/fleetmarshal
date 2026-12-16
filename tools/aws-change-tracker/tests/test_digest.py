"""Digest formatting."""

import pytest

from aws_change_tracker.digest import digest_title, render_digest


def test_digest_is_one_checklist_with_sources():
    body = render_digest(
        day="2026-12-16",
        run_at="2026-12-16T04:31:00Z",
        dry_run=True,
        cost_line="estimated_cost_usd=0.000100",
        notes=["botocore 1.0.0 to 1.0.1"],
        considered=3,
        kept=1,
        candidates=[
            {
                "item_id": "securityhub:S3.20",
                "title": "Scan the new S3 public access control",
                "gap": "storage-1 does not cover the new control.",
                "proposal": "Add a scanner for the control.",
                "affected_services": ["s3"],
                "related_checks": ["storage-1"],
                "source_url": "https://docs.aws.amazon.com/securityhub/latest/userguide/s3-controls.html#s3-20",
                "fingerprint": "fmct:securityhub:S3.20",
            }
        ],
        not_proposed=[{"fingerprint": "fmct:rss:ec2-c9-stockholm", "reason": "region launch"}],
    )
    assert body.startswith("# AWS change digest 2026-12-16")
    assert digest_title("2026-12-16") == "AWS change digest 2026-12-16"
    assert "Mode: dry-run" in body
    assert "- [ ] **Scan the new S3 public access control** (`fmct:securityhub:S3.20`)" in body
    assert "- Source: https://docs.aws.amazon.com/securityhub/latest/userguide/s3-controls.html#s3-20" in body
    assert body.count("- [ ]") == 1
    assert "`fmct:rss:ec2-c9-stockholm` region launch" in body


def test_empty_digest_has_no_checklist_items():
    body = render_digest(
        day="2026-12-16",
        run_at="2026-12-16T04:31:00Z",
        dry_run=False,
        cost_line="estimated_cost_usd=0.000000",
        notes=[],
        considered=0,
        kept=0,
        candidates=[],
        not_proposed=[],
    )
    assert "No enhancement candidates this run." in body
    assert "- [ ]" not in body
    assert "Mode: live" in body


def test_candidate_without_https_source_is_refused():
    with pytest.raises(ValueError):
        render_digest(
            day="2026-12-16",
            run_at="2026-12-16T04:31:00Z",
            dry_run=True,
            cost_line="estimated_cost_usd=0",
            notes=[],
            considered=1,
            kept=1,
            candidates=[
                {
                    "item_id": "securityhub:S3.20",
                    "title": "Missing source",
                    "gap": "gap",
                    "proposal": "proposal",
                    "affected_services": ["s3"],
                    "related_checks": [],
                    "source_url": "",
                    "fingerprint": "fmct:securityhub:S3.20",
                }
            ],
            not_proposed=[],
        )
