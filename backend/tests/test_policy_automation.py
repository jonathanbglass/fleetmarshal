"""Every approved setting has a declared automation path; wiring stays in sync."""
import json
import re
from pathlib import Path

from common.policy_automation import (
    CONTROLS,
    all_control_ids,
    direct_after_pipeline_ids,
    lambda_fix_ids,
    pipeline_labels,
    pipeline_tfvars,
    revert_ids,
    scan_only_ids,
    scan_only_reason,
)
from common.preview_catalog import ACCOUNT_PREVIEW_SPECS, ORG_PREVIEW_SPECS
from policy_generator import SETTING_LABELS, SETTING_TO_TFVAR

REPO_ROOT = Path(__file__).resolve().parents[2]
SETTINGS_PATH = Path(__file__).resolve().parents[1] / 'data' / 'settings.json'
REMEDIATION_PATH = Path(__file__).resolve().parents[1] / 'remediation.py'
REVERT_PATH = Path(__file__).resolve().parents[1] / 'revert.py'
FRONTEND_AUTOMATION = REPO_ROOT / 'frontend' / 'src' / 'policyAutomation.js'


def _setting_ids():
    return {s['id'] for s in json.loads(SETTINGS_PATH.read_text())}


def _quoted_setting_ids(path):
    return set(re.findall(r"setting_id\s*==\s*['\"]([a-z0-9-]+)['\"]", path.read_text()))


def test_catalog_covers_every_approved_setting():
    missing = sorted(_setting_ids() - all_control_ids())
    extra = sorted(all_control_ids() - _setting_ids())
    assert missing == [], f'policy_automation missing settings: {missing}'
    assert extra == [], f'policy_automation has unknown ids: {extra}'


def test_every_control_has_lambda_or_scan_only():
    bad = [sid for sid, spec in CONTROLS.items() if spec.get('fix') not in ('lambda', 'scan_only')]
    assert bad == []


def test_scan_only_controls_have_a_reason():
    missing = [sid for sid in scan_only_ids() if not scan_only_reason(sid)]
    assert missing == []


def test_pipeline_map_matches_catalog():
    assert SETTING_TO_TFVAR == pipeline_tfvars()
    assert SETTING_LABELS == pipeline_labels()


def test_direct_after_pipeline_matches_policy_worker():
    import policy
    assert set(policy.PER_ACCOUNT_SETTINGS) == direct_after_pipeline_ids()


def test_direct_after_pipeline_ids_have_worker_branches():
    text = (REPO_ROOT / 'backend' / 'policy.py').read_text()
    missing = [
        sid for sid in sorted(direct_after_pipeline_ids())
        if f"sid == '{sid}'" not in text
    ]
    assert missing == [], f'policy.py missing worker branches: {missing}'


def test_preview_scan_only_flags_match_catalog():
    preview_only = set()
    for specs in (ORG_PREVIEW_SPECS, ACCOUNT_PREVIEW_SPECS):
        for sid, spec in specs.items():
            if spec.get('scan_only'):
                preview_only.add(sid)
    assert preview_only == scan_only_ids()


def test_lambda_fix_ids_have_remediation_branches():
    worker_ids = _quoted_setting_ids(REMEDIATION_PATH)
    missing = sorted(lambda_fix_ids() - worker_ids)
    assert missing == [], f'remediation.py missing Fix branches: {missing}'


def test_lambda_fix_ids_have_revert_branches():
    revert_branches = _quoted_setting_ids(REVERT_PATH)
    missing = sorted(revert_ids() - revert_branches)
    assert missing == [], f'revert.py missing branches: {missing}'
    extra_revert = sorted(revert_ids() - lambda_fix_ids())
    assert extra_revert == [], f'revert marked for non-lambda controls: {extra_revert}'


def test_scan_only_ids_are_not_in_the_gitops_cart():
    overlap = sorted(scan_only_ids() & set(SETTING_TO_TFVAR))
    assert overlap == []


def test_frontend_policy_automation_matches_catalog():
    js = FRONTEND_AUTOMATION.read_text()
    labels_block = js.split('PIPELINE_SETTING_LABELS = {', 1)[1].split('};', 1)[0]
    frontend_pipeline = dict(re.findall(r"'([a-z0-9-]+)':\s*'([^']+)'", labels_block))
    assert frontend_pipeline == pipeline_labels()

    scan_block = js.split('SCAN_ONLY_SETTING_IDS = new Set([', 1)[1].split(']);', 1)[0]
    frontend_scan_only = set(re.findall(r"'([a-z0-9-]+)'", scan_block))
    assert frontend_scan_only == scan_only_ids()
