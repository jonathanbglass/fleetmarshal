import React, { useState, useEffect, useContext } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { client } from '../api/client';
import { waitForScan } from '../api/jobs';
import { ProfileContext } from '../App';
import MgmtRoleDeploy from '../components/MgmtRoleDeploy';
import MemberStackSetGuide from '../components/MemberStackSetGuide';
import {
    isAwsAccountId,
    accountIdFromRoleArn,
    countOrgAccounts,
    loggingTrustPolicy,
    loggingPermissionSketch,
} from '../onboarding/mba';

const STEP_LABELS = ['Organization', 'Mgmt role', 'Connect', 'Member roles', 'Optional', 'First scan'];

export default function Onboarding() {
    const navigate = useNavigate();
    const profile = useContext(ProfileContext);
    const [step, setStep] = useState(1);
    const [businessName, setBusinessName] = useState('');
    const [mbaAccountId, setMbaAccountId] = useState('');
    const [roleArn, setRoleArn] = useState('');
    const [orgName, setOrgName] = useState('');
    const [externalId, setExternalId] = useState('');
    const [enableAdoption, setEnableAdoption] = useState(false);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState(null);
    const [validating, setValidating] = useState(false);
    const [scanning, setScanning] = useState(false);
    const [scanComplete, setScanComplete] = useState(false);
    const [scanScore, setScanScore] = useState(null);
    const [connectionId, setConnectionId] = useState(null);
    const [skipScan, setSkipScan] = useState(false);
    const [memberRolesNeeded, setMemberRolesNeeded] = useState(false);
    const [accountCount, setAccountCount] = useState(null);
    const [loggingRoleArn, setLoggingRoleArn] = useState('');
    const [copiedLog, setCopiedLog] = useState(null);
    const [ssoChoice, setSsoChoice] = useState('skipped');

    useEffect(() => {
        const id = window.crypto?.randomUUID?.()
            || 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
                const r = Math.random() * 16 | 0;
                return (c === 'x' ? r : (r & 0x3 | 0x8)).toString(16);
            });
        setExternalId(id);

        client.get('/connections')
            .then((data) => {
                if (Array.isArray(data) && data.length > 0) {
                    navigate('/dashboard', { replace: true });
                }
            })
            .catch(() => {});
    }, [navigate]);

    useEffect(() => {
        const data = profile;
        if (data?.businessName && data.businessName !== 'My Organization') {
            setBusinessName(data.businessName);
        }
        if (data?.mbaAccountId) setMbaAccountId(data.mbaAccountId);
        if (data?.loggingRoleArn) setLoggingRoleArn(data.loggingRoleArn);
        if (data?.role && data.role !== 'Admin') {
            navigate('/dashboard', { replace: true });
        }
    }, [profile, navigate]);

    const handleCopy = async (text, key) => {
        await navigator.clipboard.writeText(typeof text === 'string' ? text : JSON.stringify(text, null, 2));
        setCopiedLog(key);
        setTimeout(() => setCopiedLog(null), 2000);
    };

    const persistTenant = (fields) => client.put('/tenant', fields);

    const handleStep1Submit = async () => {
        if (!businessName.trim()) { setError('Business name is required'); return; }
        if (!isAwsAccountId(mbaAccountId)) {
            setError('Enter the 12-digit AWS management account ID');
            return;
        }
        setLoading(true);
        setError(null);
        try {
            await persistTenant({
                businessName: businessName.trim(),
                mbaAccountId: mbaAccountId.trim(),
            });
            setStep(2);
        } catch (err) {
            setError(err.message || 'Failed to save organization details');
        } finally {
            setLoading(false);
        }
    };

    const handleValidateAndConnect = async () => {
        if (!roleArn.trim() || !roleArn.includes('arn:aws:iam::')) {
            setError('Please enter a valid IAM Role ARN');
            return;
        }
        const arnAccount = accountIdFromRoleArn(roleArn.trim());
        if (arnAccount && mbaAccountId && arnAccount !== mbaAccountId.trim()) {
            setError(`Role ARN account ${arnAccount} does not match the management account ID ${mbaAccountId.trim()}.`);
            return;
        }
        setValidating(true);
        setError(null);
        try {
            const result = await client.post('/connections', {
                name: orgName.trim() || businessName.trim(),
                roleArn: roleArn.trim(),
                externalId,
                accessMode: enableAdoption ? 'manage' : 'read-only',
            });
            const id = result.id || result.connectionId;
            setConnectionId(id);
            try {
                const org = await client.get(`/organization/${id}?refresh=true`);
                const n = countOrgAccounts(org.structure);
                setAccountCount(n);
                setMemberRolesNeeded(n > 1);
            } catch {
                setMemberRolesNeeded(true);
            }
            setStep(4);
        } catch (err) {
            setError(err.message || 'Failed to connect. Confirm the CloudFormation stack completed and the Role ARN is from the management account.');
        } finally {
            setValidating(false);
        }
    };

    const finishAndGoDashboard = async () => {
        try {
            await persistTenant({ onboardingCompleted: true });
        } catch { /* non-blocking */ }
        navigate('/dashboard', { replace: true });
    };

    const handleStartScan = async () => {
        if (!connectionId) return;
        setScanning(true);
        setError(null);
        try {
            await client.post(`/scan/${connectionId}`);
            const status = await waitForScan(connectionId);
            if (status.scanStatus === 'complete') {
                setScanComplete(true);
                setScanScore(status.complianceScore);
                setScanning(false);
                try { await persistTenant({ onboardingCompleted: true }); } catch { /* ignore */ }
                return;
            }
            if (status.scanStatus === 'error') {
                setError('Scan encountered an error. You can retry from the Dashboard. If you see 0 accounts, deploy the member StackSet.');
            } else {
                setError('Scan timed out. Check the Dashboard for results.');
            }
            setScanning(false);
            setSkipScan(true);
        } catch (err) {
            setError(err.message || 'Failed to start scan');
            setScanning(false);
            setSkipScan(true);
        }
    };

    const saveOptionalAndContinue = async () => {
        setError(null);
        setLoading(true);
        try {
            const payload = {
                ssoStatus: ssoChoice,
                loggingStatus: loggingRoleArn.trim() ? 'pending' : 'skipped',
            };
            if (loggingRoleArn.trim()) payload.loggingRoleArn = loggingRoleArn.trim();
            await persistTenant(payload);
            setStep(6);
        } catch (err) {
            setError(err.message || 'Failed to save preferences');
        } finally {
            setLoading(false);
        }
    };

    return (
        <div className="min-h-screen bg-gradient-to-br from-indigo-50 via-white to-purple-50">
            <nav className="bg-white/80 backdrop-blur shadow-sm">
                <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8 flex justify-between h-16 items-center">
                    <Link to="/" className="font-bold text-xl text-indigo-600">FleetMarshal</Link>
                    <span className="text-sm text-gray-500">Setting up your organization</span>
                </div>
            </nav>

            <div className="max-w-3xl mx-auto px-4 py-8 sm:py-12">
                <div className="flex items-center justify-center mb-10 overflow-x-auto">
                    {STEP_LABELS.map((label, i) => {
                        const stepNum = i + 1;
                        const isActive = step === stepNum;
                        const isDone = step > stepNum;
                        return (
                            <React.Fragment key={stepNum}>
                                {i > 0 && (
                                    <div className={`flex-1 h-0.5 mx-1 min-w-[12px] ${isDone ? 'bg-indigo-500' : 'bg-gray-200'}`} />
                                )}
                                <div className="flex flex-col items-center shrink-0">
                                    <div className={`w-8 h-8 rounded-full flex items-center justify-center text-xs font-bold ${
                                        isDone ? 'bg-indigo-500 text-white' :
                                        isActive ? 'bg-indigo-600 text-white ring-4 ring-indigo-100' :
                                        'bg-gray-200 text-gray-500'
                                    }`}>
                                        {isDone ? '✓' : stepNum}
                                    </div>
                                    <span className={`text-[10px] mt-1 font-medium whitespace-nowrap ${isActive ? 'text-indigo-600' : 'text-gray-400'}`}>
                                        {label}
                                    </span>
                                </div>
                            </React.Fragment>
                        );
                    })}
                </div>

                {error && (
                    <div className="bg-red-50 border-l-4 border-red-400 p-4 mb-6 rounded-r-md">
                        <p className="text-sm text-red-700">{error}</p>
                    </div>
                )}

                {step === 1 && (
                    <div className="bg-white rounded-2xl shadow-xl p-8 border border-gray-100">
                        <h2 className="text-2xl font-bold text-gray-900 mb-2">Welcome — name your organization</h2>
                        <p className="text-gray-500 mb-6">
                            Use the <strong>management account (MBA)</strong> of the AWS Organization you want to scan — not a member account.
                        </p>
                        <div className="space-y-4">
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Business / organization name</label>
                                <input
                                    type="text"
                                    value={businessName}
                                    onChange={(e) => { setBusinessName(e.target.value); setError(null); }}
                                    placeholder="e.g. Acme Corp"
                                    className="w-full border border-gray-300 rounded-lg px-4 py-3 text-sm focus:ring-2 focus:ring-indigo-500 outline-none"
                                    autoFocus
                                />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">AWS management account ID</label>
                                <input
                                    type="text"
                                    inputMode="numeric"
                                    value={mbaAccountId}
                                    onChange={(e) => { setMbaAccountId(e.target.value.replace(/\D/g, '').slice(0, 12)); setError(null); }}
                                    placeholder="12-digit account ID"
                                    className="w-full border border-gray-300 rounded-lg px-4 py-3 text-sm font-mono focus:ring-2 focus:ring-indigo-500 outline-none"
                                />
                                <p className="text-xs text-gray-500 mt-1">From the AWS console (top-right) while signed into the org management account.</p>
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Connection display name (optional)</label>
                                <input
                                    type="text"
                                    value={orgName}
                                    onChange={(e) => setOrgName(e.target.value)}
                                    placeholder={businessName || 'e.g. Production Org'}
                                    className="w-full border border-gray-300 rounded-lg px-4 py-3 text-sm focus:ring-2 focus:ring-indigo-500 outline-none"
                                />
                            </div>
                            <button
                                onClick={handleStep1Submit}
                                disabled={loading}
                                className="w-full py-3 px-4 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg disabled:opacity-50"
                            >
                                {loading ? 'Saving...' : 'Continue →'}
                            </button>
                        </div>
                    </div>
                )}

                {step === 2 && (
                    <div className="bg-white rounded-2xl shadow-xl p-8 border border-gray-100">
                        <h2 className="text-2xl font-bold text-gray-900 mb-2">Deploy the management role</h2>
                        <p className="text-gray-500 mb-6">
                            Deploy <code className="text-xs">FleetMarshal-MgmtRole</code> in account{' '}
                            <strong className="font-mono">{mbaAccountId}</strong>. FleetMarshal assumes this role to discover the org.
                        </p>
                        <MgmtRoleDeploy
                            externalId={externalId}
                            enableAdoption={enableAdoption}
                            onEnableAdoptionChange={setEnableAdoption}
                        />
                        <div className="flex gap-3 mt-8">
                            <button onClick={() => setStep(1)} className="px-4 py-2.5 border border-gray-300 text-gray-700 font-medium rounded-lg text-sm hover:bg-gray-50">
                                ← Back
                            </button>
                            <button onClick={() => setStep(3)} className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg">
                                I've deployed the stack — Continue →
                            </button>
                        </div>
                    </div>
                )}

                {step === 3 && (
                    <div className="bg-white rounded-2xl shadow-xl p-8 border border-gray-100">
                        <h2 className="text-2xl font-bold text-gray-900 mb-2">Connect &amp; validate</h2>
                        <p className="text-gray-500 mb-6">
                            Paste <code className="text-xs">RoleArn</code> from the stack <strong>Outputs</strong> tab.
                        </p>
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">IAM Role ARN</label>
                            <input
                                type="text"
                                value={roleArn}
                                onChange={(e) => { setRoleArn(e.target.value); setError(null); }}
                                placeholder={`arn:aws:iam::${mbaAccountId || '123456789012'}:role/FleetMarshalRole`}
                                className="w-full border border-gray-300 rounded-lg px-4 py-3 text-sm font-mono focus:ring-2 focus:ring-indigo-500 outline-none"
                                autoFocus
                            />
                        </div>
                        <div className="flex gap-3 mt-8">
                            <button onClick={() => setStep(2)} className="px-4 py-2.5 border border-gray-300 text-gray-700 font-medium rounded-lg text-sm hover:bg-gray-50">
                                ← Back
                            </button>
                            <button
                                onClick={handleValidateAndConnect}
                                disabled={validating || !roleArn.trim()}
                                className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg disabled:opacity-50"
                            >
                                {validating ? 'Connecting...' : 'Connect & Validate →'}
                            </button>
                        </div>
                    </div>
                )}

                {step === 4 && (
                    <div className="bg-white rounded-2xl shadow-xl p-8 border border-gray-100">
                        <div className="w-12 h-12 bg-green-100 rounded-full flex items-center justify-center mb-4">
                            <span className="text-green-600 text-xl">✓</span>
                        </div>
                        <h2 className="text-2xl font-bold text-gray-900 mb-2">Management account connected</h2>
                        {accountCount != null && (
                            <p className="text-sm text-gray-500 mb-4">
                                Organization tree lists <strong>{accountCount}</strong> account{accountCount === 1 ? '' : 's'}.
                            </p>
                        )}
                        {memberRolesNeeded && (
                            <div className="bg-amber-50 border border-amber-200 rounded-lg p-4 mb-4 text-sm text-amber-900">
                                Member accounts need <code className="text-xs">FleetMarshal-SecurityRemediation</code> or
                                scans show “0 Accounts Found” / assume-role errors. Deploy the StackSet below, or skip if this org has only the management account.
                                {' '}<Link to="/iam-setup" className="underline font-medium">IAM setup</Link>
                            </div>
                        )}
                        <MemberStackSetGuide mbaAccountId={mbaAccountId} />
                        <div className="flex flex-col sm:flex-row gap-3 mt-8">
                            <button onClick={() => setStep(5)} className="flex-1 py-2.5 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg">
                                I've deployed member roles — Continue →
                            </button>
                            <button
                                onClick={() => setStep(5)}
                                className="px-4 py-2.5 border border-gray-300 text-gray-600 font-medium rounded-lg hover:bg-gray-50 text-sm"
                            >
                                Skip for now
                            </button>
                        </div>
                    </div>
                )}

                {step === 5 && (
                    <div className="bg-white rounded-2xl shadow-xl p-8 border border-gray-100 space-y-6">
                        <h2 className="text-2xl font-bold text-gray-900">Optional setup</h2>
                        <p className="text-gray-500 text-sm">
                            These do not block your first scan. Invite teammates by email from Admin anytime.
                        </p>

                        <div className="border rounded-xl p-5">
                            <h3 className="font-semibold text-gray-900 mb-1">Single sign-on (optional)</h3>
                            <p className="text-sm text-gray-600 mb-4">
                                Connect Okta, Entra ID, or Google Workspace so your team signs in with the company IdP.
                                Email invites remain the default.
                            </p>
                            <div className="flex flex-wrap gap-2">
                                <button
                                    type="button"
                                    onClick={() => setSsoChoice('skipped')}
                                    className={`px-4 py-2 rounded-lg text-sm font-medium ${ssoChoice === 'skipped' ? 'bg-indigo-600 text-white' : 'border border-gray-300 hover:bg-gray-50'}`}
                                >
                                    Skip for now
                                </button>
                                <button
                                    type="button"
                                    onClick={() => setSsoChoice('pending')}
                                    className={`px-4 py-2 rounded-lg text-sm font-medium ${ssoChoice === 'pending' ? 'bg-indigo-600 text-white' : 'border border-gray-300 hover:bg-gray-50'}`}
                                >
                                    Configure later in Admin → SSO
                                </button>
                            </div>
                            {ssoChoice === 'pending' && (
                                <p className="text-xs text-gray-500 mt-2">
                                    After onboarding, open <Link to="/admin/saml" className="underline">Admin → SSO</Link>. First scan is not blocked.
                                </p>
                            )}
                        </div>

                        <div className="border rounded-xl p-5">
                            <h3 className="font-semibold text-gray-900 mb-1">Logging &amp; SIEM (optional)</h3>
                            <p className="text-sm text-gray-600 mb-3">
                                FleetMarshal can emit <strong>this tenant’s</strong> audit events to your SIEM without access to other tenants.
                                Delivery is not wired yet — collect a least-privilege role now or skip.
                            </p>
                            <p className="text-xs font-medium text-gray-500 mb-1">Suggested trust (same External ID as the mgmt role)</p>
                            <pre className="bg-gray-50 p-3 rounded text-[11px] overflow-auto border mb-2">
                                {JSON.stringify(loggingTrustPolicy(externalId), null, 2)}
                            </pre>
                            <button
                                type="button"
                                onClick={() => handleCopy(loggingTrustPolicy(externalId), 'trust')}
                                className="text-xs text-indigo-600 mb-3"
                            >
                                {copiedLog === 'trust' ? 'Copied' : 'Copy trust policy'}
                            </button>
                            <p className="text-xs font-medium text-gray-500 mb-1">Suggested permissions (deny platform Lambda logs)</p>
                            <pre className="bg-gray-50 p-3 rounded text-[11px] overflow-auto border mb-3">
                                {JSON.stringify(loggingPermissionSketch(profile?.tenantId), null, 2)}
                            </pre>
                            <label className="block text-sm font-medium text-gray-700 mb-1">FleetMarshal-LogExport role ARN (optional)</label>
                            <input
                                type="text"
                                value={loggingRoleArn}
                                onChange={(e) => setLoggingRoleArn(e.target.value)}
                                placeholder="arn:aws:iam::…:role/FleetMarshal-LogExport"
                                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm font-mono mb-3"
                            />
                        </div>

                        <button
                            type="button"
                            disabled={loading}
                            onClick={saveOptionalAndContinue}
                            className="w-full py-3 bg-indigo-600 hover:bg-indigo-700 text-white font-medium rounded-lg disabled:opacity-50"
                        >
                            {loading ? 'Saving...' : 'Continue to first scan →'}
                        </button>
                    </div>
                )}

                {step === 6 && (
                    <div className="bg-white rounded-2xl shadow-xl p-8 border border-gray-100 text-center">
                        {!scanning && !scanComplete && (
                            <>
                                <h2 className="text-2xl font-bold text-gray-900 mb-2">Run your first scan</h2>
                                <p className="text-gray-500 mb-6">
                                    Checks security controls across accounts that have the member role. You can skip and scan from the Dashboard.
                                </p>
                                {memberRolesNeeded && (
                                    <p className="text-xs text-amber-700 mb-4">
                                        If the score comes back empty or 0 accounts, finish the member StackSet then scan again.
                                    </p>
                                )}
                                <div className="flex flex-col sm:flex-row gap-3 justify-center">
                                    <button onClick={handleStartScan} className="px-8 py-3 bg-indigo-600 hover:bg-indigo-700 text-white font-semibold rounded-lg">
                                        Run first scan
                                    </button>
                                    <button onClick={finishAndGoDashboard} className="px-8 py-3 border border-gray-300 text-gray-600 font-medium rounded-lg hover:bg-gray-50">
                                        Skip — Go to Dashboard
                                    </button>
                                </div>
                            </>
                        )}
                        {scanning && (
                            <>
                                <h2 className="text-2xl font-bold text-gray-900 mb-2">Scanning your organization…</h2>
                                <p className="text-gray-500 text-sm animate-pulse">This typically takes 30–60 seconds.</p>
                            </>
                        )}
                        {scanComplete && (
                            <>
                                <h2 className="text-2xl font-bold text-gray-900 mb-2">Scan complete</h2>
                                {scanScore !== null && (
                                    <p className="text-5xl font-extrabold text-indigo-600 mb-2">{scanScore}%</p>
                                )}
                                <button onClick={finishAndGoDashboard} className="px-8 py-3 bg-indigo-600 hover:bg-indigo-700 text-white font-semibold rounded-lg mt-4">
                                    Go to Dashboard →
                                </button>
                            </>
                        )}
                        {skipScan && (
                            <button onClick={finishAndGoDashboard} className="mt-4 text-sm text-indigo-600 font-medium">
                                Skip and go to Dashboard →
                            </button>
                        )}
                    </div>
                )}
            </div>

            <footer className="text-center text-xs text-gray-400 py-6">
                © 2026 Jonathan Glass · <Link to="/privacy" className="hover:text-gray-600">Privacy Policy</Link>
            </footer>
        </div>
    );
}
