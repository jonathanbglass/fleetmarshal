import json
import os
import re
import uuid
import urllib.parse
import boto3
import time
from botocore.exceptions import ClientError
from common.audit import log_action as _log_audit_action
from common.http_cache import cacheable_json

dynamodb = boto3.resource('dynamodb')
ses = boto3.client('ses')
users_table = dynamodb.Table(os.environ['USERS_TABLE'])
tenants_table = dynamodb.Table(os.environ['TENANTS_TABLE'])
invitations_table = dynamodb.Table(os.environ.get('INVITATIONS_TABLE', 'fleetmarshal-invitations-dev'))
ADMIN_NOTIFICATION_EMAIL = os.environ.get('ADMIN_NOTIFICATION_EMAIL', '').strip()
SENDER_EMAIL = os.environ.get('SENDER_EMAIL', 'noreply@example.com')


def _notify_new_signup(email, auth_provider, signup_type, tenant_id, role='Admin'):
    """Send a notification email to the platform admin when a new user signs up."""
    if not ADMIN_NOTIFICATION_EMAIL:
        return
    try:
        subject = f"🚀 New FleetMarshal Sign-Up: {email}"
        body_html = f"""
        <html>
        <body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
            <div style="background: #e8f5e9; border-left: 4px solid #4caf50; padding: 16px; margin-bottom: 16px;">
                <h2 style="color: #2e7d32; margin: 0 0 8px 0;">New User Sign-Up</h2>
                <p style="color: #2e7d32; margin: 0;">A new user has registered on FleetMarshal.</p>
            </div>
            <table style="width: 100%; border-collapse: collapse;">
                <tr><td style="padding: 8px; font-weight: bold;">Email</td><td style="padding: 8px;">{email}</td></tr>
                <tr><td style="padding: 8px; font-weight: bold;">Auth</td><td style="padding: 8px;">{auth_provider}</td></tr>
                <tr><td style="padding: 8px; font-weight: bold;">Type</td><td style="padding: 8px;">{signup_type}</td></tr>
                <tr><td style="padding: 8px; font-weight: bold;">Tenant</td><td style="padding: 8px;">{tenant_id}</td></tr>
                <tr><td style="padding: 8px; font-weight: bold;">Role</td><td style="padding: 8px;">{role}</td></tr>
            </table>
            <hr style="border: none; border-top: 1px solid #eee; margin: 24px 0;"/>
            <p style="color: #999; font-size: 12px;">Automated notification from FleetMarshal.</p>
        </body>
        </html>
        """
        ses.send_email(
            Source=SENDER_EMAIL,
            Destination={'ToAddresses': [ADMIN_NOTIFICATION_EMAIL]},
            Message={
                'Subject': {'Data': subject},
                'Body': {
                    'Text': {'Data': f'New sign-up: {email} ({auth_provider}, {signup_type}, tenant: {tenant_id})'},
                    'Html': {'Data': body_html}
                }
            }
        )
        print(f"Sign-up notification sent to {ADMIN_NOTIFICATION_EMAIL}")
    except Exception as e:
        print(f"Failed to send sign-up notification: {e}")
        # Non-fatal — don't block the sign-up flow

def _check_pending_invitation(email):
    """Check if there's a pending invitation for this email."""
    try:
        from boto3.dynamodb.conditions import Key, Attr
        # Scan for pending invitations matching this email
        # (small table, TTL cleans up expired ones)
        resp = invitations_table.scan(
            FilterExpression=Attr('email').eq(email) & Attr('status').eq('pending')
        )
        items = resp.get('Items', [])
        if items:
            # Use the most recent one
            items.sort(key=lambda x: x.get('createdAt', 0), reverse=True)
            inv = items[0]
            # Check expiry
            if inv.get('expiresAt', 0) > int(time.time()):
                return inv
        return None
    except Exception as e:
        print(f"Error checking invitations: {e}")
        return None

def create_user_trigger(event, context):
    """
    Cognito Post Confirmation Trigger.
    If a pending invitation exists, joins that tenant.
    Otherwise, creates a new Tenant for the user.
    Handles both email/password and federated (Google, etc.) sign-ups.
    """
    print(json.dumps(event))
    
    try:
        trigger_source = event.get('triggerSource', '')
        user_attributes = event['request']['userAttributes']
        email = user_attributes.get('email')
        
        if not email:
            print("No email found in user attributes")
            return event

        email = email.lower()
        print(f"PostConfirmation trigger: source={trigger_source}, email={email}")

        # Check if user already exists (idempotency)
        existing = users_table.get_item(Key={'email': email})
        if 'Item' in existing:
            print(f"User {email} already exists — skipping tenant creation")
            return event

        timestamp = int(time.time())
        username = event.get('userName', '')
        saml_idp_name = None

        # Detect auth provider from Cognito userName format
        if 'Google' in username:
            auth_provider = 'google'
        elif username.startswith('saml_') or username.startswith('SAML_'):
            auth_provider = 'saml'
            # userName format: "saml_ProviderName_uniqueId" or "SAML-domain-com_uniqueId"
            parts = username.split('_', 2)
            if len(parts) >= 2:
                saml_idp_name = parts[1]
        else:
            auth_provider = 'cognito'

        # Check for pending invitation
        invitation = _check_pending_invitation(email)

        if invitation:
            tenant_id = invitation['tenantId']
            role = invitation.get('role', 'Viewer')
            print(f"Found pending invitation for {email} — joining tenant {tenant_id} as {role}")

            # Create user in the inviter's tenant
            users_table.put_item(
                Item={
                    'email': email,
                    'tenantId': tenant_id,
                    'role': role,
                    'authProvider': auth_provider,
                    'createdAt': timestamp
                }
            )

            # Mark invitation as accepted
            invitations_table.update_item(
                Key={'token': invitation['token']},
                UpdateExpression='SET #s = :s, acceptedAt = :a',
                ExpressionAttributeNames={'#s': 'status'},
                ExpressionAttributeValues={':s': 'accepted', ':a': timestamp}
            )

            print(f"User {email} joined tenant {tenant_id} via invitation")

            _notify_new_signup(email, auth_provider, 'invitation', tenant_id, role)

        elif auth_provider == 'saml':
            # SAML federated user — auto-join via domain→tenant mapping
            email_domain = email.split('@')[1] if '@' in email else None
            tenant_id = None

            if email_domain:
                saml_config_table = dynamodb.Table(os.environ.get('SAML_CONFIG_TABLE', 'fleetmarshal-saml-config-dev'))
                try:
                    config = saml_config_table.get_item(Key={'emailDomain': email_domain})
                    if 'Item' in config:
                        tenant_id = config['Item']['tenantId']
                except Exception as e:
                    print(f"Error looking up SAML config: {e}")

            if not tenant_id and saml_idp_name:
                # Fallback: scan by idpName
                saml_config_table = dynamodb.Table(os.environ.get('SAML_CONFIG_TABLE', 'fleetmarshal-saml-config-dev'))
                try:
                    resp = saml_config_table.scan(
                        FilterExpression='idpName = :n',
                        ExpressionAttributeValues={':n': saml_idp_name}
                    )
                    items = resp.get('Items', [])
                    if items:
                        tenant_id = items[0]['tenantId']
                except Exception as e:
                    print(f"Error scanning SAML config by idpName: {e}")

            if tenant_id:
                users_table.put_item(
                    Item={
                        'email': email,
                        'tenantId': tenant_id,
                        'role': 'Viewer',
                        'authProvider': 'saml',
                        'samlIdpName': saml_idp_name or 'unknown',
                        'createdAt': timestamp
                    }
                )
                print(f"SAML JIT: user {email} auto-joined tenant {tenant_id} via {saml_idp_name}")
                _notify_new_signup(email, 'saml', 'saml-sso', tenant_id, 'Viewer')
            else:
                print(f"SAML user {email} — no matching tenant config found, skipping")
                return event

        elif auth_provider == 'google':
            # Google federated sign-in — require invitation
            print(f"Google user {email} has no invitation — skipping tenant creation")
            return event

        else:
            # Email/password sign-up — create a new tenant (self-service)
            tenant_id = str(uuid.uuid4())
            business_name = "My Organization"

            tenants_table.put_item(
                Item={
                    'tenantId': tenant_id,
                    'businessName': business_name,
                    'tier': 'free_trial',
                    'maxAccounts': 10,
                    'maxOrganizations': 1,
                    'createdAt': timestamp,
                    'trialEndsAt': int(time.time()) + (30 * 86400),
                }
            )

            users_table.put_item(
                Item={
                    'email': email,
                    'tenantId': tenant_id,
                    'role': 'Admin',
                    'authProvider': auth_provider,
                    'createdAt': timestamp
                }
            )
            
            print(f"Created new tenant {tenant_id} for user {email}")

            _notify_new_signup(email, auth_provider, 'self-service', tenant_id)

    except Exception as e:
        print(f"Error in post confirmation trigger: {str(e)}")
        raise e

    return event

def get_profile(event, context):
    """
    Returns the current user's profile including Tenant info.
    """
    try:
        # Claims are in requestContext.authorizer.claims
        # Note: Depending on Authorizer config, it might be in 'claims' direct property
        claims = event['requestContext']['authorizer']['claims']
        email = claims.get('email')

        if not email:
             return {
                'statusCode': 400,
                'headers': {'Access-Control-Allow-Origin': '*'},
                'body': json.dumps({'error': 'Email claim not found'})
            }

        # Fetch User mapping
        user_resp = users_table.get_item(Key={'email': email})
        user = user_resp.get('Item')

        if not user:
             # Fallback: If user exists in Cognito but not in DB (e.g. legacy or error), 
             # we might want to lazy-create or return error. 
             # For now, return 404 or empty profile.
             return {
                'statusCode': 404,
                'headers': {'Access-Control-Allow-Origin': '*'},
                'body': json.dumps({'error': 'User profile not found'})
            }

        tenant_id = user['tenantId']
        
        # Fetch Tenant Business Name
        tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
        tenant = tenant_resp.get('Item')
        business_name = tenant.get('businessName') if tenant else "Unknown Organization"

        trial_ends_at = tenant.get('trialEndsAt', 0) if tenant else 0
        now = int(time.time())
        trial_days = max(0, (int(trial_ends_at) - now) // 86400) if trial_ends_at else 0

        profile = {
            'email': user['email'],
            'role': user['role'],
            'tenantId': tenant_id,
            'businessName': business_name,
            'tier': tenant.get('tier', 'free_trial') if tenant else 'free_trial',
            'maxAccounts': int(tenant.get('maxAccounts', 10)) if tenant else 10,
            'trialEndsAt': int(trial_ends_at) if trial_ends_at else None,
            'trialDaysRemaining': trial_days,
            'hasSubscription': bool(tenant.get('stripeSubscriptionId')) if tenant else False,
            'notificationsEnabled': bool(tenant.get('notificationsEnabled', False)) if tenant else False,
            'mbaAccountId': tenant.get('mbaAccountId') or '',
            'ssoStatus': tenant.get('ssoStatus'),
            'loggingStatus': tenant.get('loggingStatus'),
            'loggingRoleArn': tenant.get('loggingRoleArn') or '',
            'onboardingCompleted': bool(tenant.get('onboardingCompleted', False)) if tenant else False,
        }

        return cacheable_json(event, profile)

    except Exception as e:
        print(e)
        return {
            'statusCode': 500,
            'headers': {'Access-Control-Allow-Origin': '*'},
            'body': json.dumps({'error': str(e)})
        }


def profile_http(event, context):
    """
    Shared HTTP entry for GET /profile and POST /auth/session.

    Sharing one Lambda avoids an extra Function + LogGroup in the root
    CloudFormation stack (currently near the 500-resource limit).
    """
    method = (event.get('httpMethod') or '').upper()
    path = event.get('path') or ''
    resource = event.get('resource') or ''
    if method == 'POST' and ('auth/session' in path or 'auth/session' in resource):
        return log_auth_session(event, context)
    return get_profile(event, context)


def log_auth_session(event, context):
    """
    Record login/logout in the tenant audit trail.

    Body: {"action": "login"|"logout", "details"?: object|string}
    Called by the SPA after Cognito sign-in and before sign-out while the
    ID token is still valid. Users without a profile (e.g. pending invite)
    are skipped so auth UX is not blocked.
    """
    headers = {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Credentials': True,
    }
    try:
        body = json.loads(event.get('body') or '{}')
        action = (body.get('action') or '').lower().strip()
        if action not in ('login', 'logout'):
            return {
                'statusCode': 400,
                'headers': headers,
                'body': json.dumps({'error': 'action must be login or logout'}),
            }

        claims = event.get('requestContext', {}).get('authorizer', {}).get('claims', {})
        email = (claims.get('email') or '').lower()
        if not email:
            return {
                'statusCode': 401,
                'headers': headers,
                'body': json.dumps({'error': 'Unauthorized'}),
            }

        user_resp = users_table.get_item(Key={'email': email})
        user = user_resp.get('Item')
        if not user or not user.get('tenantId'):
            return {
                'statusCode': 200,
                'headers': headers,
                'body': json.dumps({'message': 'skipped', 'reason': 'no_profile'}),
            }

        details = body.get('details')
        if details is None:
            details = {'source': body.get('source', 'web')}

        try:
            _log_audit_action(
                user['tenantId'],
                None,
                action,
                details,
                email,
                'success',
                category='auth',
            )
        except Exception as e:
            print(f"[AUDIT] Failed to log {action}: {e}")
            return {
                'statusCode': 500,
                'headers': headers,
                'body': json.dumps({'error': 'Failed to write audit entry'}),
            }

        return {
            'statusCode': 200,
            'headers': headers,
            'body': json.dumps({'message': 'ok', 'action': action}),
        }
    except Exception as e:
        print(f"Error in log_auth_session: {e}")
        return {
            'statusCode': 500,
            'headers': headers,
            'body': json.dumps({'error': str(e)}),
        }


CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}


def _get_caller(event):
    """Extract caller email and look up their profile."""
    claims = event['requestContext']['authorizer']['claims']
    email = claims.get('email', '').lower()
    if not email:
        return None, None
    user_resp = users_table.get_item(Key={'email': email})
    return email, user_resp.get('Item')


def update_tenant(event, context):
    """
    PUT /tenant
    Body: businessName, notificationsEnabled, mbaAccountId, ssoStatus,
          loggingStatus, loggingRoleArn, onboardingCompleted
    Only Admins can update tenant settings.
    """
    try:
        caller_email, caller = _get_caller(event)
        if not caller:
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'User profile not found'})}

        if caller.get('role') != 'Admin':
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Only Admins can update organization settings'})}

        body = json.loads(event.get('body') or '{}')
        business_name = body.get('businessName', '').strip() if 'businessName' in body else None
        notifications_enabled = body.get('notificationsEnabled')
        mba_account_id = body.get('mbaAccountId') if 'mbaAccountId' in body else None
        sso_status = body.get('ssoStatus') if 'ssoStatus' in body else None
        logging_status = body.get('loggingStatus') if 'loggingStatus' in body else None
        logging_role_arn = body.get('loggingRoleArn') if 'loggingRoleArn' in body else None
        onboarding_completed = body.get('onboardingCompleted') if 'onboardingCompleted' in body else None

        if business_name is not None and not business_name:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Business name is required'})}

        if business_name and len(business_name) > 100:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Business name must be 100 characters or less'})}

        if mba_account_id is not None:
            mba_account_id = str(mba_account_id).strip()
            if mba_account_id and not re.fullmatch(r'\d{12}', mba_account_id):
                return {'statusCode': 400, 'headers': CORS_HEADERS,
                        'body': json.dumps({'error': 'mbaAccountId must be a 12-digit AWS account ID'})}

        allowed_sso = ('skipped', 'pending')
        if sso_status is not None and sso_status not in allowed_sso:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'ssoStatus must be skipped or pending'})}

        allowed_logging = ('skipped', 'pending')
        if logging_status is not None and logging_status not in allowed_logging:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'loggingStatus must be skipped or pending'})}

        if logging_role_arn is not None:
            logging_role_arn = str(logging_role_arn).strip()
            if logging_role_arn and (
                not logging_role_arn.startswith('arn:aws:iam::') or len(logging_role_arn) > 2048
            ):
                return {'statusCode': 400, 'headers': CORS_HEADERS,
                        'body': json.dumps({'error': 'loggingRoleArn must be an IAM role ARN'})}

        tenant_id = caller['tenantId']

        update_expr_parts = []
        expr_values = {}

        if business_name is not None:
            update_expr_parts.append('businessName = :bn')
            expr_values[':bn'] = business_name
        if notifications_enabled is not None:
            update_expr_parts.append('notificationsEnabled = :ne')
            expr_values[':ne'] = bool(notifications_enabled)
        if mba_account_id is not None:
            update_expr_parts.append('mbaAccountId = :mba')
            expr_values[':mba'] = mba_account_id
        if sso_status is not None:
            update_expr_parts.append('ssoStatus = :sso')
            expr_values[':sso'] = sso_status
        if logging_status is not None:
            update_expr_parts.append('loggingStatus = :ls')
            expr_values[':ls'] = logging_status
        if logging_role_arn is not None:
            update_expr_parts.append('loggingRoleArn = :lr')
            expr_values[':lr'] = logging_role_arn
        if onboarding_completed is not None:
            update_expr_parts.append('onboardingCompleted = :oc')
            expr_values[':oc'] = bool(onboarding_completed)

        if not update_expr_parts:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'No fields to update'})}

        tenants_table.update_item(
            Key={'tenantId': tenant_id},
            UpdateExpression='SET ' + ', '.join(update_expr_parts),
            ExpressionAttributeValues=expr_values
        )

        try:
            if business_name:
                _log_audit_action(tenant_id, None, 'org_renamed',
                                  f'Organization renamed to "{business_name}"',
                                  caller_email, 'success', category='tenant')
            if notifications_enabled is not None:
                state = 'enabled' if notifications_enabled else 'disabled'
                _log_audit_action(tenant_id, None, 'notifications_toggled',
                                  f'Compliance alert emails {state}',
                                  caller_email, 'success', category='tenant')
        except Exception:
            pass

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'message': 'Organization updated',
                'businessName': business_name,
                'mbaAccountId': mba_account_id,
                'ssoStatus': sso_status,
                'loggingStatus': logging_status,
                'loggingRoleArn': logging_role_arn,
                'onboardingCompleted': bool(onboarding_completed) if onboarding_completed is not None else None,
            })
        }

    except Exception as e:
        print(f"Error updating tenant: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}


def list_tenant_members(event, context):
    """
    GET /tenant/members
    Returns all users in the caller's tenant.
    """
    try:
        _, caller = _get_caller(event)
        if not caller:
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'User profile not found'})}

        if caller.get('role') != 'Admin':
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Only Admins can view team members'})}

        tenant_id = caller['tenantId']

        # Scan users table for this tenant
        from boto3.dynamodb.conditions import Attr
        from decimal import Decimal
        resp = users_table.scan(
            FilterExpression=Attr('tenantId').eq(tenant_id)
        )
        items = resp.get('Items', [])

        members = []
        for item in items:
            members.append({
                'email': item['email'],
                'role': item.get('role', 'Viewer'),
                'createdAt': int(item['createdAt']) if isinstance(item.get('createdAt'), Decimal) else item.get('createdAt'),
            })

        members.sort(key=lambda x: x.get('createdAt') or 0)

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps(members)
        }

    except Exception as e:
        print(f"Error listing members: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}


VALID_ROLES = ('Admin', 'Viewer', 'ReadOnly')


def update_member_role(event, context):
    """
    PUT /tenant/members/{email}
    Body: { "role": "Admin" | "Viewer" | "ReadOnly" }
    Only Admins can change roles. Cannot demote yourself.
    """
    try:
        caller_email, caller = _get_caller(event)
        if not caller or caller.get('role') != 'Admin':
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Only Admins can change roles'})}

        target_email = urllib.parse.unquote(event['pathParameters']['email']).lower()
        body = json.loads(event.get('body') or '{}')
        new_role = body.get('role', '').strip()

        if new_role not in VALID_ROLES:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': f'Role must be one of: {", ".join(VALID_ROLES)}'})}

        if target_email == caller_email:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'You cannot change your own role'})}

        # Verify target is in same tenant
        target_resp = users_table.get_item(Key={'email': target_email})
        target = target_resp.get('Item')
        if not target or target.get('tenantId') != caller['tenantId']:
            return {'statusCode': 404, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'User not found in your organization'})}

        users_table.update_item(
            Key={'email': target_email},
            UpdateExpression='SET #r = :r',
            ExpressionAttributeNames={'#r': 'role'},
            ExpressionAttributeValues={':r': new_role}
        )

        try:
            _log_audit_action(caller['tenantId'], None, 'role_changed',
                              f'Changed {target_email} role to {new_role}',
                              caller_email, 'success', category='member')
        except Exception:
            pass

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({'message': f'Role updated to {new_role}', 'email': target_email, 'role': new_role})
        }

    except Exception as e:
        print(f"Error updating member role: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}


def remove_member(event, context):
    """
    DELETE /tenant/members/{email}
    Only Admins can remove members. Cannot remove yourself.
    Removes user from both DynamoDB and Cognito.
    """
    try:
        caller_email, caller = _get_caller(event)
        if not caller or caller.get('role') != 'Admin':
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Only Admins can remove members'})}

        target_email = urllib.parse.unquote(event['pathParameters']['email']).lower()

        if target_email == caller_email:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'You cannot remove yourself'})}

        # Verify target is in same tenant
        target_resp = users_table.get_item(Key={'email': target_email})
        target = target_resp.get('Item')
        if not target or target.get('tenantId') != caller['tenantId']:
            return {'statusCode': 404, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'User not found in your organization'})}

        # Delete from DynamoDB
        users_table.delete_item(Key={'email': target_email})

        # Delete from Cognito
        cognito_deleted = False
        try:
            cognito = boto3.client('cognito-idp')
            user_pool_id = os.environ.get('USER_POOL_ID')
            if user_pool_id:
                # Find the Cognito user by email
                resp = cognito.list_users(
                    UserPoolId=user_pool_id,
                    Filter=f'email = "{target_email}"',
                    Limit=1,
                )
                cognito_users = resp.get('Users', [])
                for cu in cognito_users:
                    cognito.admin_delete_user(
                        UserPoolId=user_pool_id,
                        Username=cu['Username'],
                    )
                    cognito_deleted = True
                    print(f"Deleted Cognito user {cu['Username']} ({target_email})")
        except Exception as e:
            print(f"Warning: Failed to delete Cognito user for {target_email}: {e}")

        try:
            _log_audit_action(caller['tenantId'], None, 'member_removed',
                              f'Removed {target_email} from organization (cognito={cognito_deleted})',
                              caller_email, 'success', category='member')
        except Exception:
            pass

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'message': f'Removed {target_email} from organization',
                'cognitoDeleted': cognito_deleted,
            })
        }

    except Exception as e:
        print(f"Error removing member: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}
