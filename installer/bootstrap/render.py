"""Render the account-bootstrap CloudFormation template.

The deploy role permissions start from docs/github-oidc-deploy-role-policy.json
so the customer's pipeline matches the OpenTofu workflows. Two statements are
added here only: use of the state KMS key, and deletion of the installer role.
The shared policy file is not modified.
"""
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = REPO_ROOT / "docs" / "github-oidc-deploy-role-policy.json"
TEMPLATE_PATH = Path(__file__).resolve().parent / "fleetmarshal-account-bootstrap.json"
PUBLIC_TEMPLATE_PATH = (
    REPO_ROOT / "frontend" / "public" / "cf" / "fleetmarshal-account-bootstrap.json"
)

# Actions the installer role may call. A Deny NotAction blocks everything else,
# including after an extra policy is attached.
INSTALLER_ALLOWED_ACTIONS = (
    "cloudformation:DescribeStacks",
    "iam:DeleteRole",
    "iam:DeleteRolePolicy",
    "iam:DetachRolePolicy",
    "iam:GetRole",
    "iam:GetRolePolicy",
    "iam:ListAttachedRolePolicies",
    "iam:ListInstanceProfilesForRole",
    "iam:ListRolePolicies",
    "iam:ListRoleTags",
    "kms:DescribeKey",
    "kms:GetKeyRotationStatus",
    "s3:GetBucketLocation",
    "s3:GetBucketLogging",
    "s3:GetBucketPolicy",
    "s3:GetBucketPublicAccessBlock",
    "s3:GetBucketVersioning",
    "s3:GetEncryptionConfiguration",
    "s3:GetLifecycleConfiguration",
    "sts:GetCallerIdentity",
)

GITHUB_OIDC_THUMBPRINTS = (
    "6938fd4d98bab03faadb97b34396831e3780aea1",
    "1c58a3a8518e8759bf075b76b750d4f2df264fcd",
)


def _rewrite_state_bucket(node):
    if isinstance(node, str):
        if node == "arn:aws:s3:::YOUR_TF_STATE_BUCKET":
            return {"Fn::Sub": "${StateBucket.Arn}"}
        if node == "arn:aws:s3:::YOUR_TF_STATE_BUCKET/*":
            return {"Fn::Sub": "${StateBucket.Arn}/*"}
        return node
    if isinstance(node, list):
        return [_rewrite_state_bucket(item) for item in node]
    if isinstance(node, dict):
        return {key: _rewrite_state_bucket(value) for key, value in node.items()}
    return node


def deploy_statements():
    """Permission statements shared with the OpenTofu deploy role."""
    document = json.loads(POLICY_PATH.read_text())
    return _rewrite_state_bucket(document["Statement"])


def state_key_statement():
    return {
        "Sid": "StateKey",
        "Effect": "Allow",
        "Action": [
            "kms:Decrypt",
            "kms:Encrypt",
            "kms:GenerateDataKey",
        ],
        "Resource": {"Fn::GetAtt": ["StateKey", "Arn"]},
        "Condition": {
            "StringEquals": {
                "kms:ViaService": {"Fn::Sub": "s3.${AWS::Region}.amazonaws.com"},
            },
        },
    }


def describe_state_key_statement():
    # DescribeKey is a direct KMS call. OpenTofu does not send it via S3.
    return {
        "Sid": "DescribeStateKey",
        "Effect": "Allow",
        "Action": "kms:DescribeKey",
        "Resource": {"Fn::GetAtt": ["StateKey", "Arn"]},
    }


def delete_installer_statement():
    return {
        "Sid": "DeleteInstallerRole",
        "Effect": "Allow",
        "Action": [
            "iam:DeleteRole",
            "iam:DeleteRolePolicy",
            "iam:DetachRolePolicy",
            "iam:GetRole",
            "iam:ListAttachedRolePolicies",
            "iam:ListInstanceProfilesForRole",
            "iam:ListRolePolicies",
        ],
        "Resource": {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:role/${InstallerRoleName}"},
    }


def deploy_policy_document():
    base = deploy_statements() + [state_key_statement(), describe_state_key_statement()]
    with_delete = base + [delete_installer_statement()]
    return {
        "Version": "2012-10-17",
        "Statement": {
            "Fn::If": ["CreateInstallerRole", with_delete, base],
        },
    }


def installer_policy_document():
    read_actions = [
        "iam:GetRole",
        "iam:GetRolePolicy",
        "iam:ListAttachedRolePolicies",
        "iam:ListRolePolicies",
        "iam:ListRoleTags",
    ]
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "ReadDeployRole",
                "Effect": "Allow",
                "Action": read_actions,
                "Resource": {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:role/${DeployRoleName}"},
            },
            {
                "Sid": "ReadOwnRole",
                "Effect": "Allow",
                "Action": read_actions + ["iam:ListInstanceProfilesForRole"],
                "Resource": {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:role/${InstallerRoleName}"},
            },
            {
                "Sid": "DeleteSelf",
                "Effect": "Allow",
                "Action": [
                    "iam:DeleteRole",
                    "iam:DeleteRolePolicy",
                    "iam:DetachRolePolicy",
                    "iam:ListAttachedRolePolicies",
                    "iam:ListInstanceProfilesForRole",
                    "iam:ListRolePolicies",
                ],
                "Resource": {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:role/${InstallerRoleName}"},
            },
            {
                "Sid": "ReadStateBucketConfig",
                "Effect": "Allow",
                "Action": [
                    "s3:GetBucketLocation",
                    "s3:GetBucketLogging",
                    "s3:GetBucketPolicy",
                    "s3:GetBucketPublicAccessBlock",
                    "s3:GetBucketVersioning",
                    "s3:GetEncryptionConfiguration",
                    "s3:GetLifecycleConfiguration",
                ],
                "Resource": {"Fn::GetAtt": ["StateBucket", "Arn"]},
            },
            {
                "Sid": "DenyStateObjects",
                "Effect": "Deny",
                "Action": [
                    "s3:DeleteObject",
                    "s3:GetObject",
                    "s3:GetObjectVersion",
                    "s3:PutObject",
                ],
                "Resource": {"Fn::Sub": "${StateBucket.Arn}/*"},
            },
            {
                "Sid": "ReadStateKey",
                "Effect": "Allow",
                "Action": ["kms:DescribeKey", "kms:GetKeyRotationStatus"],
                "Resource": {"Fn::GetAtt": ["StateKey", "Arn"]},
            },
            {
                "Sid": "ReadThisStack",
                "Effect": "Allow",
                "Action": "cloudformation:DescribeStacks",
                "Resource": {"Ref": "AWS::StackId"},
            },
            {
                "Sid": "DenyUnlistedActions",
                "Effect": "Deny",
                "NotAction": list(INSTALLER_ALLOWED_ACTIONS),
                "Resource": "*",
            },
        ],
    }


def _parameters():
    return {
        "GitHubOrg": {
            "Type": "String",
            "AllowedPattern": "^[A-Za-z0-9_.-]{1,100}$",
            "Description": "GitHub user or organization that will own the FleetMarshal repository.",
        },
        "GitHubRepo": {
            "Type": "String",
            "AllowedPattern": "^[A-Za-z0-9_.-]{1,100}$",
            "Description": "Repository name whose main branch may assume the deploy role.",
        },
        "StateBucketName": {
            "Type": "String",
            "AllowedPattern": "^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$",
            "Description": "Globally unique bucket for OpenTofu state.",
        },
        "AccessLogsBucketName": {
            "Type": "String",
            "AllowedPattern": "^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$",
            "Description": "Bucket that receives access logs for the state bucket.",
        },
        "StateKey": {
            "Type": "String",
            "Default": "fleetmarshal/terraform.tfstate",
            "AllowedPattern": "^[A-Za-z0-9._/-]{3,200}$",
            "Description": "State object key. The lock object is this key plus .tflock.",
        },
        "DeployRoleName": {
            "Type": "String",
            "Default": "fleetmarshal-github-deploy",
            "AllowedPattern": "^[A-Za-z0-9+=,.@_-]{1,64}$",
            "Description": "IAM role GitHub Actions assumes with OIDC.",
        },
        "CreateOidcProvider": {
            "Type": "String",
            "Default": "true",
            "AllowedValues": ["true", "false"],
            "Description": "Create the GitHub OIDC provider. Set false when the account already has one.",
        },
        "CreateInstallerRole": {
            "Type": "String",
            "Default": "true",
            "AllowedValues": ["true", "false"],
            "Description": "Create the temporary installer role. Set false to skip it.",
        },
        "InstallerRoleName": {
            "Type": "String",
            "Default": "FleetMarshalInstaller",
            "AllowedPattern": "^[A-Za-z0-9+=,.@_-]{1,64}$",
            "Description": "Name of the temporary installer role.",
        },
        "InstallerPrincipalArn": {
            "Type": "String",
            "Default": "",
            "AllowedPattern": "^$|^arn:aws:iam::[0-9]{12}:role/[A-Za-z0-9+=,.@_/-]+$",
            "Description": "Role ARN allowed to assume the installer role. Required when the installer role is created. Not an account root.",
        },
        "ExternalId": {
            "Type": "String",
            "Default": "",
            "NoEcho": True,
            "AllowedPattern": "^$|^[A-Za-z0-9+=,.@:_-]{16,122}$",
            "Description": "External ID required to assume the installer role. Required when that role is created.",
        },
    }


def render_template():
    oidc_arn = {
        "Fn::If": [
            "CreateOidcProvider",
            {"Ref": "GitHubOidcProvider"},
            {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:oidc-provider/token.actions.githubusercontent.com"},
        ],
    }
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": (
            "FleetMarshal account bootstrap. Creates a GitHub OIDC deploy role, "
            "a KMS-encrypted OpenTofu state bucket with versioning, access logs, "
            "and native lock-file lifecycle, a workflow log KMS key, "
            "and a temporary installer role."
        ),
        "Parameters": _parameters(),
        "Rules": {
            "InstallerInputs": {
                "RuleCondition": {"Fn::Equals": [{"Ref": "CreateInstallerRole"}, "true"]},
                "Assertions": [
                    {
                        "Assert": {"Fn::Not": [{"Fn::Equals": [{"Ref": "InstallerPrincipalArn"}, ""]}]},
                        "AssertDescription": "InstallerPrincipalArn is required when CreateInstallerRole is true.",
                    },
                    {
                        "Assert": {"Fn::Not": [{"Fn::Equals": [{"Ref": "ExternalId"}, ""]}]},
                        "AssertDescription": "ExternalId is required when CreateInstallerRole is true.",
                    },
                ],
            },
        },
        "Conditions": {
            "CreateOidcProvider": {"Fn::Equals": [{"Ref": "CreateOidcProvider"}, "true"]},
            "CreateInstallerRole": {"Fn::Equals": [{"Ref": "CreateInstallerRole"}, "true"]},
        },
        "Metadata": {
            "AWS::CloudFormation::Interface": {
                "ParameterGroups": [
                    {
                        "Label": {"default": "GitHub"},
                        "Parameters": ["GitHubOrg", "GitHubRepo", "CreateOidcProvider", "DeployRoleName"],
                    },
                    {
                        "Label": {"default": "State"},
                        "Parameters": ["StateBucketName", "AccessLogsBucketName", "StateKey"],
                    },
                    {
                        "Label": {"default": "Installer"},
                        "Parameters": [
                            "CreateInstallerRole",
                            "InstallerRoleName",
                            "InstallerPrincipalArn",
                            "ExternalId",
                        ],
                    },
                ],
            },
        },
        "Resources": {
            "StateKey": {
                "Type": "AWS::KMS::Key",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "Description": "FleetMarshal OpenTofu state",
                    "EnableKeyRotation": True,
                    "KeyPolicy": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Sid": "AccountAdmin",
                                "Effect": "Allow",
                                "Principal": {"AWS": {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:root"}},
                                "Action": "kms:*",
                                "Resource": "*",
                            },
                        ],
                    },
                    "Tags": [{"Key": "Project", "Value": "fleetmarshal"}, {"Key": "Purpose", "Value": "opentofu-state"}],
                },
            },
            "StateKeyAlias": {
                "Type": "AWS::KMS::Alias",
                "Properties": {
                    "AliasName": "alias/fleetmarshal-opentofu-state",
                    "TargetKeyId": {"Ref": "StateKey"},
                },
            },
            "WorkflowLogKey": {
                "Type": "AWS::KMS::Key",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "Description": "FleetMarshal workflow log archive",
                    "EnableKeyRotation": True,
                    "KeyPolicy": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Sid": "AccountAdmin",
                                "Effect": "Allow",
                                "Principal": {"AWS": {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:root"}},
                                "Action": "kms:*",
                                "Resource": "*",
                            },
                        ],
                    },
                    "Tags": [
                        {"Key": "Project", "Value": "fleetmarshal"},
                        {"Key": "Purpose", "Value": "workflow-logs"},
                    ],
                },
            },
            "WorkflowLogKeyAlias": {
                "Type": "AWS::KMS::Alias",
                "Properties": {
                    "AliasName": "alias/fleetmarshal-workflow-logs",
                    "TargetKeyId": {"Ref": "WorkflowLogKey"},
                },
            },
            "AccessLogsBucket": {
                "Type": "AWS::S3::Bucket",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "BucketName": {"Ref": "AccessLogsBucketName"},
                    "BucketEncryption": {
                        "ServerSideEncryptionConfiguration": [
                            {
                                "ServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"},
                                "BucketKeyEnabled": True,
                            },
                        ],
                    },
                    "PublicAccessBlockConfiguration": {
                        "BlockPublicAcls": True,
                        "BlockPublicPolicy": True,
                        "IgnorePublicAcls": True,
                        "RestrictPublicBuckets": True,
                    },
                    "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
                    "VersioningConfiguration": {"Status": "Enabled"},
                    "LifecycleConfiguration": {
                        "Rules": [
                            {
                                "Id": "expire-access-logs",
                                "Status": "Enabled",
                                "Prefix": "state/",
                                "ExpirationInDays": 365,
                            },
                        ],
                    },
                    "Tags": [{"Key": "Project", "Value": "fleetmarshal"}, {"Key": "Purpose", "Value": "state-access-logs"}],
                },
            },
            "AccessLogsBucketPolicy": {
                "Type": "AWS::S3::BucketPolicy",
                "Properties": {
                    "Bucket": {"Ref": "AccessLogsBucket"},
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Sid": "DenyInsecureTransport",
                                "Effect": "Deny",
                                "Principal": "*",
                                "Action": "s3:*",
                                "Resource": [
                                    {"Fn::GetAtt": ["AccessLogsBucket", "Arn"]},
                                    {"Fn::Sub": "${AccessLogsBucket.Arn}/*"},
                                ],
                                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                            },
                            {
                                "Sid": "StateAccessLogs",
                                "Effect": "Allow",
                                "Principal": {"Service": "logging.s3.amazonaws.com"},
                                "Action": "s3:PutObject",
                                "Resource": {"Fn::Sub": "${AccessLogsBucket.Arn}/state/*"},
                                "Condition": {
                                    "ArnLike": {"aws:SourceArn": {"Fn::GetAtt": ["StateBucket", "Arn"]}},
                                    "StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}},
                                },
                            },
                        ],
                    },
                },
            },
            "StateBucket": {
                "Type": "AWS::S3::Bucket",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "BucketName": {"Ref": "StateBucketName"},
                    "BucketEncryption": {
                        "ServerSideEncryptionConfiguration": [
                            {
                                "ServerSideEncryptionByDefault": {
                                    "SSEAlgorithm": "aws:kms",
                                    "KMSMasterKeyID": {"Fn::GetAtt": ["StateKey", "Arn"]},
                                },
                                "BucketKeyEnabled": True,
                            },
                        ],
                    },
                    "VersioningConfiguration": {"Status": "Enabled"},
                    "PublicAccessBlockConfiguration": {
                        "BlockPublicAcls": True,
                        "BlockPublicPolicy": True,
                        "IgnorePublicAcls": True,
                        "RestrictPublicBuckets": True,
                    },
                    "OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]},
                    "LoggingConfiguration": {
                        "DestinationBucketName": {"Ref": "AccessLogsBucket"},
                        "LogFilePrefix": "state/",
                    },
                    "LifecycleConfiguration": {
                        "Rules": [
                            {
                                "Id": "expire-old-state-versions",
                                "Status": "Enabled",
                                "Prefix": {"Ref": "StateKey"},
                                "NoncurrentVersionExpirationInDays": 90,
                            },
                            {
                                "Id": "expire-lockfile-versions",
                                "Status": "Enabled",
                                "Prefix": {"Fn::Sub": "${StateKey}.tflock"},
                                "NoncurrentVersionExpirationInDays": 7,
                            },
                        ],
                    },
                    "Tags": [{"Key": "Project", "Value": "fleetmarshal"}, {"Key": "Purpose", "Value": "opentofu-state"}],
                },
            },
            "StateBucketPolicy": {
                "Type": "AWS::S3::BucketPolicy",
                "Properties": {
                    "Bucket": {"Ref": "StateBucket"},
                    "PolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Sid": "DenyInsecureTransport",
                                "Effect": "Deny",
                                "Principal": "*",
                                "Action": "s3:*",
                                "Resource": [
                                    {"Fn::GetAtt": ["StateBucket", "Arn"]},
                                    {"Fn::Sub": "${StateBucket.Arn}/*"},
                                ],
                                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
                            },
                            {
                                "Sid": "DenyUnencryptedPuts",
                                "Effect": "Deny",
                                "Principal": "*",
                                "Action": "s3:PutObject",
                                "Resource": {"Fn::Sub": "${StateBucket.Arn}/*"},
                                "Condition": {
                                    "StringNotEquals": {"s3:x-amz-server-side-encryption": "aws:kms"},
                                },
                            },
                        ],
                    },
                },
            },
            "GitHubOidcProvider": {
                "Type": "AWS::IAM::OIDCProvider",
                "Condition": "CreateOidcProvider",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "Url": "https://token.actions.githubusercontent.com",
                    "ClientIdList": ["sts.amazonaws.com"],
                    "ThumbprintList": list(GITHUB_OIDC_THUMBPRINTS),
                    "Tags": [{"Key": "Project", "Value": "fleetmarshal"}],
                },
            },
            "DeployRole": {
                "Type": "AWS::IAM::Role",
                "DeletionPolicy": "Retain",
                "UpdateReplacePolicy": "Retain",
                "Properties": {
                    "RoleName": {"Ref": "DeployRoleName"},
                    "Description": "GitHub Actions OpenTofu deploy role for this FleetMarshal repository.",
                    "MaxSessionDuration": 3600,
                    "AssumeRolePolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Effect": "Allow",
                                "Principal": {"Federated": oidc_arn},
                                "Action": "sts:AssumeRoleWithWebIdentity",
                                "Condition": {
                                    "StringEquals": {
                                        "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                                    },
                                    "StringLike": {
                                        "token.actions.githubusercontent.com:sub": [
                                            {"Fn::Sub": "repo:${GitHubOrg}/${GitHubRepo}:ref:refs/heads/main"},
                                            {"Fn::Sub": "repo:${GitHubOrg}/${GitHubRepo}:pull_request"},
                                        ],
                                    },
                                },
                            },
                        ],
                    },
                    "Tags": [{"Key": "Project", "Value": "fleetmarshal"}, {"Key": "Purpose", "Value": "github-deploy"}],
                },
            },
            "DeployPolicy": {
                "Type": "AWS::IAM::Policy",
                "Properties": {
                    "PolicyName": "fleetmarshal-github-deploy",
                    "Roles": [{"Ref": "DeployRole"}],
                    "PolicyDocument": deploy_policy_document(),
                },
            },
            "InstallerRole": {
                "Type": "AWS::IAM::Role",
                "Condition": "CreateInstallerRole",
                "Properties": {
                    "RoleName": {"Ref": "InstallerRoleName"},
                    "Description": "Temporary FleetMarshal installer role. Delete it during disconnect.",
                    "MaxSessionDuration": 3600,
                    "AssumeRolePolicyDocument": {
                        "Version": "2012-10-17",
                        "Statement": [
                            {
                                "Effect": "Allow",
                                "Principal": {"AWS": {"Ref": "InstallerPrincipalArn"}},
                                "Action": "sts:AssumeRole",
                                "Condition": {
                                    "StringEquals": {"sts:ExternalId": {"Ref": "ExternalId"}},
                                },
                            },
                        ],
                    },
                    "Tags": [{"Key": "Project", "Value": "fleetmarshal"}, {"Key": "Purpose", "Value": "installer"}],
                },
            },
            "InstallerPolicy": {
                "Type": "AWS::IAM::Policy",
                "Condition": "CreateInstallerRole",
                "Properties": {
                    "PolicyName": "fleetmarshal-installer",
                    "Roles": [{"Ref": "InstallerRole"}],
                    "PolicyDocument": installer_policy_document(),
                },
            },
        },
        "Outputs": {
            "DeployRoleArn": {
                "Description": "Set this as the AWS_DEPLOY_ROLE_ARN repository variable.",
                "Value": {"Fn::GetAtt": ["DeployRole", "Arn"]},
            },
            "StateBucketName": {
                "Description": "Set this as the TF_STATE_BUCKET repository variable.",
                "Value": {"Ref": "StateBucket"},
            },
            "StateKmsKeyArn": {
                "Description": "Set this as the TF_STATE_KMS_KEY_ARN repository variable.",
                "Value": {"Fn::GetAtt": ["StateKey", "Arn"]},
            },
            "WorkflowLogKmsKeyArn": {
                "Description": "Set this as the WORKFLOW_LOG_KMS_KEY_ARN repository variable.",
                "Value": {"Fn::GetAtt": ["WorkflowLogKey", "Arn"]},
            },
            "StateKey": {"Value": {"Ref": "StateKey"}},
            "LockMode": {"Value": "opentofu-s3-lockfile"},
            "LockObjectKey": {"Value": {"Fn::Sub": "${StateKey}.tflock"}},
            "AccessLogsBucketName": {"Value": {"Ref": "AccessLogsBucket"}},
            "OidcProviderArn": {"Value": oidc_arn},
            "Region": {"Value": {"Ref": "AWS::Region"}},
            "InstallerRoleArn": {
                "Condition": "CreateInstallerRole",
                "Description": "Temporary role. Disconnect deletes it.",
                "Value": {"Fn::GetAtt": ["InstallerRole", "Arn"]},
            },
        },
    }


def render_template_text():
    return json.dumps(render_template(), indent=2) + "\n"


def write_templates():
    text = render_template_text()
    TEMPLATE_PATH.write_text(text)
    PUBLIC_TEMPLATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    PUBLIC_TEMPLATE_PATH.write_text(text)
    return TEMPLATE_PATH, PUBLIC_TEMPLATE_PATH


def resolved_deploy_policy_size(branch="with-installer"):
    """Compact size of one Fn::If branch after intrinsics are replaced with long ARNs."""
    document = deploy_policy_document()
    chosen = document["Statement"]["Fn::If"][1 if branch == "with-installer" else 2]
    sample_bucket = "arn:aws:s3:::" + ("b" * 63)
    sample_key = "arn:aws:kms:us-east-1:123456789012:key/" + ("a" * 36)
    sample_role = "arn:aws:iam::123456789012:role/" + ("r" * 64)

    def _fill(node):
        if isinstance(node, dict):
            if "Fn::Sub" in node and isinstance(node["Fn::Sub"], str):
                text = node["Fn::Sub"]
                if "StateBucket" in text and text.endswith("/*"):
                    return sample_bucket + "/*"
                if "StateBucket" in text:
                    return sample_bucket
                if "InstallerRoleName" in text:
                    return sample_role
                return "x" * 80
            if "Fn::GetAtt" in node:
                return sample_key
            return {key: _fill(value) for key, value in node.items()}
        if isinstance(node, list):
            return [_fill(item) for item in node]
        return node

    filled = {"Version": "2012-10-17", "Statement": _fill(chosen)}
    return len(json.dumps(filled, separators=(",", ":")))
