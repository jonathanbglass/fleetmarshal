"""Build a CloudFormation quick-create URL for the account bootstrap template."""
import urllib.parse

from installer.validate import (
    InputError,
    bucket_name,
    external_id,
    github_name,
    https_url,
    region,
    role_arn,
    role_name,
    state_key,
)

STACK_NAME = "FleetMarshal-AccountBootstrap"


def suggest_logs_bucket(state_bucket):
    name = bucket_name(state_bucket, "state bucket")
    candidate = f"{name}-logs"
    if len(candidate) > 63:
        raise InputError("pass an access log bucket name; the state bucket name has no room for -logs")
    return bucket_name(candidate, "access log bucket")


def quick_create_url(
    *,
    region_name,
    template_url,
    github_org,
    github_repo,
    state_bucket,
    installer_principal_arn,
    external_id_value,
    access_logs_bucket=None,
    create_oidc="true",
    create_installer_role="true",
    deploy_role_name="fleetmarshal-github-deploy",
    installer_role_name="FleetMarshalInstaller",
    state_object_key="fleetmarshal/terraform.tfstate",
):
    """Return the console URL. The external id is a query parameter because CloudFormation needs it."""
    region_name = region(region_name)
    template_url = https_url(template_url)
    github_org = github_name(github_org, "GitHub owner")
    github_repo = github_name(github_repo, "GitHub repository")
    state_bucket = bucket_name(state_bucket, "state bucket")
    logs_bucket = bucket_name(access_logs_bucket, "access log bucket") if access_logs_bucket else suggest_logs_bucket(state_bucket)
    if logs_bucket == state_bucket:
        raise InputError("the access log bucket must be a different bucket")
    if create_oidc not in ("true", "false"):
        raise InputError("create_oidc must be true or false")
    if create_installer_role not in ("true", "false"):
        raise InputError("create_installer_role must be true or false")
    deploy_role_name = role_name(deploy_role_name, "deploy role name")
    installer_role_name = role_name(installer_role_name, "installer role name")
    state_object_key = state_key(state_object_key)
    principal = ""
    ext = ""
    if create_installer_role == "true":
        principal = role_arn(installer_principal_arn, "installer principal ARN")
        ext = external_id(external_id_value)

    pairs = [
        ("templateURL", template_url),
        ("stackName", STACK_NAME),
        ("param_GitHubOrg", github_org),
        ("param_GitHubRepo", github_repo),
        ("param_StateBucketName", state_bucket),
        ("param_AccessLogsBucketName", logs_bucket),
        ("param_StateKey", state_object_key),
        ("param_DeployRoleName", deploy_role_name),
        ("param_CreateOidcProvider", create_oidc),
        ("param_CreateInstallerRole", create_installer_role),
        ("param_InstallerRoleName", installer_role_name),
        ("param_InstallerPrincipalArn", principal),
        ("param_ExternalId", ext),
    ]
    query = urllib.parse.urlencode(pairs, quote_via=urllib.parse.quote)
    return (
        f"https://console.aws.amazon.com/cloudformation/home?region={urllib.parse.quote(region_name)}"
        f"#/stacks/quickcreate?{query}"
    )
