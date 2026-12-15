"""
SAML SSO Management — CRUD endpoints for managing SAML identity providers.

Endpoints:
  POST   /admin/saml/idp          — Create a new SAML IdP for the tenant
  GET    /admin/saml/idp          — List IdPs for the tenant
  DELETE /admin/saml/idp/{name}   — Remove an IdP
  GET    /saml/resolve-idp        — Resolve email domain → IdP name (public)
"""
import json
import os
import time
import boto3
from botocore.exceptions import ClientError
from common.utils import get_user_tenant
from common.audit import log_action as _log_audit

dynamodb = boto3.resource('dynamodb')
cognito = boto3.client('cognito-idp')

SAML_CONFIG_TABLE = os.environ.get('SAML_CONFIG_TABLE', 'fleetmarshal-saml-config-dev')
USER_POOL_ID = os.environ.get('USER_POOL_ID', '')
USER_POOL_CLIENT_ID = os.environ.get('USER_POOL_CLIENT_ID', '')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


def _get_current_supported_providers():
    """Get the current list of SupportedIdentityProviders from the User Pool Client."""
    try:
        resp = cognito.describe_user_pool_client(
            UserPoolId=USER_POOL_ID,
            ClientId=USER_POOL_CLIENT_ID
        )
        return resp['UserPoolClient'].get('SupportedIdentityProviders', [])
    except Exception as e:
        print(f"Error getting supported providers: {e}")
        return ['COGNITO', 'Google']


def _update_supported_providers(providers):
    """Update the User Pool Client's SupportedIdentityProviders list."""
    try:
        # Get current client config to preserve other settings
        resp = cognito.describe_user_pool_client(
            UserPoolId=USER_POOL_ID,
            ClientId=USER_POOL_CLIENT_ID
        )
        client_config = resp['UserPoolClient']

        cognito.update_user_pool_client(
            UserPoolId=USER_POOL_ID,
            ClientId=USER_POOL_CLIENT_ID,
            SupportedIdentityProviders=providers,
            # Preserve existing settings
            AllowedOAuthFlows=client_config.get('AllowedOAuthFlows', ['code']),
            AllowedOAuthScopes=client_config.get('AllowedOAuthScopes', ['openid', 'email', 'profile']),
            AllowedOAuthFlowsUserPoolClient=client_config.get('AllowedOAuthFlowsUserPoolClient', True),
            CallbackURLs=client_config.get('CallbackURLs', []),
            LogoutURLs=client_config.get('LogoutURLs', []),
            ExplicitAuthFlows=client_config.get('ExplicitAuthFlows', []),
        )
        print(f"Updated SupportedIdentityProviders: {providers}")
    except Exception as e:
        print(f"Error updating supported providers: {e}")
        raise


def create_idp(event, context):
    """
    POST /admin/saml/idp
    Body: { metadataXml?, metadataUrl?, displayName, emailDomain }
    Creates a SAML IdP in Cognito and stores the domain → tenant mapping.
    """
    try:
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Admin role required"})
            }

        body = json.loads(event.get('body', '{}'))
        metadata_xml = body.get('metadataXml')
        metadata_url = body.get('metadataUrl')
        display_name = body.get('displayName', '').strip()
        email_domain = body.get('emailDomain', '').strip().lower()

        if not display_name or not email_domain:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "displayName and emailDomain are required"})
            }

        if not metadata_xml and not metadata_url:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Either metadataXml or metadataUrl is required"})
            }

        # Check if domain is already claimed
        config_table = dynamodb.Table(SAML_CONFIG_TABLE)
        existing = config_table.get_item(Key={'emailDomain': email_domain})
        if 'Item' in existing:
            return {
                "statusCode": 409,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": f"Domain '{email_domain}' is already configured for SSO"})
            }

        # Sanitize provider name for Cognito (alphanumeric + hyphens only, max 32 chars)
        idp_name = f"SAML-{email_domain.replace('.', '-')}"[:32]

        # Build provider details
        provider_details = {}
        if metadata_url:
            provider_details['MetadataURL'] = metadata_url
        elif metadata_xml:
            provider_details['MetadataFile'] = metadata_xml

        # Create the IdP in Cognito
        try:
            cognito.create_identity_provider(
                UserPoolId=USER_POOL_ID,
                ProviderName=idp_name,
                ProviderType='SAML',
                ProviderDetails=provider_details,
                AttributeMapping={
                    'email': 'http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress',
                    'name': 'http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name',
                },
                IdpIdentifiers=[email_domain]
            )
        except cognito.exceptions.DuplicateProviderException:
            return {
                "statusCode": 409,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": f"An IdP with name '{idp_name}' already exists"})
            }

        # Add to User Pool Client's supported providers
        current_providers = _get_current_supported_providers()
        if idp_name not in current_providers:
            current_providers.append(idp_name)
            _update_supported_providers(current_providers)

        # Store domain → tenant mapping
        config_table.put_item(
            Item={
                'emailDomain': email_domain,
                'tenantId': tenant_id,
                'idpName': idp_name,
                'displayName': display_name,
                'createdAt': int(time.time()),
                'createdBy': user.get('email', ''),
            }
        )

        # Build the ACS URL and Entity ID for the customer to configure their IdP
        region = os.environ.get('AWS_REGION', 'us-east-1')
        acs_url = f"https://{os.environ.get('COGNITO_DOMAIN', 'fleetmarshal-dev')}.auth.{region}.amazoncognito.com/saml2/idpresponse"
        entity_id = f"urn:amazon:cognito:sp:{USER_POOL_ID}"

        try:
            _log_audit(tenant_id, idp_name, 'saml_idp_created',
                       f'Created SAML IdP "{display_name}" for domain {email_domain}',
                       user.get('email', ''), 'success', category='saml')
        except Exception:
            pass

        return {
            "statusCode": 201,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "idpName": idp_name,
                "emailDomain": email_domain,
                "displayName": display_name,
                "acsUrl": acs_url,
                "entityId": entity_id,
                "message": "SAML IdP created. Configure your IdP with the ACS URL and Entity ID above."
            })
        }

    except Exception as e:
        print(f"Error creating SAML IdP: {e}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def list_idps(event, context):
    """
    GET /admin/saml/idp
    Returns all SAML IdP configs for the tenant.
    """
    try:
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Admin role required"})
            }

        config_table = dynamodb.Table(SAML_CONFIG_TABLE)
        # Scan with tenant filter (small table)
        response = config_table.scan(
            FilterExpression='tenantId = :t',
            ExpressionAttributeValues={':t': tenant_id}
        )
        items = response.get('Items', [])

        # Add ACS URL and Entity ID for display
        region = os.environ.get('AWS_REGION', 'us-east-1')
        acs_url = f"https://{os.environ.get('COGNITO_DOMAIN', 'fleetmarshal-dev')}.auth.{region}.amazoncognito.com/saml2/idpresponse"
        entity_id = f"urn:amazon:cognito:sp:{USER_POOL_ID}"

        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "idps": items,
                "acsUrl": acs_url,
                "entityId": entity_id,
            }, default=str)
        }

    except Exception as e:
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def delete_idp(event, context):
    """
    DELETE /admin/saml/idp/{name}
    Removes a SAML IdP from Cognito and the config table.
    """
    try:
        user = get_user_tenant(event)
        tenant_id = user['tenantId']

        if user['role'] != 'Admin':
            return {
                "statusCode": 403,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Admin role required"})
            }

        idp_name = event['pathParameters']['name']

        # Verify the IdP belongs to this tenant
        config_table = dynamodb.Table(SAML_CONFIG_TABLE)
        # Find the config by scanning for the idpName
        response = config_table.scan(
            FilterExpression='idpName = :n AND tenantId = :t',
            ExpressionAttributeValues={':n': idp_name, ':t': tenant_id}
        )
        items = response.get('Items', [])

        if not items:
            return {
                "statusCode": 404,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "SAML IdP not found or not owned by your tenant"})
            }

        config = items[0]

        # Remove from Cognito
        try:
            cognito.delete_identity_provider(
                UserPoolId=USER_POOL_ID,
                ProviderName=idp_name
            )
        except ClientError as e:
            if e.response['Error']['Code'] != 'ResourceNotFoundException':
                raise

        # Remove from User Pool Client's supported providers
        current_providers = _get_current_supported_providers()
        if idp_name in current_providers:
            current_providers.remove(idp_name)
            _update_supported_providers(current_providers)

        # Remove from config table
        config_table.delete_item(Key={'emailDomain': config['emailDomain']})

        try:
            _log_audit(tenant_id, idp_name, 'saml_idp_deleted',
                       f'Deleted SAML IdP "{config.get("displayName", idp_name)}" for domain {config["emailDomain"]}',
                       user.get('email', ''), 'success', category='saml')
        except Exception:
            pass

        return {
            "statusCode": 204,
            "headers": CORS_HEADERS,
            "body": ""
        }

    except Exception as e:
        print(f"Error deleting SAML IdP: {e}")
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }


def resolve_idp(event, context):
    """
    GET /saml/resolve-idp?email=user@domain.com
    Public-ish endpoint to check if an email domain has SSO configured.
    Returns the IdP name and display name if found.
    """
    try:
        params = event.get('queryStringParameters') or {}
        email = params.get('email', '').strip().lower()

        if not email or '@' not in email:
            return {
                "statusCode": 400,
                "headers": CORS_HEADERS,
                "body": json.dumps({"error": "Valid email parameter required"})
            }

        domain = email.split('@')[1]

        config_table = dynamodb.Table(SAML_CONFIG_TABLE)
        response = config_table.get_item(Key={'emailDomain': domain})

        if 'Item' not in response:
            return {
                "statusCode": 200,
                "headers": CORS_HEADERS,
                "body": json.dumps({"ssoEnabled": False})
            }

        config = response['Item']
        return {
            "statusCode": 200,
            "headers": CORS_HEADERS,
            "body": json.dumps({
                "ssoEnabled": True,
                "idpName": config['idpName'],
                "displayName": config.get('displayName', config['idpName']),
            })
        }

    except Exception as e:
        return {
            "statusCode": 500,
            "headers": CORS_HEADERS,
            "body": json.dumps({"error": str(e)})
        }
