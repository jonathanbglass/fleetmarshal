"""Delete the installer role. The caller must be a different principal."""
import re

from botocore.exceptions import ClientError

_NAME = re.compile(r"^[A-Za-z0-9+=,.@_-]{1,64}$")


class RoleDeleteError(ValueError):
    pass


def validate_installer_role_name(role_name):
    name = (role_name or "").strip()
    if not _NAME.fullmatch(name):
        raise RoleDeleteError("installer role name contains unsupported characters")
    lowered = name.lower()
    if lowered == "fleetmarshal-github-deploy" or lowered.endswith("-lambdarole"):
        raise RoleDeleteError("refusing to delete the deploy role or a lambda execution role")
    if lowered.startswith("aws"):
        raise RoleDeleteError("refusing to delete a service role")
    return name


def assert_caller_is_not_target(caller_arn, role_name):
    arn = caller_arn or ""
    if arn.endswith(f"role/{role_name}") or f"assumed-role/{role_name}/" in arn:
        raise RoleDeleteError(
            "the installer role cannot delete itself; use the deploy role or an account admin"
        )


def _client_code(error):
    return (error.response.get("Error") or {}).get("Code", "")


def delete_installer_role(iam, role_name, caller_arn=""):
    """Detach policies and delete the role. Returns a report record."""
    name = validate_installer_role_name(role_name)
    if caller_arn:
        assert_caller_is_not_target(caller_arn, name)
    try:
        role = iam.get_role(RoleName=name)["Role"]
    except ClientError as exc:
        if _client_code(exc) == "NoSuchEntity":
            return {"type": "iam-role", "name": name, "status": "absent"}
        raise
    arn = role.get("Arn", "")
    attached = iam.list_attached_role_policies(RoleName=name).get("AttachedPolicies", [])
    for policy in attached:
        iam.detach_role_policy(RoleName=name, PolicyArn=policy["PolicyArn"])
    inline_names = iam.list_role_policies(RoleName=name).get("PolicyNames", [])
    for policy_name in inline_names:
        iam.delete_role_policy(RoleName=name, PolicyName=policy_name)
    profiles = iam.list_instance_profiles_for_role(RoleName=name).get("InstanceProfiles", [])
    for profile in profiles:
        iam.remove_role_from_instance_profile(
            InstanceProfileName=profile["InstanceProfileName"],
            RoleName=name,
        )
    iam.delete_role(RoleName=name)
    return {
        "type": "iam-role",
        "name": name,
        "arn": arn,
        "status": "deleted",
        "detachedPolicies": len(attached),
        "inlinePolicies": len(inline_names),
    }
