"""
Shared test fixtures for FleetMarshal backend unit tests.
Sets up moto-mocked DynamoDB tables, SES, and common event builders.
"""
import os
import json
import pytest
import boto3
from moto import mock_aws

# ──────────────────────────────────────────────────────────────
#  Environment variables — set BEFORE any module-level imports
# ──────────────────────────────────────────────────────────────
ENV_VARS = {
    'USERS_TABLE': 'fleetmarshal-users-test',
    'TENANTS_TABLE': 'fleetmarshal-tenants-test',
    'CONNECTIONS_TABLE': 'fleetmarshal-connections-test',
    'SCAN_RESULTS_TABLE': 'fleetmarshal-scan-results-test',
    'APPROVED_SETTINGS_TABLE': 'fleetmarshal-approved-settings-test',
    'AUDIT_TRAIL_TABLE': 'fleetmarshal-audit-trail-test',
    'INVITATIONS_TABLE': 'fleetmarshal-invitations-test',
    'SNAPSHOTS_TABLE': 'fleetmarshal-remediation-snapshots-test',
    'COST_SNAPSHOTS_TABLE': 'fleetmarshal-cost-snapshots-test',
    'SAML_CONFIG_TABLE': 'fleetmarshal-saml-config-test',
    'ADOPTION_PLANS_TABLE': 'fleetmarshal-adoption-plans-test',
    'JOBS_TABLE': 'fleetmarshal-async-jobs-test',
    'INVENTORY_TABLE': 'fleetmarshal-org-state-inventory-test',
    'TERRAFORM_REPOS_TABLE': 'fleetmarshal-terraform-repos-test',
    'NOTIFICATION_THRESHOLD': '80',
    'SENDER_EMAIL': 'noreply@example.com',
    'PLATFORM_ADMIN_EMAILS': 'platform-admin@example.com',
    'APP_URL': 'https://example.com',
    'IS_OFFLINE': '',
    'AWS_DEFAULT_REGION': 'us-east-1',
    'AWS_ACCESS_KEY_ID': 'testing',
    'AWS_SECRET_ACCESS_KEY': 'testing',
    'AWS_SECURITY_TOKEN': 'testing',
    'AWS_SESSION_TOKEN': 'testing',
}


@pytest.fixture(autouse=True)
def set_env(monkeypatch):
    """Inject test env vars for every test."""
    for k, v in ENV_VARS.items():
        monkeypatch.setenv(k, v)


# ──────────────────────────────────────────────────────────────
#  DynamoDB table schemas
# ──────────────────────────────────────────────────────────────
TABLE_DEFS = {
    'fleetmarshal-users-test': {
        'KeySchema': [{'AttributeName': 'email', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [{'AttributeName': 'email', 'AttributeType': 'S'}],
    },
    'fleetmarshal-tenants-test': {
        'KeySchema': [{'AttributeName': 'tenantId', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [{'AttributeName': 'tenantId', 'AttributeType': 'S'}],
    },
    'fleetmarshal-connections-test': {
        'KeySchema': [{'AttributeName': 'id', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [
            {'AttributeName': 'id', 'AttributeType': 'S'},
            {'AttributeName': 'tenantId', 'AttributeType': 'S'},
        ],
        'GlobalSecondaryIndexes': [{
            'IndexName': 'TenantIndex',
            'KeySchema': [{'AttributeName': 'tenantId', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
        }],
    },
    'fleetmarshal-scan-results-test': {
        'KeySchema': [
            {'AttributeName': 'connectionId', 'KeyType': 'HASH'},
            {'AttributeName': 'scanId', 'KeyType': 'RANGE'},
        ],
        'AttributeDefinitions': [
            {'AttributeName': 'connectionId', 'AttributeType': 'S'},
            {'AttributeName': 'scanId', 'AttributeType': 'S'},
        ],
    },
    'fleetmarshal-approved-settings-test': {
        'KeySchema': [{'AttributeName': 'id', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [{'AttributeName': 'id', 'AttributeType': 'S'}],
    },
    'fleetmarshal-audit-trail-test': {
        'KeySchema': [
            {'AttributeName': 'tenantId', 'KeyType': 'HASH'},
            {'AttributeName': 'timestamp', 'KeyType': 'RANGE'},
        ],
        'AttributeDefinitions': [
            {'AttributeName': 'tenantId', 'AttributeType': 'S'},
            {'AttributeName': 'timestamp', 'AttributeType': 'S'},
            {'AttributeName': 'connectionId', 'AttributeType': 'S'},
        ],
        'GlobalSecondaryIndexes': [{
            'IndexName': 'ConnectionIndex',
            'KeySchema': [{'AttributeName': 'connectionId', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
        }],
    },
    'fleetmarshal-invitations-test': {
        'KeySchema': [{'AttributeName': 'token', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [
            {'AttributeName': 'token', 'AttributeType': 'S'},
            {'AttributeName': 'tenantId', 'AttributeType': 'S'},
            {'AttributeName': 'createdAt', 'AttributeType': 'N'},
        ],
        'GlobalSecondaryIndexes': [{
            'IndexName': 'TenantIndex',
            'KeySchema': [
                {'AttributeName': 'tenantId', 'KeyType': 'HASH'},
                {'AttributeName': 'createdAt', 'KeyType': 'RANGE'},
            ],
            'Projection': {'ProjectionType': 'ALL'},
        }],
    },
    'fleetmarshal-remediation-snapshots-test': {
        'KeySchema': [
            {'AttributeName': 'connectionId', 'KeyType': 'HASH'},
            {'AttributeName': 'sk', 'KeyType': 'RANGE'},
        ],
        'AttributeDefinitions': [
            {'AttributeName': 'connectionId', 'AttributeType': 'S'},
            {'AttributeName': 'sk', 'AttributeType': 'S'},
        ],
    },
    'fleetmarshal-cost-snapshots-test': {
        'KeySchema': [{'AttributeName': 'date', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [{'AttributeName': 'date', 'AttributeType': 'S'}],
    },
    'fleetmarshal-saml-config-test': {
        'KeySchema': [{'AttributeName': 'emailDomain', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [{'AttributeName': 'emailDomain', 'AttributeType': 'S'}],
    },
    'fleetmarshal-adoption-plans-test': {
        'KeySchema': [{'AttributeName': 'planId', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [
            {'AttributeName': 'planId', 'AttributeType': 'S'},
            {'AttributeName': 'tenantId', 'AttributeType': 'S'},
        ],
        'GlobalSecondaryIndexes': [{
            'IndexName': 'TenantIndex',
            'KeySchema': [{'AttributeName': 'tenantId', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
        }],
    },
    'fleetmarshal-async-jobs-test': {
        'KeySchema': [{'AttributeName': 'jobId', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [{'AttributeName': 'jobId', 'AttributeType': 'S'}],
    },
    'fleetmarshal-org-state-inventory-test': {
        'KeySchema': [
            {'AttributeName': 'connectionId', 'KeyType': 'HASH'},
            {'AttributeName': 'sk', 'KeyType': 'RANGE'},
        ],
        'AttributeDefinitions': [
            {'AttributeName': 'connectionId', 'AttributeType': 'S'},
            {'AttributeName': 'sk', 'AttributeType': 'S'},
        ],
    },
    'fleetmarshal-terraform-repos-test': {
        'KeySchema': [{'AttributeName': 'id', 'KeyType': 'HASH'}],
        'AttributeDefinitions': [
            {'AttributeName': 'id', 'AttributeType': 'S'},
            {'AttributeName': 'tenantId', 'AttributeType': 'S'},
        ],
        'GlobalSecondaryIndexes': [{
            'IndexName': 'TenantIndex',
            'KeySchema': [{'AttributeName': 'tenantId', 'KeyType': 'HASH'}],
            'Projection': {'ProjectionType': 'ALL'},
        }],
    },
}


@pytest.fixture
def aws_mock():
    """Provides a running moto mock context with all DynamoDB tables created."""
    with mock_aws():
        ddb = boto3.resource('dynamodb', region_name='us-east-1')
        for table_name, schema in TABLE_DEFS.items():
            params = {
                'TableName': table_name,
                'BillingMode': 'PAY_PER_REQUEST',
                **schema,
            }
            ddb.create_table(**params)
        yield ddb


# ──────────────────────────────────────────────────────────────
#  Event builders
# ──────────────────────────────────────────────────────────────
def make_api_event(body=None, path_params=None, query_params=None,
                   email='admin@test.com'):
    """Build a mock API Gateway event with Cognito auth claims."""
    event = {
        'requestContext': {
            'authorizer': {
                'claims': {'email': email}
            }
        },
        'pathParameters': path_params or {},
        'queryStringParameters': query_params or {},
    }
    if body is not None:
        event['body'] = json.dumps(body)
    return event


def seed_user(ddb, email='admin@test.com', tenant_id='t-123', role='Admin'):
    """Seed a user record to satisfy get_user_tenant lookups."""
    ddb.Table(ENV_VARS['USERS_TABLE']).put_item(Item={
        'email': email,
        'tenantId': tenant_id,
        'role': role,
    })
    return {'email': email, 'tenantId': tenant_id, 'role': role}


def seed_tenant(ddb, tenant_id='t-123', name='Test Org', tier='free_trial', **overrides):
    """Seed a tenant record."""
    item = {
        'tenantId': tenant_id,
        'businessName': name,
        'tier': tier,
        'maxAccounts': 10,
        'maxOrganizations': 1,
        **overrides,
    }
    ddb.Table(ENV_VARS['TENANTS_TABLE']).put_item(Item=item)


def seed_connection(ddb, conn_id='conn-1', tenant_id='t-123', **overrides):
    """Seed a connection record."""
    item = {
        'id': conn_id,
        'tenantId': tenant_id,
        'name': 'Test Organization',
        'roleArn': 'arn:aws:iam::123456789012:role/FleetMarshal',
        'externalId': 'ext-123',
        **overrides,
    }
    ddb.Table(ENV_VARS['CONNECTIONS_TABLE']).put_item(Item=item)
    return item


def seed_invitation(ddb, token='inv-tok-1', email='invitee@test.com',
                    tenant_id='t-123', role='Viewer', status='pending',
                    created_at=1700000000, expires_at=1700604800):
    """Seed an invitation record."""
    item = {
        'token': token,
        'email': email,
        'tenantId': tenant_id,
        'role': role,
        'invitedBy': 'admin@test.com',
        'status': status,
        'createdAt': created_at,
        'expiresAt': expires_at,
        'ttl': expires_at,
    }
    ddb.Table(ENV_VARS['INVITATIONS_TABLE']).put_item(Item=item)
    return item


def seed_saml_config(ddb, email_domain='acme.com', tenant_id='t-123',
                     idp_name='SAML-acme-com', display_name='Acme SSO',
                     verified=True):
    """Seed a SAML IdP config record.

    verified=True is an active domain. verified=False is a claim that has
    not passed the DNS check and must not route SSO.
    """
    item = {
        'emailDomain': email_domain,
        'tenantId': tenant_id,
        'idpName': idp_name,
        'displayName': display_name,
        'createdAt': 1700000000,
        'createdBy': 'admin@test.com',
        'verificationToken': 'test-token',
        'idpProvisioned': bool(verified),
        'verificationStatus': 'verified' if verified else 'pending',
    }
    ddb.Table(ENV_VARS['SAML_CONFIG_TABLE']).put_item(Item=item)
    return item


def inline_async(worker_fn):
    """Return a launch_async replacement that runs the worker in-process."""
    def _launch(function_name, payload):
        worker_fn(payload, None)
    return _launch


def queued_job(ddb, http_result):
    """Assert HTTP 202 and return the DynamoDB job item."""
    assert http_result['statusCode'] == 202, http_result
    body = json.loads(http_result['body'])
    item = ddb.Table(ENV_VARS['JOBS_TABLE']).get_item(Key={'jobId': body['jobId']}).get('Item')
    assert item, f"job {body.get('jobId')} not found"
    return item
