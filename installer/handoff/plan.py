"""Pure handoff plan. Billing is always off on a handed-off copy."""
from installer.validate import InputError, bucket_name, github_name, region, role_arn, state_key

DEPLOY_WORKFLOWS = ("deploy-backend.yml", "deploy-frontend.yml")
DISCONNECT_WORKFLOW = "installer-disconnect.yml"
DEFAULT_STATE_KEY = "fleetmarshal/terraform.tfstate"


def _kms_arn(value):
    text = (value or "").strip()
    if not text.startswith("arn:aws:kms:") or ":key/" not in text and ":alias/" not in text:
        raise InputError("KMS key must be a key or alias ARN")
    return text


def _template(value):
    text = (value or "").strip()
    if not text:
        return ""
    parts = text.split("/")
    if len(parts) != 2:
        raise InputError("template repository must be owner/name")
    return f"{github_name(parts[0], 'template owner')}/{github_name(parts[1], 'template repository')}"


def plan_handoff(
    *,
    github_owner,
    github_repo,
    deploy_role_arn,
    state_bucket,
    region_name,
    kms_key_arn,
    template_repository="",
    state_object_key=DEFAULT_STATE_KEY,
    enable_google_idp=False,
    private=True,
):
    """Variables the customer's workflows read. BILLING_ENABLED is false and cannot be overridden."""
    owner = github_name(github_owner, "GitHub owner")
    repo = github_name(github_repo, "GitHub repository")
    variables = {
        "AWS_DEPLOY_ROLE_ARN": role_arn(deploy_role_arn, "deploy role ARN"),
        "AWS_REGION": region(region_name),
        "TF_STATE_BUCKET": bucket_name(state_bucket, "state bucket"),
        "TF_STATE_KEY": state_key(state_object_key),
        "TF_STATE_KMS_KEY_ARN": _kms_arn(kms_key_arn),
        "BILLING_ENABLED": "false",
        "ENABLE_GOOGLE_IDP": "true" if enable_google_idp else "false",
    }
    if variables["BILLING_ENABLED"] != "false":
        raise InputError("handed-off copies keep billing off")
    return {
        "owner": owner,
        "repo": repo,
        "fullName": f"{owner}/{repo}",
        "private": bool(private),
        "template": _template(template_repository),
        "variables": variables,
        "workflows": list(DEPLOY_WORKFLOWS),
        "disconnectWorkflow": DISCONNECT_WORKFLOW,
        "billingEnabled": False,
    }
