import json
import os
import uuid
import time
import boto3
from decimal import Decimal
from common.audit import log_action

dynamodb = boto3.resource('dynamodb')
# The function region. The SES domain identity is created in aws_region.
ses = boto3.client('ses')

invitations_table = dynamodb.Table(os.environ.get('INVITATIONS_TABLE', 'fleetmarshal-invitations-dev'))
users_table = dynamodb.Table(os.environ.get('USERS_TABLE', 'fleetmarshal-users-dev'))
tenants_table = dynamodb.Table(os.environ.get('TENANTS_TABLE', 'fleetmarshal-tenants-dev'))

SENDER_EMAIL = os.environ.get('SENDER_EMAIL', 'noreply@example.com')
APP_URL = os.environ.get('APP_URL', 'https://example.com')

CORS_HEADERS = {
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Credentials': True,
}

# Invitations expire after 7 days
INVITE_TTL_SECONDS = 7 * 24 * 60 * 60


def _get_caller(event):
    """Extract caller email and look up their profile."""
    claims = event['requestContext']['authorizer']['claims']
    email = claims.get('email')
    if not email:
        return None, None
    user_resp = users_table.get_item(Key={'email': email})
    return email, user_resp.get('Item')


def create_invitation(event, context):
    """
    POST /invitations
    Body: { "email": "invitee@example.com", "role": "Admin" | "Viewer" }
    Only Admins can create invitations.
    """
    try:
        caller_email, caller = _get_caller(event)
        if not caller:
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'User profile not found'})}

        if caller.get('role') != 'Admin':
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Only Admins can send invitations'})}

        body = json.loads(event.get('body') or '{}')
        invitee_email = body.get('email', '').strip().lower()
        role = body.get('role', 'Viewer')

        if not invitee_email:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Email is required'})}

        if role not in ('Admin', 'Viewer'):
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Role must be Admin or Viewer'})}

        tenant_id = caller['tenantId']

        # Check if user already exists in this tenant
        existing = users_table.get_item(Key={'email': invitee_email})
        if 'Item' in existing and existing['Item'].get('tenantId') == tenant_id:
            return {'statusCode': 409, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'User is already a member of this tenant'})}

        # Get tenant name for the email
        tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
        tenant = tenant_resp.get('Item', {})
        business_name = tenant.get('businessName', 'Your Organization')

        # Create invitation token
        token = str(uuid.uuid4())
        now = int(time.time())
        expires_at = now + INVITE_TTL_SECONDS

        invitations_table.put_item(Item={
            'token': token,
            'email': invitee_email,
            'tenantId': tenant_id,
            'role': role,
            'invitedBy': caller_email,
            'status': 'pending',
            'createdAt': now,
            'expiresAt': expires_at,
            'ttl': expires_at,  # DynamoDB TTL auto-cleanup
        })

        # Build invite link
        invite_link = f"{APP_URL}/accept-invite?token={token}"

        # Send email via SES
        try:
            ses.send_email(
                Source=f"FleetMarshal <{SENDER_EMAIL}>",
                Destination={'ToAddresses': [invitee_email]},
                Message={
                    'Subject': {
                        'Data': f"You've been invited to {business_name} on FleetMarshal",
                        'Charset': 'UTF-8'
                    },
                    'Body': {
                        'Html': {
                            'Data': _build_invite_email(business_name, caller_email, role, invite_link),
                            'Charset': 'UTF-8'
                        },
                        'Text': {
                            'Data': f"You've been invited to join {business_name} on FleetMarshal as a {role}.\n\nAccept your invitation: {invite_link}\n\nThis link expires in 7 days.",
                            'Charset': 'UTF-8'
                        }
                    }
                }
            )
            email_sent = True
        except Exception as e:
            print(f"SES send failed (sandbox?): {e}")
            email_sent = False

        try:
            log_action(tenant_id, None, 'invite_created',
                       f'Invited {invitee_email} as {role}',
                       caller_email, 'success', category='invitation')
        except Exception:
            pass

        return {
            'statusCode': 201,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'token': token,
                'email': invitee_email,
                'role': role,
                'inviteLink': invite_link,
                'emailSent': email_sent,
                'expiresAt': expires_at,
            })
        }

    except Exception as e:
        print(f"Error creating invitation: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}


def list_invitations(event, context):
    """
    GET /invitations
    Returns all invitations for the caller's tenant.
    """
    try:
        _, caller = _get_caller(event)
        if not caller:
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'User profile not found'})}

        tenant_id = caller['tenantId']

        # Query by tenantId GSI
        resp = invitations_table.query(
            IndexName='TenantIndex',
            KeyConditionExpression=boto3.dynamodb.conditions.Key('tenantId').eq(tenant_id)
        )

        items = resp.get('Items', [])
        now = int(time.time())

        # Convert Decimal and add computed fields
        result = []
        for item in items:
            inv = {k: int(v) if isinstance(v, Decimal) else v for k, v in item.items()}
            if inv['status'] == 'pending' and inv.get('expiresAt', 0) < now:
                inv['status'] = 'expired'
            result.append(inv)

        # Sort by createdAt desc
        result.sort(key=lambda x: x.get('createdAt', 0), reverse=True)

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps(result)
        }

    except Exception as e:
        print(f"Error listing invitations: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}


def accept_invitation(event, context):
    """
    POST /invitations/accept
    Body: { "token": "uuid" }
    Links the authenticated user to the invitation's tenant.
    """
    try:
        claims = event['requestContext']['authorizer']['claims']
        email = claims.get('email', '').lower()

        if not email:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Email claim not found'})}

        body = json.loads(event.get('body') or '{}')
        token = body.get('token', '').strip()

        if not token:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Token is required'})}

        # Look up invitation
        inv_resp = invitations_table.get_item(Key={'token': token})
        invitation = inv_resp.get('Item')

        if not invitation:
            return {'statusCode': 404, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Invitation not found'})}

        if invitation['status'] != 'pending':
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': f"Invitation is already {invitation['status']}"})}

        now = int(time.time())
        if invitation.get('expiresAt', 0) < now:
            return {'statusCode': 400, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Invitation has expired'})}

        # Email must match (case-insensitive)
        if invitation['email'] != email:
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'This invitation was sent to a different email address'})}

        tenant_id = invitation['tenantId']
        role = invitation['role']

        # Create or update user record to link to this tenant
        users_table.put_item(Item={
            'email': email,
            'tenantId': tenant_id,
            'role': role,
            'authProvider': 'invited',
            'createdAt': now,
        })

        # Mark invitation as accepted
        invitations_table.update_item(
            Key={'token': token},
            UpdateExpression='SET #s = :s, acceptedAt = :a',
            ExpressionAttributeNames={'#s': 'status'},
            ExpressionAttributeValues={':s': 'accepted', ':a': now}
        )

        # Get tenant info for response
        tenant_resp = tenants_table.get_item(Key={'tenantId': tenant_id})
        tenant = tenant_resp.get('Item', {})

        try:
            log_action(tenant_id, None, 'invite_accepted',
                       f'{email} accepted invitation as {role}',
                       email, 'success', category='invitation')
        except Exception:
            pass

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({
                'message': 'Invitation accepted',
                'tenantId': tenant_id,
                'businessName': tenant.get('businessName', 'Organization'),
                'role': role,
            })
        }

    except Exception as e:
        print(f"Error accepting invitation: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}


def delete_invitation(event, context):
    """
    DELETE /invitations/{token}
    Only Admins can delete/revoke invitations.
    """
    try:
        _, caller = _get_caller(event)
        if not caller or caller.get('role') != 'Admin':
            return {'statusCode': 403, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Only Admins can delete invitations'})}

        token = event['pathParameters']['token']

        # Verify invitation belongs to caller's tenant
        inv_resp = invitations_table.get_item(Key={'token': token})
        invitation = inv_resp.get('Item')

        if not invitation or invitation['tenantId'] != caller['tenantId']:
            return {'statusCode': 404, 'headers': CORS_HEADERS,
                    'body': json.dumps({'error': 'Invitation not found'})}

        invitations_table.delete_item(Key={'token': token})

        try:
            log_action(caller['tenantId'], None, 'invite_revoked',
                       f'Revoked invitation for {invitation.get("email", "unknown")}',
                       _get_caller(event)[0], 'success', category='invitation')
        except Exception:
            pass

        return {
            'statusCode': 200,
            'headers': CORS_HEADERS,
            'body': json.dumps({'message': 'Invitation deleted'})
        }

    except Exception as e:
        print(f"Error deleting invitation: {e}")
        return {'statusCode': 500, 'headers': CORS_HEADERS,
                'body': json.dumps({'error': str(e)})}


def _build_invite_email(business_name, inviter_email, role, invite_link):
    """Build an HTML email for the invitation."""
    return f"""
    <!DOCTYPE html>
    <html>
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
    </head>
    <body style="margin:0;padding:0;background-color:#f4f5f7;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
        <table width="100%" cellpadding="0" cellspacing="0" style="background-color:#f4f5f7;padding:40px 0;">
            <tr><td align="center">
                <table width="560" cellpadding="0" cellspacing="0" style="background:#fff;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,0.08);overflow:hidden;">
                    <tr>
                        <td style="background:linear-gradient(135deg,#4f46e5,#6366f1);padding:32px 40px;">
                            <h1 style="margin:0;color:#fff;font-size:22px;font-weight:700;">FleetMarshal</h1>
                        </td>
                    </tr>
                    <tr>
                        <td style="padding:32px 40px;">
                            <h2 style="margin:0 0 16px;color:#1a1a2e;font-size:20px;">You've been invited!</h2>
                            <p style="color:#4a4a68;font-size:15px;line-height:1.6;margin:0 0 8px;">
                                <strong>{inviter_email}</strong> has invited you to join
                                <strong>{business_name}</strong> on FleetMarshal as a <strong>{role}</strong>.
                            </p>
                            <p style="color:#4a4a68;font-size:15px;line-height:1.6;margin:0 0 24px;">
                                FleetMarshal helps security teams monitor AWS compliance across multi-account organizations.
                            </p>
                            <table cellpadding="0" cellspacing="0" style="margin:0 auto;">
                                <tr><td>
                                    <a href="{invite_link}"
                                       style="display:inline-block;background:#4f46e5;color:#fff;text-decoration:none;
                                              padding:12px 32px;border-radius:6px;font-size:15px;font-weight:600;">
                                        Accept Invitation
                                    </a>
                                </td></tr>
                            </table>
                            <p style="color:#8888a0;font-size:13px;margin:24px 0 0;text-align:center;">
                                This invitation expires in 7 days.
                            </p>
                        </td>
                    </tr>
                    <tr>
                        <td style="padding:20px 40px;background:#f9fafb;border-top:1px solid #e5e7eb;">
                            <p style="color:#9ca3af;font-size:12px;margin:0;text-align:center;">
                                FleetMarshal · AWS Security Compliance
                            </p>
                        </td>
                    </tr>
                </table>
            </td></tr>
        </table>
    </body>
    </html>
    """
