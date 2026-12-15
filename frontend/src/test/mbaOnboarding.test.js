import { describe, it, expect } from 'vitest';
import {
    isAwsAccountId,
    accountIdFromRoleArn,
    countOrgAccounts,
    mgmtRoleQuickCreateUrl,
    loggingPermissionSketch,
    FLEETMARSHAL_ACCOUNT_ID,
} from '../onboarding/mba';

describe('MBA onboarding helpers', () => {
    it('accepts 12-digit account IDs only', () => {
        expect(isAwsAccountId('123456789012')).toBe(true);
        expect(isAwsAccountId('123')).toBe(false);
        expect(isAwsAccountId('39907854041a')).toBe(false);
    });

    it('parses the account id from a role ARN', () => {
        expect(accountIdFromRoleArn('arn:aws:iam::123456789012:role/FleetMarshalRole'))
            .toBe('123456789012');
        expect(accountIdFromRoleArn('not-an-arn')).toBe('');
    });

    it('counts ACCOUNT nodes in an org tree', () => {
        const tree = [{
            type: 'ROOT',
            children: [
                { type: 'ACCOUNT', id: '1' },
                { type: 'OU', children: [{ type: 'ACCOUNT', id: '2' }] },
            ],
        }];
        expect(countOrgAccounts(tree)).toBe(2);
    });

    it('embeds External ID and EnableAdoption on the mgmt-role quick-create URL', () => {
        const url = mgmtRoleQuickCreateUrl('ext-1', true);
        expect(url).toContain('FleetMarshal-MgmtRole');
        expect(url).toContain('param_ExternalId=ext-1');
        expect(url).toContain('param_EnableAdoption=true');
        expect(url).toContain(FLEETMARSHAL_ACCOUNT_ID);
    });

    it('sketches a tenant-scoped logging policy that denies platform Lambda logs', () => {
        const policy = loggingPermissionSketch('t-abc');
        const deny = policy.Statement.find((s) => s.Sid === 'NeverPlatformLambdaLogs');
        expect(deny.Effect).toBe('Deny');
        expect(deny.Resource).toContain('/aws/lambda/fleetmarshal-*');
        const allow = policy.Statement.find((s) => s.Sid === 'WriteThisTenantOnly');
        expect(allow.Resource).toContain('/fleetmarshal/tenants/t-abc');
    });
});
