import os
import boto3

dynamodb = boto3.resource('dynamodb')
users_table = dynamodb.Table(os.environ['USERS_TABLE'])
tenants_table = dynamodb.Table(os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev'))


class TenantDisabledException(Exception):
    """Raised when a disabled tenant tries to access the API."""
    pass


def get_user_tenant(event):
    request_context = event.get('requestContext', {})
    authorizer = request_context.get('authorizer', {})
    claims = authorizer.get('claims', {})
    email = claims.get('email') or authorizer.get('email')
    if not email:
        raise Exception('Unauthorized: Email claim not found')
    resp = users_table.get_item(Key={'email': email})
    user = resp.get('Item')
    if not user:
        raise Exception('User profile not found')

    # Fetch tenant tier
    tenant_id = user['tenantId']
    tier = 'free_trial'
    try:
        tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
        tenant = tenant_resp.get('Item')
        if tenant:
            tier = tenant.get('tier', 'free_trial')
    except Exception:
        pass

    if tier == 'disabled':
        raise TenantDisabledException(
            'Your account has been disabled. Please upgrade at /billing or contact support.'
        )

    return {
        'email': user['email'],
        'tenantId': tenant_id,
        'role': user.get('role', 'Member'),
        'tier': tier,
    }
