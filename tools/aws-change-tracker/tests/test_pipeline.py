"""Pipeline tests with a fake model client and a fake URL check."""

import pytest

from aws_change_tracker.xai import ModelError, ModelReply
from aws_change_tracker.items import ChangeItem
from aws_change_tracker.pipeline import run_pipeline

DOCS = "https://docs.aws.amazon.com/securityhub/latest/userguide/s3-controls.html#s3-20"
COMPARE = "https://github.com/boto/botocore/compare/1.0.0...1.0.1"
REGION = "https://aws.amazon.com/about-aws/whats-new/2026/01/ec2-c9-stockholm/"


class ScriptedModel:
    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.calls = []

    def __call__(self, model_id, system, user, max_tokens):
        self.calls.append(model_id)
        text = self._replies.pop(0)
        return ModelReply(text=text, input_tokens=100, output_tokens=20)


def _item(item_id, source, kind, title, summary, url, services):
    return ChangeItem(
        item_id=item_id,
        source=source,
        kind=kind,
        title=title,
        summary=summary,
        services=services,
        source_urls=[url],
    )


def _verifier(url, source_urls):
    return url in source_urls and url.startswith("https://docs.aws.amazon.com/")


def test_pipeline_keeps_cited_candidate_and_drops_noise_and_bad_urls():
    items = [
        _item(
            "securityhub:S3.20",
            "security-hub",
            "new-control",
            "New Security Hub control S3.20",
            "Block public access at a new scope.",
            DOCS,
            ["s3"],
        ),
        _item(
            "rss:ec2-c9-stockholm",
            "whats-new",
            "announcement",
            "Amazon EC2 C9 instances are available in Europe (Stockholm)",
            "A new instance size is available in another region.",
            REGION,
            ["ec2"],
        ),
        _item(
            "model:s3:op:PutBucketEncryption",
            "api-model",
            "new-operation",
            "New s3 operation PutBucketEncryption",
            "Sets default encryption.",
            COMPARE,
            ["s3"],
        ),
    ]
    model = ScriptedModel(
        [
            """```json
{"keep": ["securityhub:S3.20", "model:s3:op:PutBucketEncryption"],
 "drop": [{"id": "rss:ec2-c9-stockholm", "reason": "region launch of an instance type"}]}
```""",
            """{"candidates": [
{"item_id": "securityhub:S3.20", "title": "Scan the new S3.20 control",
 "gap": "storage-1 does not cover this control.",
 "proposal": "Add a scanner for the new block public access control.",
 "affected_services": ["s3"], "related_checks": ["storage-1"],
 "source_url": "%s"},
{"item_id": "model:s3:op:PutBucketEncryption", "title": "Check default encryption",
 "gap": "Default encryption is not scanned.",
 "proposal": "Extend storage-2.",
 "affected_services": ["s3"], "related_checks": ["storage-2"],
 "source_url": "https://example.com/not-the-source"}
]}"""
            % DOCS,
        ]
    )
    result = run_pipeline(
        items,
        state={},
        catalog_text="storage-1 | Storage | Block Public Access | fix=lambda | scanned=yes | Buckets stay private.",
        cursor_update={"botocore_ref": "1.0.1"},
        notes=["botocore 1.0.0 to 1.0.1"],
        day="2026-12-16",
        run_at="2026-12-16T04:31:00Z",
        dry_run=True,
        max_items=25,
        pass1_model="grok-4.20-0309-non-reasoning",
        pass2_model="grok-4.20-0309-non-reasoning",
        pass1_max_tokens=1024,
        pass2_max_tokens=2048,
        invoker=model,
        verifier=_verifier,
        duplicates=lambda _fingerprint: None,
    )
    assert model.calls == ["grok-4.20-0309-non-reasoning", "grok-4.20-0309-non-reasoning"]
    assert [item["item_id"] for item in result.candidates] == ["securityhub:S3.20"]
    assert result.candidates[0]["source_url"] == DOCS
    assert "region launch" in result.digest
    assert "not one of the item URLs" in result.digest
    assert result.cost_line.startswith("estimated_cost_usd=")
    assert "pass1_input_tokens=100" in result.cost_line
    assert "pass2_input_tokens=100" in result.cost_line
    assert result.next_state["botocore_ref"] == "1.0.1"
    assert "rss:ec2-c9-stockholm" in result.next_state["seen_ids"]
    assert "model:s3:op:PutBucketEncryption" in result.next_state["seen_ids"]


def test_duplicate_skips_the_model():
    item = _item(
        "securityhub:S3.20",
        "security-hub",
        "new-control",
        "New Security Hub control S3.20",
        "Block public access.",
        DOCS,
        ["s3"],
    )

    def invoker(*_args, **_kwargs):
        raise AssertionError("duplicate items must not call the model")

    result = run_pipeline(
        [item],
        state={"last_digest_title": "AWS change digest 2026-12-01", "last_digest_body": ""},
        catalog_text="storage-1",
        cursor_update={},
        notes=[],
        day="2026-12-16",
        run_at="2026-12-16T04:31:00Z",
        dry_run=True,
        max_items=25,
        pass1_model="grok-4.20-0309-non-reasoning",
        pass2_model="grok-4.20-0309-non-reasoning",
        pass1_max_tokens=128,
        pass2_max_tokens=128,
        invoker=invoker,
        verifier=_verifier,
        duplicates=lambda fingerprint: "#9" if fingerprint == "fmct:securityhub:S3.20" else None,
    )
    assert result.candidates == []
    assert "duplicate of #9" in result.digest
    assert result.next_state["previous_digest_body"] == ""


def test_cap_keeps_security_items_pending_and_drops_unscored_overflow():
    items = [
        _item("securityhub:S3.20", "security-hub", "new-control", "S3.20", "public access", DOCS, ["s3"]),
        _item(
            "model:s3:op:PutBucketEncryption",
            "api-model",
            "new-operation",
            "PutBucketEncryption",
            "encryption",
            COMPARE,
            ["s3"],
        ),
        _item(
            "rss:ec2-c9-stockholm",
            "whats-new",
            "announcement",
            "Amazon EC2 C9 instances are available in Europe (Stockholm)",
            "A new instance size is available in another region.",
            REGION,
            ["ec2"],
        ),
    ]
    model = ScriptedModel(
        ['{"keep": [], "drop": [{"id": "securityhub:S3.20", "reason": "already covered"}]}']
    )
    result = run_pipeline(
        items,
        state={},
        catalog_text="catalog",
        cursor_update={},
        notes=[],
        day="2026-12-16",
        run_at="2026-12-16T04:31:00Z",
        dry_run=True,
        max_items=1,
        pass1_model="grok-4.20-0309-non-reasoning",
        pass2_model="grok-4.20-0309-non-reasoning",
        pass1_max_tokens=128,
        pass2_max_tokens=128,
        invoker=model,
        verifier=_verifier,
        duplicates=lambda _fingerprint: None,
    )
    assert model.calls == ["grok-4.20-0309-non-reasoning"]
    pending_ids = [item["item_id"] for item in result.next_state["pending"]]
    assert pending_ids == ["model:s3:op:PutBucketEncryption"]
    assert "rss:ec2-c9-stockholm" in result.next_state["seen_ids"]
    assert "model:s3:op:PutBucketEncryption" not in result.next_state["seen_ids"]
    assert "no security keyword" in result.digest


def test_invalid_model_json_does_not_return_a_digest():
    item = _item("securityhub:S3.20", "security-hub", "new-control", "S3.20", "public access", DOCS, ["s3"])
    model = ScriptedModel(["this is not json"])
    with pytest.raises(ModelError):
        run_pipeline(
            [item],
            state={},
            catalog_text="catalog",
            cursor_update={"botocore_ref": "9.9.9"},
            notes=[],
            day="2026-12-16",
            run_at="2026-12-16T04:31:00Z",
            dry_run=False,
            max_items=25,
            pass1_model="grok-4.20-0309-non-reasoning",
            pass2_model="grok-4.20-0309-non-reasoning",
            pass1_max_tokens=128,
            pass2_max_tokens=128,
            invoker=model,
            verifier=_verifier,
            duplicates=lambda _fingerprint: None,
        )
