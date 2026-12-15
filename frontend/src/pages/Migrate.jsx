import React, { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { client } from '../api/client';
import OrgTree from '../components/OrgTree';

const STEPS = ['Select', 'Discover', 'Findings', 'Scope', 'Prepare', 'Execute'];

const SEV_STYLES = {
    blocker: 'bg-red-100 text-red-800',
    high: 'bg-orange-100 text-orange-800',
    medium: 'bg-amber-100 text-amber-800',
    info: 'bg-gray-100 text-gray-700',
};

function collectAccounts(nodes, acc = []) {
    for (const n of nodes || []) {
        if (n.type === 'ACCOUNT') acc.push(n);
        collectAccounts(n.children, acc);
    }
    return acc;
}

export default function Migrate() {
    const [searchParams] = useSearchParams();
    const [connections, setConnections] = useState([]);
    const [masterId, setMasterId] = useState(searchParams.get('master') || '');
    const [sourceId, setSourceId] = useState(searchParams.get('source') || '');
    const [plan, setPlan] = useState(null);
    const [snapshots, setSnapshots] = useState(null);
    const [step, setStep] = useState(0);
    const [error, setError] = useState(null);
    const [busy, setBusy] = useState(false);
    const [mode, setMode] = useState('quarantine');
    const [landingName, setLandingName] = useState('');
    const [selected, setSelected] = useState(new Set());
    const [scopeType, setScopeType] = useState('org');
    const [ackHigh, setAckHigh] = useState(false);
    const [waveResult, setWaveResult] = useState(null);

    useEffect(() => {
        client.get('/connections')
            .then(data => {
                const list = Array.isArray(data) ? data : [];
                setConnections(list);
                if (!masterId) {
                    const m = list.find(c => c.orgRole === 'master');
                    if (m) setMasterId(m.id);
                }
            })
            .catch(err => setError(err.message));
    }, []); // eslint-disable-line react-hooks/exhaustive-deps

    const masterConn = connections.find(c => c.id === masterId);
    const sourceConn = connections.find(c => c.id === sourceId);
    const summary = plan?.findingsSummary || {};
    const blockers = summary.blocker || 0;
    const highs = summary.high || 0;

    const sourceAccounts = useMemo(
        () => collectAccounts(snapshots?.sourceSnapshot?.structure),
        [snapshots]
    );
    const mgmtId = snapshots?.sourceSnapshot?.managementAccountId;

    const toggleAccount = (node) => {
        if (node.id === mgmtId) return;
        setSelected(prev => {
            const next = new Set(prev);
            if (next.has(node.id)) next.delete(node.id);
            else next.add(node.id);
            return next;
        });
        setScopeType('accounts');
    };

    const loadSnapshots = async (planId) => {
        const full = await client.get(`/adoption/plans/${planId}?include=snapshots`);
        setSnapshots(full);
        const accs = collectAccounts(full.sourceSnapshot?.structure)
            .filter(a => a.id !== full.sourceSnapshot?.managementAccountId)
            .map(a => a.id);
        setSelected(new Set(accs));
        if (full.landingOuName) setLandingName(full.landingOuName);
        if (full.mode) setMode(full.mode);
        return full;
    };

    const createAndDiscover = async () => {
        setBusy(true);
        setError(null);
        try {
            const created = await client.post('/adoption/plans', {
                masterConnectionId: masterId,
                sourceConnectionId: sourceId,
                mode,
                landingOuName: landingName || undefined,
            });
            setPlan(created);
            await loadSnapshots(created.planId);
            setStep(2);
        } catch (e) {
            setError(e.message);
        } finally {
            setBusy(false);
        }
    };

    const saveScope = async () => {
        if (!plan) return;
        setBusy(true);
        setError(null);
        try {
            const updated = await client.put(`/adoption/plans/${plan.planId}`, {
                mode,
                landingOuName: landingName,
                scope: scopeType === 'org'
                    ? { type: 'org', accountIds: [] }
                    : { type: 'accounts', accountIds: [...selected] },
            });
            setPlan(updated);
            setStep(4);
        } catch (e) {
            setError(e.message);
        } finally {
            setBusy(false);
        }
    };

    const runPrepare = async () => {
        setBusy(true);
        setError(null);
        try {
            const updated = await client.post(`/adoption/plans/${plan.planId}/prepare`, {});
            setPlan(updated);
            setStep(5);
        } catch (e) {
            setError(e.message);
        } finally {
            setBusy(false);
        }
    };

    const runWave = async (waveId) => {
        setBusy(true);
        setError(null);
        try {
            const result = await client.post(`/adoption/plans/${plan.planId}/waves/${waveId}/execute`, {});
            setWaveResult(result);
            setPlan(result.plan || plan);
        } catch (e) {
            setError(e.message);
        } finally {
            setBusy(false);
        }
    };

    const canContinueFindings = blockers === 0 && (highs === 0 || ackHigh);

    return (
        <div className="max-w-6xl mx-auto p-6">
            <div className="flex items-center justify-between mb-6">
                <div>
                    <h1 className="text-2xl font-bold text-gray-900">Migrate / Import</h1>
                    <p className="text-sm text-gray-500 mt-1">
                        Non-destructive adoption of member accounts into a Master AWS Organization.
                        Source management accounts are never moved. Findings are heuristic, not Access Analyzer.
                    </p>
                </div>
                <Link to="/connections" className="text-sm text-indigo-600 hover:text-indigo-800">Back to Connections</Link>
            </div>

            <ol className="flex flex-wrap gap-2 mb-6">
                {STEPS.map((label, i) => (
                    <li key={label} className={`px-3 py-1 rounded-full text-xs font-semibold ${i === step ? 'bg-indigo-600 text-white' : i < step ? 'bg-indigo-100 text-indigo-800' : 'bg-gray-100 text-gray-500'}`}>
                        {i + 1}. {label}
                    </li>
                ))}
            </ol>

            {error && (
                <div className="mb-4 border-l-4 border-red-400 bg-red-50 p-3 text-red-800 text-sm">{error}</div>
            )}

            {step === 0 && (
                <div className="bg-white shadow rounded-lg p-6 space-y-4">
                    <p className="text-sm text-gray-600">Both organizations must already be connected. Designate Master (destination) and Source.</p>
                    <label className="block text-sm font-medium">Master organization
                        <select className="mt-1 block w-full border rounded px-3 py-2" value={masterId} onChange={e => setMasterId(e.target.value)}>
                            <option value="">Select…</option>
                            {connections.map(c => (
                                <option key={c.id} value={c.id} disabled={c.id === sourceId}>{c.name} {c.orgRole === 'master' ? '(Master)' : ''}</option>
                            ))}
                        </select>
                    </label>
                    <label className="block text-sm font-medium">Source organization
                        <select className="mt-1 block w-full border rounded px-3 py-2" value={sourceId} onChange={e => setSourceId(e.target.value)}>
                            <option value="">Select…</option>
                            {connections.map(c => (
                                <option key={c.id} value={c.id} disabled={c.id === masterId}>{c.name}</option>
                            ))}
                        </select>
                    </label>
                    <button
                        disabled={!masterId || !sourceId || busy}
                        onClick={() => setStep(1)}
                        className="px-4 py-2 bg-indigo-600 text-white rounded disabled:opacity-50"
                    >
                        Continue
                    </button>
                    {connections.length < 2 && (
                        <p className="text-sm text-amber-700">Connect at least two organizations first.</p>
                    )}
                </div>
            )}

            {step === 1 && (
                <div className="bg-white shadow rounded-lg p-6 space-y-4">
                    <p className="text-sm text-gray-600">
                        Discover reads live OU trees and org policies. Cached trees are not used.
                    </p>
                    <p className="text-sm">Master: <strong>{masterConn?.name}</strong> {masterConn?.isControlTower && <span className="text-purple-700">(Control Tower)</span>}</p>
                    <p className="text-sm">Source: <strong>{sourceConn?.name}</strong> {sourceConn?.isControlTower && <span className="text-purple-700">(Control Tower)</span>}</p>
                    <label className="block text-sm font-medium">Landing OU name
                        <input className="mt-1 border rounded px-3 py-2 w-full" value={landingName} onChange={e => setLandingName(e.target.value)} placeholder={`Imported — ${sourceConn?.name || 'source'}`} />
                    </label>
                    <button disabled={busy} onClick={createAndDiscover} className="px-4 py-2 bg-indigo-600 text-white rounded disabled:opacity-50">
                        {busy ? 'Discovering…' : 'Run discover'}
                    </button>
                </div>
            )}

            {step === 2 && plan && (
                <div className="bg-white shadow rounded-lg p-6">
                    <div className="flex gap-3 mb-4 text-sm">
                        <span className={`px-2 py-1 rounded ${SEV_STYLES.blocker}`}>{blockers} blockers</span>
                        <span className={`px-2 py-1 rounded ${SEV_STYLES.high}`}>{highs} high</span>
                        <span className={`px-2 py-1 rounded ${SEV_STYLES.medium}`}>{summary.medium || 0} medium</span>
                    </div>
                    <p className="text-xs text-gray-500 mb-3">Static SCP inspection plus attachment graph — not a guarantee apps will keep working.</p>
                    <div className="overflow-x-auto max-h-96 overflow-y-auto border rounded">
                        <table className="min-w-full text-sm">
                            <thead className="bg-gray-50">
                                <tr>
                                    <th className="text-left px-3 py-2">Severity</th>
                                    <th className="text-left px-3 py-2">Code</th>
                                    <th className="text-left px-3 py-2">Account</th>
                                    <th className="text-left px-3 py-2">Detail</th>
                                </tr>
                            </thead>
                            <tbody>
                                {(plan.findings || []).map((f, i) => (
                                    <tr key={i} className="border-t">
                                        <td className="px-3 py-2"><span className={`px-2 py-0.5 rounded text-xs font-bold ${SEV_STYLES[f.severity] || SEV_STYLES.info}`}>{f.severity}</span></td>
                                        <td className="px-3 py-2 font-mono text-xs">{f.code}</td>
                                        <td className="px-3 py-2">{f.accountName || f.accountId || '—'}</td>
                                        <td className="px-3 py-2">{f.title}. {f.detail}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                    {blockers > 0 && (
                        <p className="mt-3 text-sm text-red-700">Clear blockers (especially LeaveOrganization denies and the source management account) before execute. The management account is never imported.</p>
                    )}
                    {highs > 0 && blockers === 0 && (
                        <label className="mt-3 flex items-center gap-2 text-sm">
                            <input type="checkbox" checked={ackHigh} onChange={e => setAckHigh(e.target.checked)} />
                            I understand high findings (including Master root SCPs that always inherit on join).
                        </label>
                    )}
                    <button disabled={!canContinueFindings} onClick={() => setStep(3)} className="mt-4 px-4 py-2 bg-indigo-600 text-white rounded disabled:opacity-50">
                        Continue to scope
                    </button>
                </div>
            )}

            {step === 3 && (
                <div className="bg-white shadow rounded-lg p-6 space-y-4">
                    <div className="flex flex-wrap gap-4 text-sm">
                        <label className="flex items-center gap-2">
                            <input type="radio" name="scope" checked={scopeType === 'org'} onChange={() => setScopeType('org')} />
                            Entire org (all member accounts)
                        </label>
                        <label className="flex items-center gap-2">
                            <input type="radio" name="scope" checked={scopeType === 'accounts'} onChange={() => setScopeType('accounts')} />
                            Selected accounts
                        </label>
                    </div>
                    <label className="block text-sm font-medium">SCP attach mode
                        <select className="mt-1 border rounded px-3 py-2" value={mode} onChange={e => setMode(e.target.value)}>
                            <option value="quarantine">Quarantine (default) — do not attach Master hardening SCPs</option>
                            <option value="mirror-source">Mirror source — recreate source SCPs in Master</option>
                            <option value="inherit-master">Inherit Master root SCPs immediately</option>
                        </select>
                    </label>
                    <div className="grid md:grid-cols-2 gap-6">
                        <div>
                            <h3 className="font-semibold mb-2">Source</h3>
                            <OrgTree
                                nodes={snapshots?.sourceSnapshot?.structure}
                                selectedIds={selected}
                                onToggleAccount={scopeType === 'accounts' ? toggleAccount : undefined}
                                highlightIds={mgmtId ? [mgmtId] : []}
                            />
                        </div>
                        <div>
                            <h3 className="font-semibold mb-2">Master</h3>
                            <OrgTree nodes={snapshots?.masterSnapshot?.structure} />
                        </div>
                    </div>
                    <p className="text-xs text-gray-500">{sourceAccounts.length} accounts in source tree. Management account is highlighted and excluded from waves.</p>
                    <button disabled={busy || (scopeType === 'accounts' && selected.size === 0)} onClick={saveScope} className="px-4 py-2 bg-indigo-600 text-white rounded disabled:opacity-50">
                        Save mapping &amp; continue
                    </button>
                </div>
            )}

            {step === 4 && (
                <div className="bg-white shadow rounded-lg p-6 space-y-4">
                    <p className="text-sm text-gray-600">
                        Prepare creates <strong>{plan?.landingOuName}</strong> under the Master root and recreates source OU names beneath it. No accounts are moved yet.
                    </p>
                    <div className="text-sm bg-amber-50 border border-amber-200 rounded p-3 text-amber-900">
                        Master (and Source) <code className="text-xs">FleetMarshalRole</code> must be deployed with CloudFormation parameter <strong>EnableAdoption=true</strong>.
                        If create fails with a permissions error, update stack <strong>FleetMarshal-MgmtRole</strong> in the management account, set that parameter, then retry.
                    </div>
                    {plan?.waves?.map(w => (
                        <div key={w.id} className="text-sm border rounded p-3">
                            <div className="font-medium">{w.label || w.id} <span className="text-gray-500">({w.status})</span></div>
                            <div className="text-gray-500">{(w.accountIds || []).length} accounts</div>
                        </div>
                    ))}
                    <button disabled={busy} onClick={runPrepare} className="px-4 py-2 bg-indigo-600 text-white rounded disabled:opacity-50">
                        {busy ? 'Creating OUs…' : 'Create landing OU'}
                    </button>
                </div>
            )}

            {step === 5 && (
                <div className="bg-white shadow rounded-lg p-6 space-y-4">
                    <p className="text-sm text-gray-600">
                        Execute invites accounts into Master, removes them from Source, then moves them into the mapped OU.
                        Handshake timing varies; failed accounts can be retried. After join, undo is another migration.
                    </p>
                    <p className="text-xs font-mono text-gray-500">Landing OU: {plan?.landingOuId || '—'}</p>
                    {(plan?.waves || []).map(w => (
                        <div key={w.id} className="border rounded p-4">
                            <div className="flex justify-between items-center">
                                <div>
                                    <div className="font-medium">{w.label || w.id}</div>
                                    <div className="text-xs text-gray-500">{w.status} · {(w.accountIds || []).length} accounts</div>
                                </div>
                                <button
                                    disabled={busy || w.status === 'needs_manual_ct' || w.status === 'completed'}
                                    onClick={() => runWave(w.id)}
                                    className="px-3 py-1 bg-indigo-600 text-white text-sm rounded disabled:opacity-50"
                                >
                                    {w.status === 'needs_manual_ct' ? 'Manual CT unmanage required' : 'Execute wave'}
                                </button>
                            </div>
                        </div>
                    ))}
                    {waveResult?.wave?.results && (
                        <pre className="text-xs bg-gray-50 p-3 rounded overflow-x-auto">{JSON.stringify(waveResult.wave.results, null, 2)}</pre>
                    )}
                    {plan?.status === 'completed' && (
                        <div className="text-green-800 bg-green-50 p-3 rounded text-sm">Adoption waves completed. Refresh the Master org tree and scan imported accounts.</div>
                    )}
                </div>
            )}
        </div>
    );
}
