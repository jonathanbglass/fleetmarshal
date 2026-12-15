import React, { useContext, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { client } from '../api/client';
import { unwrapJob } from '../api/jobs';
import { useToast } from '../components/Toast';
import AlertDialog from '../components/AlertDialog';
import { ProfileContext } from '../App';
import { isBillingEnabled } from '../billingFlag';

const Dashboard = () => {
    const profile = useContext(ProfileContext);
    const [connections, setConnections] = useState([]);
    const [loading, setLoading] = useState(true);
    const [scanning, setScanning] = useState({}); // Map of id -> bool
    const [scanDone, setScanDone] = useState({}); // Map of id -> bool (brief success state)
    const [businessName, setBusinessName] = useState('');
    const [role, setRole] = useState(null);
    const [tier, setTier] = useState(null);
    const [trialDaysLeft, setTrialDaysLeft] = useState(null);
    const [reverting, setReverting] = useState({}); // Map of id -> bool
    const [revertDialog, setRevertDialog] = useState({ open: false, connId: null, connName: '' });
    const [assetSummaries, setAssetSummaries] = useState({});
    const { addToast, ToastContainer } = useToast();

    const applyProfile = (data) => {
        if (!data) return;
        if (data.businessName) setBusinessName(data.businessName);
        if (data.role) setRole(data.role);
        if (data.tier) setTier(data.tier);
        if (data.trialEndsAt) {
            const daysLeft = Math.max(0, Math.ceil((data.trialEndsAt * 1000 - Date.now()) / 86400000));
            setTrialDaysLeft(daysLeft);
        }
    };

    const fetchProfile = () => {
        client.get('/profile')
            .then(applyProfile)
            .catch(err => console.error("Failed to load profile", err));
    };

    const fetchConnections = () => {
        client.get('/connections')
            .then(data => {
                const conns = Array.isArray(data) ? data : [];
                setConnections(conns);
                setLoading(false);
                fetchAssetSummaries(conns);
            })
            .catch(err => {
                addToast('Failed to load connections. Please refresh.', 'error', fetchConnections);
                setLoading(false);
            });
    };

    // Parallel per-connection summaries; never block the connections list.
    const fetchAssetSummaries = (conns) => {
        Promise.all(conns.map((conn) =>
            client.get(`/assets/summary?connectionId=${conn.id}`)
                .then((data) => (data && data.available ? [conn.id, data] : null))
                .catch(() => null)
        )).then((pairs) => {
            const next = {};
            for (const pair of pairs) {
                if (pair) next[pair[0]] = pair[1];
            }
            if (Object.keys(next).length) {
                setAssetSummaries((prev) => ({ ...prev, ...next }));
            }
        });
    };

    useEffect(() => {
        if (profile) applyProfile(profile);
        else fetchProfile();
    }, [profile]);

    useEffect(() => {
        fetchConnections();
    }, []);

    const handleScan = async (id) => {
        setScanning(prev => ({ ...prev, [id]: true }));
        setScanDone(prev => ({ ...prev, [id]: false }));
        try {
            // Kick off async scan — returns 202 immediately
            await client.post(`/scan/${id}`);

            // Poll scan-status until complete or error
            const poll = async () => {
                const maxAttempts = 60; // 3s × 60 = 3 min max
                for (let i = 0; i < maxAttempts; i++) {
                    await new Promise(r => setTimeout(r, 3000));
                    try {
                        const status = await client.get(`/scan-status/${id}`);
                        if (status.scanStatus === 'complete') {
                            // Update the card with real data
                            setConnections(prev => prev.map(c =>
                                c.id === id
                                    ? {
                                        ...c,
                                        ...(status.complianceScore !== undefined && { complianceScore: status.complianceScore }),
                                        ...(status.lastScan && { lastScan: status.lastScan }),
                                        ...(status.totalAccounts !== undefined && { totalAccounts: status.totalAccounts }),
                                        ...(status.reachableAccounts !== undefined && { reachableAccounts: status.reachableAccounts }),
                                    }
                                    : c
                            ));
                            return 'complete';
                        }
                        if (status.scanStatus === 'error') {
                            return 'error';
                        }
                        // Still scanning — continue polling
                    } catch {
                        // Network blip — keep polling
                    }
                }
                return 'timeout';
            };

            const result = await poll();
            setScanning(prev => ({ ...prev, [id]: false }));

            if (result === 'complete') {
                setScanDone(prev => ({ ...prev, [id]: true }));
                addToast('Scan complete — results updated.', 'success');
                client.get('/connections').then((data) => {
                    const conns = Array.isArray(data) ? data : [];
                    setConnections(conns);
                    fetchAssetSummaries(conns);
                }).catch(() => {});
                setTimeout(() => setScanDone(prev => ({ ...prev, [id]: false })), 2500);
            } else if (result === 'error') {
                addToast('Scan encountered an error. Check CloudWatch logs.', 'error');
            } else {
                addToast('Scan timed out. Refresh the page to check results.', 'error');
            }
        } catch (err) {
            setScanning(prev => ({ ...prev, [id]: false }));
            addToast(`Scan failed: ${err.message || 'Unknown error'}`, 'error', () => handleScan(id));
        }
    };

    const handleRevertAll = async (connId) => {
        setRevertDialog({ open: false, connId: null, connName: '' });
        setReverting(prev => ({ ...prev, [connId]: true }));
        try {
            const revertResult = await unwrapJob(await client.post('/revert-all', { connectionId: connId }));
            if (revertResult.reverted === false) {
                addToast(revertResult.message || 'Nothing to revert.', 'success');
                setReverting(prev => ({ ...prev, [connId]: false }));
                return;
            }
            addToast('Revert complete. Re-scanning...', 'success');
            // Trigger a rescan and poll for updated results
            await client.post(`/scan/${connId}`);
            const maxAttempts = 60;
            for (let i = 0; i < maxAttempts; i++) {
                await new Promise(r => setTimeout(r, 3000));
                try {
                    const status = await client.get(`/scan-status/${connId}`);
                    if (status.scanStatus === 'complete') {
                        setConnections(prev => prev.map(c =>
                            c.id === connId
                                ? {
                                    ...c,
                                    ...(status.complianceScore !== undefined && { complianceScore: status.complianceScore }),
                                    ...(status.lastScan && { lastScan: status.lastScan }),
                                }
                                : c
                        ));
                        addToast('Revert and re-scan complete.', 'success');
                        break;
                    }
                    if (status.scanStatus === 'error') {
                        addToast('Re-scan encountered an error.', 'error');
                        break;
                    }
                } catch { /* keep polling */ }
            }
        } catch (err) {
            addToast(`Revert failed: ${err.message || 'Unknown error'}`, 'error');
        } finally {
            setReverting(prev => ({ ...prev, [connId]: false }));
        }
    };

    if (loading) return <div className="p-4">Loading dashboard...</div>;

    // Global Metrics
    const scannedConnections = connections.filter(c => c.complianceScore !== undefined);
    const avgScore = scannedConnections.length > 0
        ? Math.round(scannedConnections.reduce((sum, c) => sum + (c.complianceScore || 0), 0) / scannedConnections.length)
        : null;
    const worstOrg = scannedConnections.length > 0
        ? scannedConnections.reduce((worst, c) => (!worst || c.complianceScore < worst.complianceScore) ? c : worst, null)
        : null;
    const totalAccounts = connections.reduce((sum, c) => sum + (c.totalAccounts || 0), 0);
    const hasAssetSummary = Object.keys(assetSummaries).length > 0;
    const assetTotals = hasAssetSummary
        ? Object.values(assetSummaries).reduce(
            (acc, s) => ({
                totalResources: acc.totalResources + (s.totalResources || 0),
                uniqueTypes: acc.uniqueTypes + (s.uniqueTypes || 0),
            }),
            { totalResources: 0, uniqueTypes: 0 },
        )
        : null;
    // Column count follows visible tiles so five metrics never wrap as 4+1.
    const metricCount = 3 + (worstOrg ? 1 : 0) + (hasAssetSummary ? 1 : 0);
    const metricsGridClass = {
        3: 'grid-cols-1 sm:grid-cols-3',
        4: 'grid-cols-2 lg:grid-cols-4',
        5: 'grid-cols-2 sm:grid-cols-3 lg:grid-cols-5',
    }[metricCount] || 'grid-cols-2 md:grid-cols-3';

    const exportDashboardCSV = () => {
        const header = 'Organization,Compliance Score,Last Scan,Total Accounts,Reachable Accounts,Control Tower\n';
        const rows = connections.map(c =>
            `"${c.name}",${c.complianceScore ?? 'N/A'},${c.lastScan ? new Date(c.lastScan * 1000).toISOString() : 'Never'},${c.totalAccounts || 0},${c.reachableAccounts || 0},${c.isControlTower ? 'Yes' : 'No'}`
        ).join('\n');
        const blob = new Blob([header + rows], { type: 'text/csv' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `fleetmarshal-dashboard-${new Date().toISOString().slice(0, 10)}.csv`;
        a.click();
        URL.revokeObjectURL(url);
    };

    return (
        <>
            {/* Revert All Confirmation Dialog */}
            <AlertDialog
                open={revertDialog.open}
                onClose={() => setRevertDialog({ open: false, connId: null, connName: '' })}
                onConfirm={() => handleRevertAll(revertDialog.connId)}
                title="⚠️ Revert ALL Remediations"
                description={`This will revert ALL applied remediations for "${revertDialog.connName}" back to their pre-remediation state. All security fixes will be undone.`}
                confirmLabel="Revert All"
                cancelLabel="Cancel"
                variant="destructive"
            />

            <div className="container mx-auto p-4">
                <div className="flex justify-between items-center mb-6">
                    <div className="flex items-center gap-4">
                        <h1 className="text-3xl font-bold">
                            {businessName ? `${businessName} Dashboard` : 'Security Compliance Dashboard'}
                        </h1>
                        {tier === 'free_trial' && isBillingEnabled() && (
                            <Link
                                to="/billing"
                                className="inline-flex items-center gap-1.5 px-3 py-1 text-xs font-semibold rounded-full bg-amber-100 text-amber-800 hover:bg-amber-200 transition-colors"
                            >
                                ⏱ Free Trial{trialDaysLeft !== null && ` — ${trialDaysLeft}d left`}
                                <span className="text-amber-600">Upgrade →</span>
                            </Link>
                        )}
                    </div>
                    {connections.length > 0 && (
                        <button
                            onClick={exportDashboardCSV}
                            className="text-sm px-3 py-1.5 border border-gray-300 rounded-md text-gray-600 hover:bg-gray-50"
                        >
                            ↓ Export CSV
                        </button>
                    )}
                </div>

                {/* Global Metrics Bar — column count follows visible tiles so 5 never wrap as 4+1 */}
                {scannedConnections.length > 0 && (
                    <div
                        className={`grid ${metricsGridClass} gap-3 mb-6`}
                        data-testid="dashboard-metrics"
                        data-metric-count={metricCount}
                    >
                        <div className="bg-white rounded-lg shadow p-3 sm:p-4 text-center min-w-0">
                            <span className="block text-xs text-gray-500 uppercase tracking-wider">Avg Compliance</span>
                            <span className={`text-2xl sm:text-3xl font-bold ${avgScore >= 90 ? 'text-green-600' : avgScore >= 70 ? 'text-orange-500' : 'text-red-500'}`}>
                                {avgScore}%
                            </span>
                        </div>
                        <div className="bg-white rounded-lg shadow p-3 sm:p-4 text-center min-w-0">
                            <span className="block text-xs text-gray-500 uppercase tracking-wider">Organizations</span>
                            <span className="text-2xl sm:text-3xl font-bold text-gray-900">{connections.length}</span>
                        </div>
                        <div className="bg-white rounded-lg shadow p-3 sm:p-4 text-center min-w-0">
                            <span className="block text-xs text-gray-500 uppercase tracking-wider">Total Accounts</span>
                            <span className="text-2xl sm:text-3xl font-bold text-gray-900">{totalAccounts}</span>
                        </div>
                        {worstOrg && (
                            <div className="bg-white rounded-lg shadow p-3 sm:p-4 text-center border-l-4 border-red-400 min-w-0">
                                <span className="block text-xs text-gray-500 uppercase tracking-wider">Needs Attention</span>
                                <span className="text-base sm:text-lg font-bold text-red-600 truncate block" title={worstOrg.name}>{worstOrg.name}</span>
                                <span className="text-xs text-gray-500">{worstOrg.complianceScore}% compliant</span>
                            </div>
                        )}
                        {assetTotals && (
                            <div className="bg-white rounded-lg shadow p-3 sm:p-4 text-center border-l-4 border-blue-400 min-w-0">
                                <span className="block text-xs text-gray-500 uppercase tracking-wider">Total Resources</span>
                                <span className="text-2xl sm:text-3xl font-bold text-blue-600">{assetTotals.totalResources.toLocaleString()}</span>
                                <span className="text-xs text-gray-500 block">{assetTotals.uniqueTypes} types</span>
                            </div>
                        )}
                    </div>
                )}

                {connections.length === 0 ? (
                    <div className="bg-white p-8 rounded-lg shadow text-center">
                        <p className="text-gray-500 mb-4">No AWS Organizations connected.</p>
                        <Link to="/onboarding" className="text-indigo-600 font-semibold hover:text-indigo-800">
                            Add your first organization &rarr;
                        </Link>
                    </div>
                ) : (
                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
                        {connections.map(conn => (
                            <div key={conn.id} className="bg-white rounded-lg shadow hover:shadow-lg transition-shadow duration-200 overflow-hidden">
                                <div className="p-6">
                                    <div className="flex justify-between items-start mb-4">
                                        <h2 className="text-xl font-bold text-gray-900 truncate">{conn.name}</h2>
                                        <div className="flex gap-1 flex-shrink-0">
                                            {conn.isDemo && (
                                                <span className="bg-amber-100 text-amber-800 text-xs px-2 py-1 rounded-full">Demo</span>
                                            )}
                                            {conn.isControlTower ? (
                                                <span className="bg-purple-100 text-purple-800 text-xs px-2 py-1 rounded-full">Control Tower</span>
                                            ) : (
                                                <span className="bg-gray-100 text-gray-800 text-xs px-2 py-1 rounded-full">Standard</span>
                                            )}
                                        </div>
                                    </div>

                                    <div className="flex items-center justify-between mb-6">
                                        <div className="text-center">
                                            <span className="block text-sm text-gray-500">Compliance</span>
                                            <span className={`text-3xl font-bold ${conn.complianceScore === undefined ? 'text-gray-400' :
                                                conn.complianceScore >= 90 ? 'text-green-600' :
                                                    conn.complianceScore >= 70 ? 'text-orange-500' : 'text-red-500'
                                                }`}>
                                                {conn.complianceScore !== undefined ? `${conn.complianceScore}%` : 'N/A'}
                                            </span>
                                        </div>
                                        <div className="text-right">
                                            <span className="block text-sm text-gray-500">Last Scan</span>
                                            <span className="text-sm font-medium">
                                                {conn.lastScan ? new Date(conn.lastScan * 1000).toLocaleDateString() : 'Never'}
                                            </span>
                                            <span className="block text-xs text-gray-400">
                                                {conn.lastScan ? new Date(conn.lastScan * 1000).toLocaleTimeString() : ''}
                                            </span>
                                        </div>
                                    </div>

                                    {(conn.totalAccounts !== undefined) && (
                                        <div className="mb-4 text-xs text-gray-500 bg-gray-50 p-2 rounded flex justify-between">
                                            <span>Accounts Found: {conn.totalAccounts}</span>
                                            <span className={conn.reachableAccounts < conn.totalAccounts ? "text-orange-600 font-bold" : "text-green-600 font-bold"}>
                                                {conn.reachableAccounts} Reachable
                                            </span>
                                        </div>
                                    )}

                                    {assetSummaries[conn.id] && (
                                        <div className="mb-4 text-xs text-gray-500 bg-blue-50 p-2 rounded flex justify-between items-center">
                                            <span>📦 {assetSummaries[conn.id].totalResources.toLocaleString()} Resources</span>
                                            <span className="text-blue-600 font-bold">{assetSummaries[conn.id].uniqueTypes} Types</span>
                                        </div>
                                    )}

                                    <div className="flex space-x-3">
                                        <button
                                            onClick={() => handleScan(conn.id)}
                                            disabled={scanning[conn.id] || scanDone[conn.id]}
                                            className={`flex-1 py-2 px-4 border border-transparent rounded-md shadow-sm text-sm font-medium text-white transition-colors duration-200 ${scanDone[conn.id] ? 'bg-green-500 cursor-default' :
                                                scanning[conn.id] ? 'bg-indigo-400 cursor-not-allowed' : 'bg-indigo-600 hover:bg-indigo-700'
                                                } focus:outline-none`}
                                        >
                                            {scanDone[conn.id] ? '\u2713 Complete' :
                                                scanning[conn.id] ? (
                                                    <span className="flex items-center justify-center gap-2">
                                                        <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24" fill="none">
                                                            <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                                                            <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                                                        </svg>
                                                        Scanning…
                                                    </span>
                                                ) : 'Scan Now'}
                                        </button>
                                        <Link
                                            to={`/details/${conn.id}`}
                                            className="flex-1 py-2 px-4 border border-gray-300 rounded-md shadow-sm text-sm font-medium text-gray-700 bg-white hover:bg-gray-50 focus:outline-none text-center"
                                        >
                                            Details
                                        </Link>
                                        {conn.isDemo && role === 'Admin' && (
                                            <button
                                                onClick={() => setRevertDialog({ open: true, connId: conn.id, connName: conn.name })}
                                                disabled={reverting[conn.id]}
                                                className={`py-2 px-3 border rounded-md shadow-sm text-sm font-medium transition-colors duration-200 focus:outline-none ${reverting[conn.id]
                                                    ? 'border-orange-300 text-orange-400 cursor-not-allowed'
                                                    : 'border-orange-400 text-orange-600 hover:bg-orange-50'
                                                    }`}
                                                title="Revert all remediations for this demo org"
                                            >
                                                {reverting[conn.id] ? '↩ Reverting…' : '↩ Revert All'}
                                            </button>
                                        )}
                                    </div>
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </div>
            <ToastContainer />
        </>
    );
};

export default Dashboard;
