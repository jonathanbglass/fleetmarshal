/** Shared MBA onboarding helpers — used by Onboarding and Connections. */

// Set these at build time. 000000000000 and example.com are placeholders.
export const FLEETMARSHAL_ACCOUNT_ID = import.meta.env.VITE_FLEETMARSHAL_ACCOUNT_ID || '000000000000';
export const MGMT_ROLE_TEMPLATE_URL = import.meta.env.VITE_MGMT_ROLE_TEMPLATE_URL
    || 'https://example.com/cf/fleetmarshal-mgmt-role.yaml';
export const MEMBER_ROLE_TEMPLATE_PATH = '/templates/fleetmarshal-member-role.yaml';

export function isAwsAccountId(value) {
    return /^\d{12}$/.test(String(value || '').trim());
}

export function accountIdFromRoleArn(arn) {
    const match = String(arn || '').match(/^arn:aws:iam::(\d{12}):role\//);
    return match ? match[1] : '';
}

export function mgmtRoleQuickCreateUrl(externalId, enableAdoption = true) {
    return (
        'https://console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/quickcreate'
        + `?templateURL=${encodeURIComponent(MGMT_ROLE_TEMPLATE_URL)}`
        + '&stackName=FleetMarshal-MgmtRole'
        + `&param_FleetMarshalAccountId=${FLEETMARSHAL_ACCOUNT_ID}`
        + `&param_ExternalId=${encodeURIComponent(externalId)}`
        + `&param_EnableAdoption=${enableAdoption ? 'true' : 'false'}`
    );
}

export function mgmtTrustPolicy(externalId) {
    return {
        Version: '2012-10-17',
        Statement: [{
            Effect: 'Allow',
            Principal: { AWS: `arn:aws:iam::${FLEETMARSHAL_ACCOUNT_ID}:root` },
            Action: 'sts:AssumeRole',
            Condition: { StringEquals: { 'sts:ExternalId': externalId } },
        }],
    };
}

export function loggingTrustPolicy(externalId) {
    return mgmtTrustPolicy(externalId);
}

export function loggingPermissionSketch(tenantId) {
    const tenantGroup = `/fleetmarshal/tenants/${tenantId || '{tenantId}'}`;
    return {
        Version: '2012-10-17',
        Statement: [
            {
                Sid: 'WriteThisTenantOnly',
                Effect: 'Allow',
                Action: ['logs:CreateLogStream', 'logs:PutLogEvents'],
                Resource: `arn:aws:logs:us-east-1:*:log-group:${tenantGroup}:*`,
            },
            {
                Sid: 'OrSubscribeThisTenantGroup',
                Effect: 'Allow',
                Action: ['logs:PutSubscriptionFilter', 'logs:DescribeLogGroups'],
                Resource: `arn:aws:logs:us-east-1:*:log-group:${tenantGroup}:*`,
            },
            {
                Sid: 'NeverPlatformLambdaLogs',
                Effect: 'Deny',
                Action: 'logs:*',
                Resource: 'arn:aws:logs:*:*:log-group:/aws/lambda/fleetmarshal-*',
            },
        ],
    };
}

export function countOrgAccounts(nodes) {
    let count = 0;
    for (const node of nodes || []) {
        if (node.type === 'ACCOUNT') count += 1;
        count += countOrgAccounts(node.children);
    }
    return count;
}
