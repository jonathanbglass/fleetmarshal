"""Read-only check that the bootstrap stack is in place. Does not read state objects."""


def verify_bootstrap(iam, s3, *, deploy_role_name, state_bucket):
    role = iam.get_role(RoleName=deploy_role_name)["Role"]
    versioning = s3.get_bucket_versioning(Bucket=state_bucket)
    encryption = s3.get_bucket_encryption(Bucket=state_bucket)
    rules = encryption.get("ServerSideEncryptionConfiguration", {}).get("Rules", [])
    algorithm = ""
    if rules:
        algorithm = (rules[0].get("ApplyServerSideEncryptionByDefault") or {}).get("SSEAlgorithm", "")
    return {
        "deployRoleArn": role.get("Arn", ""),
        "stateBucket": state_bucket,
        "versioning": versioning.get("Status", ""),
        "encryption": algorithm,
    }
