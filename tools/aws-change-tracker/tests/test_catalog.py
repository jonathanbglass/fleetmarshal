"""Catalog derivation from the FleetMarshal tree."""

import json
from pathlib import Path

from aws_change_tracker.catalog import load_catalog, render_catalog

REPO = Path(__file__).resolve().parents[3]


def test_real_repo_catalog_includes_existing_checks():
    rows = load_catalog(REPO)
    by_id = {row["id"]: row for row in rows}
    assert "storage-1" in by_id
    assert "iam-1" in by_id
    assert "logging-1" in by_id
    storage = by_id["storage-1"]
    assert storage["fix"] == "lambda"
    assert storage["scanned"] is True
    assert "Block Public Access" in storage["name"]
    text = render_catalog(rows)
    assert "storage-1 |" in text
    assert "fix=lambda" in text


def test_catalog_merges_a_control_that_is_only_in_the_automation_map(tmp_path: Path):
    backend = tmp_path / "backend"
    (backend / "data").mkdir(parents=True)
    (backend / "common").mkdir()
    (backend / "data" / "settings.json").write_text(
        json.dumps(
            [
                {
                    "id": "storage-1",
                    "category": "Storage",
                    "name": "Block Public Access",
                    "description": "Buckets stay private.",
                }
            ]
        ),
        encoding="utf-8",
    )
    (backend / "common" / "policy_automation.py").write_text(
        'CONTROLS = {\n'
        '    "storage-1": {"fix": "lambda", "pipeline_label": "S3 Block Public Access"},\n'
        '    "org-9": {"fix": "scan_only", "pipeline_label": "Example org check", "notes": "Org only."},\n'
        '}\n',
        encoding="utf-8",
    )
    (backend / "common" / "scanners.py").write_text(
        "results['storage-1'] = check_s3()\n",
        encoding="utf-8",
    )
    rows = {row["id"]: row for row in load_catalog(tmp_path)}
    assert rows["storage-1"]["fix"] == "lambda"
    assert rows["storage-1"]["scanned"] is True
    assert rows["org-9"]["fix"] == "scan_only"
    assert rows["org-9"]["scanned"] is False
    assert rows["org-9"]["name"] == "Example org check"
