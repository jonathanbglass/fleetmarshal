"""
Impact Assessment Handler — GET /impact/{connectionId}/{settingId}

Performs cross-account resource inventory to show the impact of a remediation
action BEFORE it is applied. This is a read-only operation.
"""
import json
import os
import boto3
from common.utils import get_user_tenant
from common.aws_lib import assume_role, chained_assume_role, check_s3_public_access, get_all_accounts, get_all_regions
from common.scanners import check_password_policy, check_iam_user_mfa, check_s3_encryption, check_dynamodb_pitr, check_cloudtrail, check_cloudtrail_s3_logging, check_unauthorized_api_alarm
from common.encoders import decimal_default

dynamodb = boto3.resource('dynamodb')
CONNECTIONS_TABLE = os.environ.get('CONNECTIONS_TABLE', 'fleetmarshal-connections-dev')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}

# Map settingId to impact assessment function
ASSESSMENT_HANDLERS = {
    'storage-1': '_assess_s3_bpa',
    'storage-3': '_assess_ebs_encryption',
    'iam-3': '_assess_iam_user_mfa',
    'iam-5': '_assess_password_policy',
    'storage-2': '_assess_s3_encryption',
    'db-1': '_assess_dynamodb_pitr',
    'logging-1': '_assess_cloudtrail',
    'logging-2': '_assess_cloudtrail',
    'logging-3': '_assess_cloudtrail_logging',
    'monitor-1': '_assess_unauthorized_alarm',
}


def get_impact(event, context):
    """
    GET /impact/{connectionId}/{settingId}
    Returns a cross-account resource inventory for the given setting.
    """
    try:
        connection_id = event['pathParameters']['connectionId']
        setting_id = event['pathParameters']['settingId']

        # Auth + tenant check
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        # Get connection
        table = dynamodb.Table(CONNECTIONS_TABLE)
        conn = table.get_item(Key={'id': connection_id}).get('Item')

        if not conn:
            return {"statusCode": 404, "headers": CORS_HEADERS, "body": json.dumps({"error": "Connection not found"})}

        if conn.get('tenantId') != tenant_id:
            return {"statusCode": 403, "headers": CORS_HEADERS, "body": json.dumps({"error": "Unauthorized"})}

        from common.preview_catalog import ACCOUNT_PREVIEW_SPECS, ORG_PREVIEW_SPECS, assess_impact

        catalogued = setting_id in ACCOUNT_PREVIEW_SPECS or setting_id in ORG_PREVIEW_SPECS
        if setting_id not in ASSESSMENT_HANDLERS and not catalogued:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": f"No impact assessment available for setting '{setting_id}'"})
            }

        from jobs import maybe_accept
        queued = maybe_accept(
            event,
            job_type='impact',
            function_name=os.environ.get('IMPACT_WORKER_FUNCTION', 'fleetmarshal-dev-impactWorker'),
            payload={
                'connectionId': connection_id,
                'settingId': setting_id,
                'userEmail': user['email'],
            },
            tenant_id=tenant_id,
            connection_id=connection_id,
            extra={'settingId': setting_id},
            message='Impact assessment started',
        )
        if queued:
            return queued

        # Assume management role
        mgmt_session = assume_role(conn['roleArn'], conn.get('externalId'))
        accounts = get_all_accounts(mgmt_session)

        if setting_id in ASSESSMENT_HANDLERS:
            handler_name = ASSESSMENT_HANDLERS[setting_id]
            handler_func = globals()[handler_name]
            findings = handler_func(mgmt_session, accounts)
        else:
            findings = assess_impact(setting_id, mgmt_session, accounts)

        result = {
            "settingId": setting_id,
            "connectionId": connection_id,
            "totalAccounts": len(accounts),
            "assessedAccounts": len(findings),
            "findings": findings
        }

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps(result, default=decimal_default)
        }

    except Exception as e:
        print(f"Error during impact assessment: {str(e)}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def _assess_s3_bpa(mgmt_session, accounts):
    """
    Inventories S3 buckets across member accounts that do NOT have full
    Block Public Access enabled.
    """
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            public_buckets = check_s3_public_access(member_session)
            if public_buckets:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "S3 Bucket",
                    "resources": public_buckets,
                    "count": len(public_buckets)
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def _assess_ebs_encryption(mgmt_session, accounts):
    """
    Checks which accounts/regions do NOT have EBS Encryption by Default enabled.
    Includes per-region EBS volume counts so users understand the blast radius.
    Uses parallel execution for both accounts and regions to avoid timeouts.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    EBS_DOC_URL = "https://docs.aws.amazon.com/ebs/latest/userguide/ebs-encryption.html"

    def _count_volumes(ec2_client):
        """Count total and unencrypted EBS volumes in a region."""
        total = 0
        unencrypted = 0
        try:
            paginator = ec2_client.get_paginator('describe_volumes')
            for page in paginator.paginate():
                for vol in page.get('Volumes', []):
                    total += 1
                    if not vol.get('Encrypted', False):
                        unencrypted += 1
        except Exception:
            pass
        return total, unencrypted

    def _check_account(acc):
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            regions = get_all_regions(member_session)

            def _check_region(region):
                try:
                    ec2 = member_session.client('ec2', region_name=region)
                    resp = ec2.get_ebs_encryption_by_default()
                    if not resp.get('EbsEncryptionByDefault', False):
                        total, unencrypted = _count_volumes(ec2)
                        return {
                            "region": region,
                            "totalVolumes": total,
                            "unencryptedVolumes": unencrypted,
                        }
                except Exception:
                    pass
                return None

            region_details = []
            with ThreadPoolExecutor(max_workers=8) as region_pool:
                for result in region_pool.map(_check_region, regions):
                    if result:
                        region_details.append(result)

            if region_details:
                total_volumes = sum(r["totalVolumes"] for r in region_details)
                total_unencrypted = sum(r["unencryptedVolumes"] for r in region_details)
                return {
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "EBS Default Encryption",
                    "resources": [
                        f"Region {r['region']}: EBS encryption NOT enabled "
                        f"({r['totalVolumes']} volumes, {r['unencryptedVolumes']} unencrypted)"
                        for r in region_details
                    ],
                    "count": len(region_details),
                    "volumeDetails": region_details,
                    "totalVolumes": total_volumes,
                    "unencryptedVolumes": total_unencrypted,
                    "awsDocUrl": EBS_DOC_URL,
                    "awsDocLabel": "EBS Encryption",
                    "guidance": (
                        "Enabling EBS encryption by default only affects NEW volumes created after the change. "
                        f"There are currently {total_unencrypted} existing unencrypted volume(s) across "
                        f"{len(region_details)} region(s) that will need to be manually encrypted or replaced."
                    ),
                }
        except Exception as e:
            return {
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            }
        return None

    findings = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(_check_account, acc) for acc in accounts]
        for future in as_completed(futures):
            result = future.result()
            if result:
                findings.append(result)
    return findings


def _assess_iam_user_mfa(mgmt_session, accounts):
    """
    Lists console IAM users that do not have an MFA device.
    MFA enrollment cannot be automated — this is inventory only.
    """
    IAM_MFA_DOC = "https://docs.aws.amazon.com/IAM/latest/UserGuide/id_credentials_mfa_enable.html"
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            result = check_iam_user_mfa(member_session)
            if not result['compliant']:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "IAM User",
                    "resources": result['findings'],
                    "findings": result['findings'][:50],
                    "count": len(result['findings']),
                    "action": "Console IAM users missing MFA (enrollment cannot be automated)",
                    "guidance": "Each user must enable MFA in the IAM console. FleetMarshal cannot enroll devices on their behalf.",
                    "awsDocUrl": IAM_MFA_DOC,
                    "awsDocLabel": "Enable MFA for IAM users",
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def _assess_password_policy(mgmt_session, accounts):
    """
    Checks which accounts do NOT require uppercase characters in their password policy.
    """
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            result = check_password_policy(member_session)
            if not result['compliant']:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "Password Policy",
                    "resources": result['findings'],
                    "count": 1
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def _assess_s3_encryption(mgmt_session, accounts):
    """
    Checks which accounts have S3 buckets without default encryption.
    """
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            result = check_s3_encryption(member_session)
            if not result['compliant']:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "S3 Bucket Encryption",
                    "resources": result['findings'],
                    "count": len(result['findings'])
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def _assess_dynamodb_pitr(mgmt_session, accounts):
    """
    Checks which accounts have DynamoDB tables without PITR.
    """
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            result = check_dynamodb_pitr(member_session)
            if not result['compliant']:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "DynamoDB Table",
                    "resources": result['findings'],
                    "count": len(result['findings'])
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def _assess_cloudtrail(mgmt_session, accounts):
    """
    Checks which accounts lack multi-region CloudTrail or log validation.
    Used for both logging-1 and logging-2.
    """
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            ct_results = check_cloudtrail(member_session)
            all_findings = ct_results['logging-1']['findings'] + ct_results['logging-2']['findings']
            if all_findings:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "CloudTrail Configuration",
                    "resources": all_findings,
                    "count": len(all_findings)
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def _assess_cloudtrail_logging(mgmt_session, accounts):
    """
    Checks which accounts have CloudTrail buckets without S3 access logging.
    """
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            result = check_cloudtrail_s3_logging(member_session)
            if not result['compliant']:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "CloudTrail S3 Logging",
                    "resources": result['findings'],
                    "count": len(result['findings'])
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def _assess_unauthorized_alarm(mgmt_session, accounts):
    """
    Checks which accounts lack unauthorized API alarm configuration.
    """
    findings = []
    for acc in accounts:
        acc_id = acc['Id']
        try:
            member_role_arn = f"arn:aws:iam::{acc_id}:role/FleetMarshal-SecurityRemediation"
            member_session = chained_assume_role(mgmt_session, member_role_arn, session_name="ImpactAssessment")
            result = check_unauthorized_api_alarm(member_session)
            if not result['compliant']:
                findings.append({
                    "accountId": acc_id,
                    "accountName": acc.get('Name', acc_id),
                    "resourceType": "CloudWatch Alarm",
                    "resources": result['findings'],
                    "count": 1
                })
        except Exception as e:
            findings.append({
                "accountId": acc_id,
                "accountName": acc.get('Name', acc_id),
                "error": f"Could not assess: {str(e)}"
            })
    return findings


def impact_worker(event, context):
    """Async worker invoked by get_impact(). Not attached to API Gateway."""
    from jobs import finish_from_http_result, fail_job

    job_id = event['jobId']
    fake_event = {
        'pathParameters': {
            'connectionId': event['connectionId'],
            'settingId': event['settingId'],
        },
        'requestContext': {
            'authorizer': {'claims': {'email': event['userEmail']}}
        },
        '_sync': True,
    }
    try:
        result = get_impact(fake_event, context)
        finish_from_http_result(job_id, result)
        return result
    except Exception as e:
        print(f"impact_worker error: {e}")
        fail_job(job_id, str(e))
        raise
