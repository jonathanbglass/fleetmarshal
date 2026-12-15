import React from 'react';
import { FLEETMARSHAL_ACCOUNT_ID, MEMBER_ROLE_TEMPLATE_PATH } from '../onboarding/mba';

/**
 * Member-account StackSet instructions — required for scans that assume
 * FleetMarshal-SecurityRemediation in member accounts.
 */
export default function MemberStackSetGuide({ mbaAccountId }) {
    const connected = /^\d{12}$/.test(String(mbaAccountId || '')) ? mbaAccountId : '(your 12-digit MBA ID)';
    const templateHref = typeof window !== 'undefined'
        ? `${window.location.origin}${MEMBER_ROLE_TEMPLATE_PATH}`
        : MEMBER_ROLE_TEMPLATE_PATH;

    return (
        <div className="text-sm text-gray-700 space-y-3">
            <p>
                Deploy <code className="text-xs">FleetMarshal-Member-Roles</code> as a{' '}
                <strong>service-managed StackSet</strong> from the management account so every member
                (and future accounts) get <code className="text-xs">FleetMarshal-SecurityRemediation</code>.
                Without it, scans often show <strong>0 accounts</strong> or assume-role errors.
            </p>
            <ol className="list-decimal list-inside space-y-1.5 text-xs text-gray-600">
                <li>Sign in to the management account → CloudFormation → StackSets → Create StackSet.</li>
                <li>
                    Upload template:{' '}
                    <a href={MEMBER_ROLE_TEMPLATE_PATH} download className="text-indigo-600 underline font-medium">
                        fleetmarshal-member-role.yaml
                    </a>
                    {' '}({templateHref})
                </li>
                <li>Name: <code>FleetMarshal-Member-Roles</code></li>
                <li>
                    Parameters:{' '}
                    <code>ManagementAccountId</code> = <code>{FLEETMARSHAL_ACCOUNT_ID}</code> (FleetMarshal),{' '}
                    <code>ConnectedAccountId</code> = <code>{connected}</code> (this MBA)
                </li>
                <li>Permissions: <strong>Service-managed</strong>. Target: organization root. Region: us-east-1. Auto-deployment on.</li>
            </ol>
            <p className="text-xs text-gray-500">
                IAM roles are global — one region is enough. See{' '}
                <a href="/iam-setup" className="underline">IAM setup</a> if trusted access for StackSets is not enabled.
            </p>
        </div>
    );
}
