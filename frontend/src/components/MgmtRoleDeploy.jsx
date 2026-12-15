import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { mgmtRoleQuickCreateUrl, mgmtTrustPolicy } from '../onboarding/mba';

/**
 * Canonical management-account IAM deploy copy (Onboarding + Connections).
 */
export default function MgmtRoleDeploy({
    externalId,
    enableAdoption = false,
    onEnableAdoptionChange,
}) {
    const [copiedExtId, setCopiedExtId] = useState(false);
    const [copiedTrust, setCopiedTrust] = useState(false);
    const [showManual, setShowManual] = useState(false);
    const trustPolicy = mgmtTrustPolicy(externalId);

    const copy = async (text, setFn) => {
        await navigator.clipboard.writeText(typeof text === 'string' ? text : JSON.stringify(text, null, 2));
        setFn(true);
        setTimeout(() => setFn(false), 2000);
    };

    return (
        <div>
            <div className="bg-indigo-50 border border-indigo-200 rounded-lg p-4 mb-6">
                <div className="flex items-center justify-between gap-3">
                    <div>
                        <span className="text-xs font-medium text-indigo-600 uppercase tracking-wider">Your External ID</span>
                        <p className="font-mono text-sm font-bold text-gray-900 mt-0.5 break-all">{externalId}</p>
                    </div>
                    <button
                        type="button"
                        onClick={() => copy(externalId, setCopiedExtId)}
                        className="text-xs bg-white border border-indigo-200 px-3 py-1.5 rounded-md hover:bg-indigo-50 font-medium shrink-0"
                    >
                        {copiedExtId ? '✓ Copied' : 'Copy'}
                    </button>
                </div>
            </div>

            <p className="text-sm font-semibold text-gray-700 mb-2">Option A: Quick Launch (recommended)</p>
            {typeof onEnableAdoptionChange === 'function' && (
                <label className="flex items-start gap-2 mb-3 text-sm text-gray-700">
                    <input
                        type="checkbox"
                        checked={enableAdoption}
                        onChange={(e) => onEnableAdoptionChange(e.target.checked)}
                        className="mt-1 rounded"
                    />
                    <span>
                        Enable adoption APIs (<code className="text-xs">EnableAdoption=true</code>).
                        Leave this unchecked to connect read-only. Check it only when this
                        organization needs a landing OU or account moves.
                    </span>
                </label>
            )}
            <a
                href={mgmtRoleQuickCreateUrl(externalId, enableAdoption)}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-2 px-5 py-2.5 bg-orange-500 hover:bg-orange-600 text-white text-sm font-medium rounded-lg shadow-sm"
            >
                Launch FleetMarshal-MgmtRole in AWS Console
            </a>
            <p className="text-xs text-gray-500 mt-2">
                Opens CloudFormation with the External ID pre-filled. Sign in to the{' '}
                <strong>management account</strong> first. Stack name: <code>FleetMarshal-MgmtRole</code>.
            </p>

            <div className="border-t pt-4 mt-6">
                <button
                    type="button"
                    onClick={() => setShowManual(!showManual)}
                    className="text-xs font-medium text-gray-600 hover:text-gray-900"
                >
                    {showManual ? '▼' : '▶'} Option B: Manual IAM setup
                </button>
                {showManual && (
                    <div className="mt-3">
                        <p className="text-xs text-gray-600 mb-2">
                            Create a role named <strong className="font-mono">FleetMarshalRole</strong> with this trust policy:
                        </p>
                        <div className="relative">
                            <pre className="bg-gray-50 p-3 rounded-lg text-xs overflow-auto border border-gray-200">
                                {JSON.stringify(trustPolicy, null, 2)}
                            </pre>
                            <button
                                type="button"
                                onClick={() => copy(trustPolicy, setCopiedTrust)}
                                className="absolute top-2 right-2 text-xs bg-white border border-gray-300 px-2 py-1 rounded hover:bg-gray-50"
                            >
                                {copiedTrust ? 'Copied!' : 'Copy JSON'}
                            </button>
                        </div>
                        <p className="text-xs text-gray-500 mt-2">
                            See the <Link to="/iam-setup" target="_blank" className="underline">IAM Setup Guide</Link> for permissions.
                        </p>
                    </div>
                )}
            </div>
        </div>
    );
}
