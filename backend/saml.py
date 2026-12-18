"""
SAML SSO Management — CRUD endpoints for managing SAML identity providers.

Endpoints:
  POST   /admin/saml/idp                 — Claim a domain and store IdP metadata
  GET    /admin/saml/idp                 — List IdPs for the tenant
  POST   /admin/saml/idp/{name}/verify   — Confirm DNS ownership and enable the IdP
  DELETE /admin/saml/idp/{name}          — Remove an IdP
  GET    /saml/resolve-idp               — Resolve a verified domain to an IdP name

A claimed domain does not route SSO or accept just-in-time users until
verificationStatus is verified.
"""
import json
import os
import secrets
import time
import urllib.parse

import boto3
from botocore.exceptions import ClientError

from common.audit import log_action as _log_audit
from common.dns_txt import DNSLookupError, lookup_txt_records
from common.utils import get_user_tenant
from saml_domain import (
    PENDING,
    VERIFIED,
    blocks_other_tenant,
    challenge_name,
    challenge_value,
    idp_was_provisioned,
    is_verified,
    normalize_domain,
    txt_matches,
)

dynamodb = boto3.resource('dynamodb')
cognito = boto3.client('cognito-idp')

SAML_CONFIG_TABLE = os.environ.get('SAML_CONFIG_TABLE', 'fleetmarshal-saml-config-dev')
USER_POOL_ID = os.environ.get('USER_POOL_ID', '')
USER_POOL_CLIENT_ID = os.environ.get('USER_POOL_CLIENT_ID', '')

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Credentials": True,
}


def _response(status, payload):
    body = "" if payload is None else json.dumps(payload, default=str)
    return {
        "statusCode": status,
        "headers": CORS_HEADERS,
        "body": body,
    }


def _require_admin(event):
    user = get_user_tenant(event)
    if user['role'] != 'Admin':
        return None, _response(403, {"error": "Admin role required"})
    return user, None


def _table():
    return dynamodb.Table(SAML_CONFIG_TABLE)


def _sp_details():
    region = os.environ.get('AWS_REGION', 'us-east-1')
    domain = os.environ.get('COGNITO_DOMAIN', 'fleetmarshal-dev')
    acs_url = f"https://{domain}.auth.{region}.amazoncognito.com/saml2/idpresponse"
    entity_id = f"urn:amazon:cognito:sp:{USER_POOL_ID}"
    return acs_url, entity_id


def _idp_name_for(domain):
    return f"SAML-{domain.replace('.', '-')}"[:32]


def _metadata_fields(metadata_url, metadata_xml):
    url = (metadata_url or '').strip()
    if url:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != 'https' or not parsed.netloc or len(url) > 2048:
            raise ValueError('metadataUrl must be an https URL')
        return {'metadataUrl': url}
    xml = metadata_xml if isinstance(metadata_xml, str) else ''
    if xml.strip():
        if len(xml) > 100_000:
            raise ValueError('metadataXml is too large')
        return {'metadataXml': xml}
    raise ValueError('Either metadataXml or metadataUrl is required')


def _scan_for_tenant(tenant_id, idp_name=None):
    kwargs = {
        'FilterExpression': 'tenantId = :t',
        'ExpressionAttributeValues': {':t': tenant_id},
    }
    if idp_name is not None:
        kwargs['FilterExpression'] = 'idpName = :n AND tenantId = :t'
        kwargs['ExpressionAttributeValues'][':n'] = idp_name
    items = []
    while True:
        response = _table().scan(**kwargs)
        items.extend(response.get('Items', []))
        last = response.get('LastEvaluatedKey')
        if not last:
            return items
        kwargs['ExclusiveStartKey'] = last


def _ensure_challenge(item):
    if item.get('verificationToken'):
        return item
    updated = dict(item)
    updated['verificationToken'] = secrets.token_urlsafe(32)
    # Record whether Cognito already has this provider before the status
    # field exists. Legacy rows created the provider and stored neither flag.
    if 'idpProvisioned' not in updated:
        updated['idpProvisioned'] = 'verificationStatus' not in updated
    if not is_verified(updated):
        updated['verificationStatus'] = PENDING
    _table().put_item(Item=updated)
    return updated


def _public_view(item):
    status = VERIFIED if is_verified(item) else PENDING
    view = {
        'emailDomain': item.get('emailDomain'),
        'tenantId': item.get('tenantId'),
        'idpName': item.get('idpName'),
        'displayName': item.get('displayName'),
        'createdAt': item.get('createdAt'),
        'createdBy': item.get('createdBy', ''),
        'verificationStatus': status,
        'idpProvisioned': idp_was_provisioned(item),
    }
    token = item.get('verificationToken')
    domain = item.get('emailDomain')
    if token and domain:
        view['dnsName'] = challenge_name(domain)
        view['dnsValue'] = challenge_value(token)
    if item.get('verifiedAt') is not None:
        view['verifiedAt'] = item['verifiedAt']
    return view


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
        resp = cognito.describe_user_pool_client(
            UserPoolId=USER_POOL_ID,
            ClientId=USER_POOL_CLIENT_ID
        )
        client_config = resp['UserPoolClient']

        cognito.update_user_pool_client(
            UserPoolId=USER_POOL_ID,
            ClientId=USER_POOL_CLIENT_ID,
            SupportedIdentityProviders=providers,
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


def _provision_idp(idp_name, email_domain, metadata):
    if metadata.get('metadataUrl'):
        provider_details = {'MetadataURL': metadata['metadataUrl']}
    elif metadata.get('metadataXml'):
        provider_details = {'MetadataFile': metadata['metadataXml']}
    else:
        raise ValueError('This domain has no SAML metadata. Remove it and add the provider again.')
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
    except ClientError as exc:
        code = exc.response.get('Error', {}).get('Code')
        if code != 'DuplicateProviderException':
            raise
    current_providers = _get_current_supported_providers()
    if idp_name not in current_providers:
        current_providers.append(idp_name)
        _update_supported_providers(current_providers)


def _challenge_payload(item, message):
    view = _public_view(item)
    acs_url, entity_id = _sp_details()
    view.update({
        'acsUrl': acs_url,
        'entityId': entity_id,
        'message': message,
    })
    return view


def create_idp(event, context):
    """
    POST /admin/saml/idp
    Body: { metadataXml?, metadataUrl?, displayName, emailDomain }

    Stores a pending domain claim. Cognito is not updated until verify_domain
    confirms the TXT record.
    """
    try:
        user, denied = _require_admin(event)
        if denied:
            return denied

        try:
            body = json.loads(event.get('body') or '{}')
        except json.JSONDecodeError:
            return _response(400, {"error": "Request body must be JSON"})

        display_name = body.get('displayName', '')
        display_name = display_name.strip() if isinstance(display_name, str) else ''
        if not display_name or len(display_name) > 100:
            return _response(400, {"error": "displayName is required"})

        try:
            email_domain = normalize_domain(body.get('emailDomain', ''))
            metadata = _metadata_fields(body.get('metadataUrl'), body.get('metadataXml'))
        except ValueError as exc:
            return _response(400, {"error": str(exc)})

        existing = _table().get_item(Key={'emailDomain': email_domain}).get('Item')
        # Verified domains and rows that already created a Cognito provider stay
        # put. An unverified claim that never provisioned a provider can be
        # updated by its tenant or replaced, so a pending name cannot be squatted.
        if existing and blocks_other_tenant(existing):
            return _response(409, {"error": f"Domain '{email_domain}' is already configured for SSO"})

        if existing and existing.get('tenantId') == user['tenantId']:
            item = dict(existing)
            item.pop('metadataUrl', None)
            item.pop('metadataXml', None)
            item.update(metadata)
            item['displayName'] = display_name
            item['verificationStatus'] = PENDING
            if not item.get('verificationToken'):
                item['verificationToken'] = secrets.token_urlsafe(32)
            _table().put_item(Item=item)
            status = 200
            message = (
                "Domain claim updated. Publish the TXT record, then verify. "
                "SSO stays off until verification succeeds."
            )
        else:
            item = {
                'emailDomain': email_domain,
                'tenantId': user['tenantId'],
                'idpName': _idp_name_for(email_domain),
                'displayName': display_name,
                'createdAt': int(time.time()),
                'createdBy': user.get('email', ''),
                'verificationStatus': PENDING,
                'verificationToken': secrets.token_urlsafe(32),
                'idpProvisioned': False,
            }
            item.update(metadata)
            _table().put_item(Item=item)
            status = 201
            message = (
                "Domain claimed. Publish the TXT record, then verify. "
                "SSO stays off until verification succeeds."
            )

        try:
            _log_audit(
                user['tenantId'], item['idpName'], 'saml_domain_claim_pending',
                f'Claimed {email_domain} for SAML. Verification is still pending.',
                user.get('email', ''), 'success', category='saml',
            )
        except Exception:
            pass

        return _response(status, _challenge_payload(item, message))

    except Exception as e:
        print(f"Error creating SAML IdP: {e}")
        return _response(500, {"error": "Could not save the SAML domain claim"})


def list_idps(event, context):
    """
    GET /admin/saml/idp
    Returns all SAML IdP configs for the tenant, including pending claims.
    """
    try:
        user, denied = _require_admin(event)
        if denied:
            return denied

        items = [_ensure_challenge(item) for item in _scan_for_tenant(user['tenantId'])]
        acs_url, entity_id = _sp_details()
        return _response(200, {
            "idps": [_public_view(item) for item in items],
            "acsUrl": acs_url,
            "entityId": entity_id,
        })

    except Exception as e:
        return _response(500, {"error": str(e)})


def verify_domain(event, context):
    """
    POST /admin/saml/idp/{name}/verify
    Enables the domain after the TXT challenge is visible in DNS.
    """
    try:
        user, denied = _require_admin(event)
        if denied:
            return denied

        idp_name = (event.get('pathParameters') or {}).get('name')
        if not idp_name:
            return _response(400, {"error": "IdP name is required"})

        matches = _scan_for_tenant(user['tenantId'], idp_name)
        if not matches:
            return _response(404, {"error": "SAML IdP not found or not owned by your tenant"})
        item = _ensure_challenge(matches[0])

        if is_verified(item) and idp_was_provisioned(item):
            return _response(200, _challenge_payload(item, "Domain is already verified."))

        expected = challenge_value(item['verificationToken'])
        dns_name = challenge_name(item['emailDomain'])
        try:
            records = lookup_txt_records(dns_name)
        except DNSLookupError:
            print(f"DNS lookup failed for {dns_name}")
            return _response(503, {
                "error": "DNS lookup failed. Try again in a minute.",
                "verificationStatus": PENDING,
                "dnsName": dns_name,
                "dnsValue": expected,
            })

        if not txt_matches(records, expected):
            return _response(400, {
                "error": "TXT record was not found. Publish it, wait for DNS, then verify again.",
                "verificationStatus": PENDING,
                "dnsName": dns_name,
                "dnsValue": expected,
            })

        if not idp_was_provisioned(item):
            try:
                _provision_idp(item['idpName'], item['emailDomain'], item)
            except ValueError as exc:
                return _response(400, {"error": str(exc)})
            except ClientError as exc:
                print(f"Error provisioning SAML IdP: {exc}")
                return _response(502, {"error": "Could not register the identity provider"})

        item['idpProvisioned'] = True
        item['verificationStatus'] = VERIFIED
        item['verifiedAt'] = int(time.time())
        _table().put_item(Item=item)

        try:
            _log_audit(
                user['tenantId'], item['idpName'], 'saml_domain_verified',
                f'Verified SAML domain {item["emailDomain"]}',
                user.get('email', ''), 'success', category='saml',
            )
        except Exception:
            pass

        return _response(200, _challenge_payload(
            item,
            "Domain verified. Users at this domain can sign in with SSO.",
        ))

    except Exception as e:
        print(f"Error verifying SAML domain: {e}")
        return _response(500, {"error": "Could not verify the domain"})


def delete_idp(event, context):
    """
    DELETE /admin/saml/idp/{name}
    Removes a SAML IdP from Cognito and the config table.
    """
    try:
        user, denied = _require_admin(event)
        if denied:
            return denied

        idp_name = event['pathParameters']['name']
        matches = _scan_for_tenant(user['tenantId'], idp_name)
        if not matches:
            return _response(404, {"error": "SAML IdP not found or not owned by your tenant"})

        config = matches[0]

        if idp_was_provisioned(config):
            try:
                cognito.delete_identity_provider(
                    UserPoolId=USER_POOL_ID,
                    ProviderName=idp_name
                )
            except ClientError as e:
                if e.response['Error']['Code'] != 'ResourceNotFoundException':
                    raise

            current_providers = _get_current_supported_providers()
            if idp_name in current_providers:
                current_providers.remove(idp_name)
                _update_supported_providers(current_providers)

        _table().delete_item(Key={'emailDomain': config['emailDomain']})

        try:
            _log_audit(
                user['tenantId'], idp_name, 'saml_idp_deleted',
                f'Deleted SAML IdP "{config.get("displayName", idp_name)}" for domain {config["emailDomain"]}',
                user.get('email', ''), 'success', category='saml',
            )
        except Exception:
            pass

        return _response(204, None)

    except Exception as e:
        print(f"Error deleting SAML IdP: {e}")
        return _response(500, {"error": str(e)})


def resolve_idp(event, context):
    """
    GET /saml/resolve-idp?email=user@domain.com
    Returns the IdP only when that domain has been verified.
    """
    try:
        params = event.get('queryStringParameters') or {}
        email = params.get('email', '')
        email = email.strip().lower() if isinstance(email, str) else ''

        if not email or '@' not in email:
            return _response(400, {"error": "Valid email parameter required"})

        try:
            domain = normalize_domain(email.split('@', 1)[1])
        except ValueError:
            return _response(200, {"ssoEnabled": False})

        config = _table().get_item(Key={'emailDomain': domain}).get('Item')
        if not is_verified(config):
            return _response(200, {"ssoEnabled": False})

        return _response(200, {
            "ssoEnabled": True,
            "idpName": config['idpName'],
            "displayName": config.get('displayName', config['idpName']),
        })

    except Exception as e:
        return _response(500, {"error": str(e)})
