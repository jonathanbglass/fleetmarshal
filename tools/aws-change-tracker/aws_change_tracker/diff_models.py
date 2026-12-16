"""Diff two botocore service-model trees for security-relevant changes."""

from __future__ import annotations

import json
from pathlib import Path

from aws_change_tracker.items import ChangeItem, collapse
from aws_change_tracker.names import is_security_name, is_security_service

_BLOB = "https://github.com/boto/botocore/blob/{ref}/botocore/data/{service}/{version}/service-2.json"
_TREE = "https://github.com/boto/botocore/tree/{ref}/botocore/data/{service}"
_COMPARE = "https://github.com/boto/botocore/compare/{old}...{new}"


def diff_service_models(
    old_root: Path,
    new_root: Path,
    *,
    old_ref: str,
    new_ref: str,
) -> list[ChangeItem]:
    """Return security-relevant model changes between two `botocore/data` trees.

    A new service becomes one item. A new operation on an existing service
    becomes one item. A new security-relevant parameter on an existing
    operation becomes one item. Deprecations of security-relevant operations
    or parameters become items. Unrelated new parameters are ignored.
    """
    old_services = _services(Path(old_root))
    new_services = _services(Path(new_root))
    compare = _COMPARE.format(old=old_ref, new=new_ref)
    items: list[ChangeItem] = []

    for name in sorted(set(new_services) - set(old_services)):
        model, version = new_services[name]
        qualifying = _qualifying_operations(model)
        if not qualifying and not is_security_service(name):
            continue
        service_id = str((model.get("metadata") or {}).get("serviceId") or name)
        summary_names = ", ".join(qualifying[:8]) or "security service"
        items.append(
            ChangeItem(
                item_id=f"model:{name}:service",
                source="api-model",
                kind="new-service",
                title=f"New AWS API service {service_id}",
                summary=f"botocore {new_ref} adds service {service_id}. Operations: {summary_names}.",
                services=[name],
                source_urls=[_TREE.format(ref=new_ref, service=name), compare],
            )
        )

    for name in sorted(set(old_services) & set(new_services)):
        old_model, _old_version = old_services[name]
        new_model, new_version = new_services[name]
        items.extend(
            _diff_service(
                name,
                old_model,
                new_model,
                version=new_version,
                old_ref=old_ref,
                new_ref=new_ref,
                compare=compare,
            )
        )
    return items


def _diff_service(
    name: str,
    old_model: dict,
    new_model: dict,
    *,
    version: str,
    old_ref: str,
    new_ref: str,
    compare: str,
) -> list[ChangeItem]:
    blob = _BLOB.format(ref=new_ref, service=name, version=version)
    urls = [blob, compare]
    old_ops = old_model.get("operations") or {}
    new_ops = new_model.get("operations") or {}
    items: list[ChangeItem] = []

    for op_name in sorted(set(new_ops) - set(old_ops)):
        operation = new_ops[op_name]
        member_names = _security_members(new_model, operation)
        if not is_security_name(op_name) and not member_names:
            continue
        listed = ", ".join(member_names[:8]) or "none"
        items.append(
            ChangeItem(
                item_id=f"model:{name}:op:{op_name}",
                source="api-model",
                kind="new-operation",
                title=f"New {name} operation {op_name}",
                summary=(
                    f"{collapse(operation.get('documentation') or '', 280)} "
                    f"Security-relevant members: {listed}."
                ).strip(),
                services=[name],
                source_urls=list(urls),
            )
        )

    for op_name in sorted(set(old_ops) & set(new_ops)):
        old_op = old_ops[op_name]
        new_op = new_ops[op_name]
        if _is_deprecated(new_op) and not _is_deprecated(old_op):
            if is_security_name(op_name) or _security_members(new_model, new_op):
                items.append(
                    ChangeItem(
                        item_id=f"model:{name}:deprecated:{op_name}",
                        source="api-model",
                        kind="deprecation",
                        title=f"Deprecated {name} operation {op_name}",
                        summary=collapse(new_op.get("documentation") or "Operation deprecated.", 280),
                        services=[name],
                        source_urls=list(urls),
                    )
                )
        old_members = _member_map(old_model, old_op)
        new_members = _member_map(new_model, new_op)
        for member in sorted(set(new_members) - set(old_members)):
            if not is_security_name(member):
                continue
            items.append(
                ChangeItem(
                    item_id=f"model:{name}:param:{op_name}:{member}",
                    source="api-model",
                    kind="new-parameter",
                    title=f"New {name} parameter {op_name}.{member}",
                    summary=f"{op_name} accepts new member {member}.",
                    services=[name],
                    source_urls=list(urls),
                )
            )
        for member in sorted(set(old_members) & set(new_members)):
            spec = new_members.get(member) or {}
            old_spec = old_members.get(member) or {}
            if not isinstance(spec, dict) or not spec.get("deprecated"):
                continue
            if isinstance(old_spec, dict) and old_spec.get("deprecated"):
                continue
            if not is_security_name(member):
                continue
            items.append(
                ChangeItem(
                    item_id=f"model:{name}:deprecated-param:{op_name}:{member}",
                    source="api-model",
                    kind="deprecation",
                    title=f"Deprecated {name} parameter {op_name}.{member}",
                    summary=f"Member {member} on {op_name} is deprecated.",
                    services=[name],
                    source_urls=list(urls),
                )
            )
    return items


def _services(root: Path) -> dict[str, tuple[dict, str]]:
    found: dict[str, tuple[dict, str]] = {}
    if not root.is_dir():
        return found
    for service_dir in sorted(path for path in root.iterdir() if path.is_dir()):
        loaded = _latest_model(service_dir)
        if loaded is None:
            continue
        model, version = loaded
        found[service_dir.name] = (model, version)
    return found


def _latest_model(service_dir: Path) -> tuple[dict, str] | None:
    dated = []
    for child in service_dir.iterdir():
        if child.is_dir() and (child / "service-2.json").is_file():
            dated.append(child)
    if not dated:
        return None
    chosen = sorted(dated, key=lambda path: path.name)[-1]
    try:
        model = json.loads((chosen / "service-2.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if not isinstance(model, dict):
        return None
    return model, chosen.name


def _qualifying_operations(model: dict) -> list[str]:
    names = []
    for op_name, operation in sorted((model.get("operations") or {}).items()):
        if is_security_name(op_name) or _security_members(model, operation):
            names.append(op_name)
    return names


def _security_members(model: dict, operation: dict) -> list[str]:
    return [member for member in sorted(_member_map(model, operation)) if is_security_name(member)]


def _member_map(model: dict, operation: dict) -> dict:
    shape_name = ((operation or {}).get("input") or {}).get("shape")
    if not shape_name:
        return {}
    shape = (model.get("shapes") or {}).get(shape_name) or {}
    members = shape.get("members") or {}
    return members if isinstance(members, dict) else {}


def _is_deprecated(operation: dict) -> bool:
    if operation.get("deprecated") is True:
        return True
    return "deprecat" in str(operation.get("documentation") or "").lower()
