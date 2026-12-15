import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { FLEETMARSHAL_ACCOUNT_ID } from '../onboarding/mba';

const IamSetup = () => {
    const [copied, setCopied] = useState(false);

    // Using a placeholder for the account ID and external ID in the documentation example
    const trustPolicy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {
                    "AWS": "arn:aws:iam::YOUR_FLEETMARSHAL_ACCOUNT_ID:root"
                },
                "Action": "sts:AssumeRole",
                "Condition": {
                    "StringEquals": {
                        "sts:ExternalId": "GENERATED_EXTERNAL_ID"
                    }
                }
            }
        ]
    };

    const permissionsPolicy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "organizations:DescribeOrganization",
                    "organizations:ListAccounts",
                    "organizations:ListRoots",
                    "organizations:ListPolicies",
                    "organizations:ListPoliciesForTarget",
                    "organizations:DescribePolicy",
                    "organizations:AttachPolicy",
                    "controltower:ListEnabledControls",
                    "controltower:EnableControl"
                ],
                "Resource": "*"
            }
        ]
    };

    const handleCopy = (text, setCopiedFn) => {
        navigator.clipboard.writeText(JSON.stringify(text, null, 2));
        setCopiedFn(true);
        setTimeout(() => setCopiedFn(false), 2000);
    };

    const [trustCopied, setTrustCopied] = useState(false);
    const [permCopied, setPermCopied] = useState(false);

    return (
        <div className="container mx-auto p-4 max-w-4xl">
            <div className="mb-6">
                <Link to="/" className="text-indigo-600 hover:text-indigo-900 mb-4 inline-block">&larr; Back to Home</Link>
                <h1 className="text-3xl font-bold text-gray-900">FleetMarshal IAM Setup Guide</h1>
            </div>

            <div className="bg-white shadow sm:rounded-lg p-8">
                <p className="mb-6 text-gray-700">
                    To allow FleetMarshal to scan and remediate issues in your AWS Organization, you must create an IAM Role in the target account (or the Organization Management Account).
                </p>

                <div className="mb-8">
                    <h2 className="text-xl font-bold text-gray-900 mb-3">Security Best Practice: External ID</h2>
                    <p className="text-gray-700 bg-yellow-50 p-4 rounded-md border-l-4 border-yellow-400">
                        FleetMarshal generates a unique <strong>External ID</strong> for each connection. You <strong>MUST</strong> include this ID in your IAM Role's Trust Policy. This prevents "Confused Deputy" attacks by ensuring that only this specific FleetMarshal installation can assume the role.
                    </p>
                </div>

                <div className="mb-8">
                    <h2 className="text-xl font-bold text-gray-900 mb-4">Step 1: Create the IAM Role</h2>
                    <ol className="list-decimal list-inside space-y-2 text-gray-700 ml-4">
                        <li>Log in to the AWS Console of the account you wish to connect.</li>
                        <li>Navigate to <strong>IAM</strong> &gt; <strong>Roles</strong> &gt; <strong>Create role</strong>.</li>
                        <li>Select <strong>Custom trust policy</strong>.</li>
                        <li>Paste the following JSON, replacing <code>YOUR_FLEETMARSHAL_ACCOUNT_ID</code> with the AWS Account ID where FleetMarshal is deployed, and <code>GENERATED_EXTERNAL_ID</code> with the ID shown in the FleetMarshal UI.</li>
                    </ol>

                    <div className="mt-4 relative group">
                        <h3 className="text-sm font-semibold text-gray-500 uppercase tracking-wider mb-2">Trust Policy</h3>
                        <pre className="bg-gray-100 p-4 rounded text-sm overflow-auto border border-gray-300 text-left">
                            {JSON.stringify(trustPolicy, null, 2)}
                        </pre>
                        <button
                            onClick={() => handleCopy(trustPolicy, setTrustCopied)}
                            className="absolute top-8 right-2 text-xs bg-white border border-gray-300 px-2 py-1 rounded hover:bg-gray-50 shadow-sm opacity-0 group-hover:opacity-100 transition-opacity"
                        >
                            {trustCopied ? 'Copied!' : 'Copy JSON'}
                        </button>
                    </div>
                </div>

                <div className="mb-8">
                    <h2 className="text-xl font-bold text-gray-900 mb-4">Step 2: Attach Permissions</h2>
                    <p className="text-gray-700 mb-4">
                        Attach the following permissions to the role to allow scanning and remediation.
                    </p>

                    <div className="relative group">
                        <h3 className="text-sm font-semibold text-gray-500 uppercase tracking-wider mb-2">Permissions Policy</h3>
                        <pre className="bg-gray-100 p-4 rounded text-sm overflow-auto border border-gray-300 text-left">
                            {JSON.stringify(permissionsPolicy, null, 2)}
                        </pre>
                        <button
                            onClick={() => handleCopy(permissionsPolicy, setPermCopied)}
                            className="absolute top-8 right-2 text-xs bg-white border border-gray-300 px-2 py-1 rounded hover:bg-gray-50 shadow-sm opacity-0 group-hover:opacity-100 transition-opacity"
                        >
                            {permCopied ? 'Copied!' : 'Copy JSON'}
                        </button>
                    </div>
                </div>

                <div className="mb-8">
                    <h2 className="text-xl font-bold text-gray-900 mb-4">Step 3: Complete Setup</h2>
                    <ol className="list-decimal list-inside space-y-2 text-gray-700 ml-4">
                        <li>Complete the creation wizard.</li>
                        <li>Copy the <strong>Role ARN</strong> (e.g., <code>arn:aws:iam::123456789012:role/FleetMarshalRole</code>).</li>
                        <li>Return to <Link to="/onboarding" className="text-indigo-600 hover:underline">onboarding</Link> or the <Link to="/connections" className="text-indigo-600 hover:underline">Connections</Link> page and enter the Role ARN.</li>
                    </ol>
                </div>

                <div className="mb-8">
                    <h2 className="text-xl font-bold text-gray-900 mb-4">Step 4: Member-account StackSet</h2>
                    <p className="text-gray-700 mb-4">
                        Required for multi-account organizations. Without <code>FleetMarshal-SecurityRemediation</code> in member accounts,
                        scans typically show <strong>0 Accounts Found</strong> or assume-role errors.
                    </p>
                    <ol className="list-decimal list-inside space-y-2 text-gray-700 ml-4">
                        <li>Sign in to the <strong>management account</strong> → CloudFormation → StackSets → Create StackSet.</li>
                        <li>
                            Upload{' '}
                            <a href="/templates/fleetmarshal-member-role.yaml" download className="text-indigo-600 hover:underline">
                                fleetmarshal-member-role.yaml
                            </a>
                            {' '}(keep in sync with <code>infrastructure/fleetmarshal-member-role.yaml</code>).
                        </li>
                        <li>Name: <code>FleetMarshal-Member-Roles</code>. Permissions: <strong>Service-managed</strong>.</li>
                        <li>
                            Parameters: <code>ManagementAccountId</code> = <code>{FLEETMARSHAL_ACCOUNT_ID}</code> (the account where FleetMarshal runs),
                            {' '}<code>ConnectedAccountId</code> = your 12-digit MBA ID.
                        </li>
                        <li>Target the organization root, region <code>us-east-1</code>, auto-deployment on.</li>
                    </ol>
                </div>
            </div>
        </div>
    );
};

export default IamSetup;
