"""AWS sessions from the standard profile and environment chain.

Access keys are never accepted as arguments and never written to the plan file.
"""
import boto3


def session_for(profile=None, role_arn=None, external_id=None, region=None):
    """Return a boto3 session for one management account.

    ``profile`` selects a named profile. When it is omitted, boto3 uses the
    default credential chain (environment, then the default profile). When
    ``role_arn`` is set, that session calls AssumeRole. The temporary
    credentials stay in memory.
    """
    kwargs = {}
    if profile:
        kwargs["profile_name"] = profile
    if region:
        kwargs["region_name"] = region
    session = boto3.Session(**kwargs)
    if role_arn:
        session = assume_role(session, role_arn, external_id=external_id)
    return session


def assume_role(session, role_arn, external_id=None, session_name="orgadopt"):
    sts = session.client("sts")
    params = {
        "RoleArn": role_arn,
        "RoleSessionName": session_name[:64],
    }
    if external_id:
        params["ExternalId"] = external_id
    creds = sts.assume_role(**params)["Credentials"]
    return boto3.Session(
        aws_access_key_id=creds["AccessKeyId"],
        aws_secret_access_key=creds["SecretAccessKey"],
        aws_session_token=creds["SessionToken"],
        region_name=session.region_name,
    )


def org_client(session):
    # Organizations is a global API in us-east-1.
    return session.client("organizations", region_name="us-east-1")


def caller_account_id(session):
    return session.client("sts").get_caller_identity()["Account"]


def list_landing_zones(session):
    """Return Control Tower landing zones, or None when the API is unavailable."""
    try:
        client = session.client("controltower", region_name="us-east-1")
        resp = client.list_landing_zones()
    except Exception:
        return None
    if not isinstance(resp, dict):
        return None
    return resp.get("landingZones") or []


def member_org_client(source_session, account_id, role_name):
    """Organizations client inside a member account.

    The default role is OrganizationAccountAccessRole, which trusts the source
    management account for accounts that were created in that organization.
    """
    role_arn = f"arn:aws:iam::{account_id}:role/{role_name}"
    member = assume_role(source_session, role_arn, session_name="orgadopt-accept")
    return org_client(member)
