"""Build a compact check catalog from the FleetMarshal source tree."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

_SCANNED = re.compile(r"results\[['\"]([a-z]+-\d+)['\"]\]")
_CATALOG_LIMIT = 12000


def load_catalog(repo_root: Path) -> list[dict]:
    """Merge settings.json, policy_automation.CONTROLS, and scanner registrations."""
    root = Path(repo_root)
    settings_path = root / "backend" / "data" / "settings.json"
    controls_path = root / "backend" / "common" / "policy_automation.py"
    scanners_path = root / "backend" / "common" / "scanners.py"
    if not settings_path.is_file():
        raise FileNotFoundError(f"check catalog not found at {settings_path}")

    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    controls = _load_controls(controls_path) if controls_path.is_file() else {}
    scanned: set[str] = set()
    if scanners_path.is_file():
        scanned = set(_SCANNED.findall(scanners_path.read_text(encoding="utf-8")))

    rows: dict[str, dict] = {}
    for entry in settings:
        sid = str(entry["id"])
        spec = controls.get(sid) or {}
        rows[sid] = _row(
            sid=sid,
            category=str(entry.get("category") or ""),
            name=str(entry.get("name") or sid),
            description=str(entry.get("description") or ""),
            fix=str(spec.get("fix") or ""),
            scanned=sid in scanned,
        )
    for sid, spec in controls.items():
        if sid in rows:
            if not rows[sid]["fix"]:
                rows[sid]["fix"] = str(spec.get("fix") or "")
            continue
        rows[sid] = _row(
            sid=sid,
            category="",
            name=str(spec.get("pipeline_label") or sid),
            description=str(spec.get("notes") or spec.get("reason") or ""),
            fix=str(spec.get("fix") or ""),
            scanned=sid in scanned,
        )
    return [rows[key] for key in sorted(rows)]


def render_catalog(rows: list[dict]) -> str:
    lines = []
    for row in rows:
        scanned = "yes" if row["scanned"] else "no"
        lines.append(
            f"{row['id']} | {row['category']} | {row['name']} | "
            f"fix={row['fix']} | scanned={scanned} | {row['description']}"
        )
    text = "\n".join(lines)
    if len(text) <= _CATALOG_LIMIT:
        return text
    return text[: _CATALOG_LIMIT - 3].rstrip() + "..."


def _row(*, sid: str, category: str, name: str, description: str, fix: str, scanned: bool) -> dict:
    return {
        "id": sid,
        "category": " ".join(category.split()),
        "name": " ".join(name.split()),
        "description": " ".join(description.split()),
        "fix": fix,
        "scanned": scanned,
    }


def _load_controls(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == "CONTROLS":
                value = ast.literal_eval(node.value)
                if isinstance(value, dict):
                    return value
    return {}
