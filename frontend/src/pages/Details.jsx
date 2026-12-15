import React, { useEffect, useState, useMemo, useContext } from 'react';
import { useParams, Link } from 'react-router-dom';
import { client } from '../api/client';
import { unwrapJob, waitForScan } from '../api/jobs';
import { useToast } from '../components/Toast';
import AlertDialog from '../components/AlertDialog';
import { ProfileContext } from '../App';
import PolicyCart from '../components/PolicyCart';
import PipelineStatus from '../components/PipelineStatus';
import OrgTree from '../components/OrgTree';
import { isScanOnly } from '../policyAutomation';
import { isBillingEnabled } from '../billingFlag';

const Details = () => {
    const { id } = useParams();
    const [scanData, setScanData] = useState(null);
    const [approvedSettings, setApprovedSettings] = useState([]);
    const [loading, setLoading] = useState(true);
    const [role, setRole] = useState(null);
    const profile = useContext(ProfileContext);
    const isTrial = !profile?.tier || profile?.tier === 'free_trial';

    // Upgrade modal state
    const [upgradeModal, setUpgradeModal] = useState(false);

    const [sortConfig, setSortConfig] = useState({ key: 'name', direction: 'ascending' });
    const [remediationLog, setRemediationLog] = useState(null);
    const [isFixing, setIsFixing] = useState(false);
    const [isPreviewing, setIsPreviewing] = useState(false);
    const [previewData, setPreviewData] = useState(null);
    const [expandedRows, setExpandedRows] = useState({});
    const { addToast, ToastContainer } = useToast();

    // Confirmation dialog state
    const [confirmDialog, setConfirmDialog] = useState({ open: false, settingId: null, settingName: '' });

    // Search & Filter
    const [searchQuery, setSearchQuery] = useState('');
    const [filterCategory, setFilterCategory] = useState('All');
    const [filterStatus, setFilterStatus] = useState('All');

    // Audit Log
    const [auditLog, setAuditLog] = useState([]);

    // Scan History / Trends
    const [scanHistory, setScanHistory] = useState([]);

    // Snapshots for revert
    const [snapshots, setSnapshots] = useState([]);

    // Revert confirmation dialog state
    const [revertDialog, setRevertDialog] = useState({ open: false, settingId: null, settingName: '' });
    const [isReverting, setIsReverting] = useState(false);

    // Revert All dialog state
    const [revertAllDialog, setRevertAllDialog] = useState(false);
    const [isRevertingAll, setIsRevertingAll] = useState(false);

    // Connection data (for isDemo flag)
    const [connectionData, setConnectionData] = useState(null);
    const [inventoryMeta, setInventoryMeta] = useState(null);
    const [isCapturingInventory, setIsCapturingInventory] = useState(false);
    const [pipelineRefresh, setPipelineRefresh] = useState(0);

    // New State for Org Details
    const [activeTab, setActiveTab] = useState('compliance');
    const [orgData, setOrgData] = useState(null);

    // Asset Inventory (CloudAuditor integration)
    const [assetData, setAssetData] = useState(null);
    const [assetLoading, setAssetLoading] = useState(false);
    const [reportLoading, setReportLoading] = useState(false);

    useEffect(() => {
        const fetchData = async () => {
            try {
                if (profile?.role) {
                    setRole(profile.role);
                } else {
                    client.get('/profile').then(p => setRole(p.role)).catch(e => console.error(e));
                }

                // Fetch latest scan results
                const scanJson = await client.get(`/scan/${id}`);
                setScanData(scanJson);

                // Catalog is required for names/categories. Isolate it so a
                // failed /settings fetch cannot leave the table at 0 of 0
                // while the scan header still shows a score.
                let settingsJson = [];
                try {
                    const fetched = await client.get('/settings');
                    if (Array.isArray(fetched)) settingsJson = fetched;
                } catch (settingsErr) {
                    console.error('Failed to load approved settings catalog', settingsErr);
                }
                if (settingsJson.length === 0 && Array.isArray(scanJson?.details) && scanJson.details.length > 0) {
                    settingsJson = scanJson.details.map((d) => ({
                        id: d.id,
                        name: d.name || d.id,
                        category: d.category,
                        severity: d.severity,
                        description: d.description,
                    }));
                }
                setApprovedSettings(settingsJson);

                // Fetch Org Details (Parallel or Lazy? doing parallel for simplicity)
                client.get(`/organization/${id}`).then(d => setOrgData(d)).catch(e => {
                    console.warn("Org details fetch failed", e);
                    setOrgData({ error: e.message || 'Failed to load organization details' });
                });

                // Fetch applied snapshots for revert buttons
                client.get(`/snapshots/${id}`).then(s => {
                    const list = Array.isArray(s) ? s : (s && Array.isArray(s.snapshots) ? s.snapshots : []);
                    setSnapshots(list);
                }).catch(e => console.warn("Snapshots fetch failed", e));

                // Fetch connection data to check isDemo flag
                client.get('/connections').then(conns => {
                    const match = (Array.isArray(conns) ? conns : []).find(c => c.id === id);
                    if (match) setConnectionData(match);
                }).catch(e => console.warn("Connection fetch failed", e));

                // Original-state inventory summary (404 = not captured yet)
                client.get(`/inventory/${id}`).then(inv => setInventoryMeta(inv)).catch(err => {
                    if (err?.status === 404) setInventoryMeta(null);
                    else console.warn('Inventory fetch failed', err);
                });

                setLoading(false);
            } catch (err) {
                console.error(err);
                setLoading(false);
            }
        };
        fetchData();
    }, [id]);

    // Merge scan results with setting definitions
    const rows = (Array.isArray(approvedSettings) ? approvedSettings : []).map(setting => {
        // Find result for this setting ID
        const result = scanData && scanData.details ? scanData.details.find(r => r.id === setting.id) : null;
        return {
            ...setting,
            status: result ? result.status : 'Unknown',
            findings: result ? (result.findings || []) : []
        };
    });

    const toggleRow = (id) => {
        setExpandedRows(prev => ({ ...prev, [id]: !prev[id] }));
    };

    // Unique categories for filter dropdown
    const categories = useMemo(() => {
        const cats = [...new Set(rows.map(r => r.category).filter(Boolean))];
        return ['All', ...cats.sort()];
    }, [rows]);

    const sortedRows = useMemo(() => {
        let items = [...rows];

        // Apply filters
        if (searchQuery) {
            const q = searchQuery.toLowerCase();
            items = items.filter(r =>
                (r.name && r.name.toLowerCase().includes(q)) ||
                (r.description && r.description.toLowerCase().includes(q)) ||
                (r.id && r.id.toLowerCase().includes(q))
            );
        }
        if (filterCategory !== 'All') {
            items = items.filter(r => r.category === filterCategory);
        }
        if (filterStatus !== 'All') {
            items = items.filter(r => r.status === filterStatus);
        }

        // Sort
        if (sortConfig !== null) {
            items.sort((a, b) => {
                if (a[sortConfig.key] < b[sortConfig.key]) {
                    return sortConfig.direction === 'ascending' ? -1 : 1;
                }
                if (a[sortConfig.key] > b[sortConfig.key]) {
                    return sortConfig.direction === 'ascending' ? 1 : -1;
                }
                return 0;
            });
        }
        return items;
    }, [rows, sortConfig, searchQuery, filterCategory, filterStatus]);

    if (loading) return <div className="p-4">Loading details...</div>;

    if (!scanData || !scanData.details) return (
        <div className="container mx-auto p-4">
            <Link to="/" className="text-indigo-600 hover:text-indigo-800 mb-4 inline-block">&larr; Back to Dashboard</Link>
            <div className="bg-yellow-50 border-l-4 border-yellow-400 p-4">
                <p className="text-yellow-700">No scan data found for this organization. Please run a scan from the Dashboard.</p>
            </div>
        </div>
    );

    const requestSort = (key) => {
        let direction = 'ascending';
        if (sortConfig && sortConfig.key === key && sortConfig.direction === 'ascending') {
            direction = 'descending';
        }
        setSortConfig({ key, direction });
    };

    const getSortIndicator = (name) => {
        if (!sortConfig || sortConfig.key !== name) {
            return <span className="ml-1 text-gray-400">↕</span>;
        }
        return sortConfig.direction === 'ascending' ? <span className="ml-1">↑</span> : <span className="ml-1">↓</span>;
    };

    const exportDetailsCSV = () => {
        const header = 'Setting ID,Name,Category,Severity,Status\n';
        const csvRows = sortedRows.map(r =>
            `"${r.id}","${r.name}","${r.category}","${r.severity}","${r.status}"`
        ).join('\n');
        const blob = new Blob([header + csvRows], { type: 'text/csv' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `compliance-details-${id}-${new Date().toISOString().slice(0, 10)}.csv`;
        a.click();
        URL.revokeObjectURL(url);
    };

    const fetchAuditLog = async () => {
        try {
            const data = await client.get(`/audit?connectionId=${id}`);
            setAuditLog(Array.isArray(data) ? data : (data.items || []));
        } catch (err) {
            console.error('Failed to fetch audit log:', err);
        }
    };

    const fetchScanHistory = async () => {
        try {
            const data = await client.get(`/scan-history/${id}?limit=20`);
            setScanHistory(data.history || []);
        } catch (err) {
            console.error('Failed to fetch scan history:', err);
        }
    };

    const fetchAssets = async () => {
        if (assetData) return; // Already loaded
        setAssetLoading(true);
        try {
            const [summary, byType] = await Promise.all([
                client.get(`/assets/summary?connectionId=${id}`),
                client.get(`/assets/by-type?connectionId=${id}`),
            ]);
            setAssetData({
                summary: summary.available ? summary : null,
                types: byType.available ? byType.types : [],
            });
        } catch (err) {
            console.error('Failed to fetch asset data:', err);
            setAssetData({ summary: null, types: [] });
        } finally {
            setAssetLoading(false);
        }
    };

    const handleDownloadReport = async () => {
        setReportLoading(true);
        try {
            const result = await unwrapJob(await client.post('/assets/report', { connectionId: id }));
            if (result.fileContent) {
                // API returns file content inline as base64 — decode and download.
                // This avoids all cross-origin issues since the data comes from our API.
                const bytes = Uint8Array.from(atob(result.fileContent), c => c.charCodeAt(0));
                const blob = new Blob([bytes], {
                    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                });
                const url = URL.createObjectURL(blob);
                const a = document.createElement('a');
                a.href = url;
                a.download = result.fileName || `FleetMarshal_Assets_${new Date().toISOString().slice(0, 10)}.xlsx`;
                document.body.appendChild(a);
                a.click();
                document.body.removeChild(a);
                setTimeout(() => URL.revokeObjectURL(url), 10000);
                addToast(`Report ready — ${result.resourceCount} resources`, 'success');
            } else if (result.downloadUrl) {
                // Fallback: open presigned URL directly
                window.open(result.downloadUrl, '_blank');
                addToast(`Report ready — ${result.resourceCount} resources`, 'success');
            } else {
                addToast('Report generation failed', 'error');
            }
        } catch (err) {
            addToast(err.message || 'Failed to generate report', 'error');
        } finally {
            setReportLoading(false);
        }
    };

    // Simple SVG line chart component
    const TrendChart = ({ data }) => {
        if (!data || data.length < 2) return <p className="text-gray-500 text-sm">Not enough scan data for a trend chart. At least 2 scans are needed.</p>;
        const sorted = [...data].sort((a, b) => a.timestamp - b.timestamp);
        const w = 600, h = 200, pad = 40;
        const minT = sorted[0].timestamp, maxT = sorted[sorted.length - 1].timestamp;
        const tRange = maxT - minT || 1;
        const points = sorted.map(d => ({
            x: pad + ((d.timestamp - minT) / tRange) * (w - pad * 2),
            y: pad + (1 - d.score / 100) * (h - pad * 2),
            score: d.score,
            date: new Date(d.timestamp * 1000).toLocaleDateString(),
            type: d.scanType
        }));
        const pathD = points.map((p, i) => `${i === 0 ? 'M' : 'L'} ${p.x} ${p.y}`).join(' ');
        return (
            <svg viewBox={`0 0 ${w} ${h}`} className="w-full max-w-2xl mx-auto">
                {/* Grid lines */}
                {[0, 25, 50, 75, 100].map(v => {
                    const y = pad + (1 - v / 100) * (h - pad * 2);
                    return <g key={v}>
                        <line x1={pad} y1={y} x2={w - pad} y2={y} stroke="#e5e7eb" strokeWidth="1" />
                        <text x={pad - 5} y={y + 4} textAnchor="end" fontSize="10" fill="#9ca3af">{v}%</text>
                    </g>;
                })}
                {/* Threshold line */}
                <line x1={pad} y1={pad + (1 - 80 / 100) * (h - pad * 2)} x2={w - pad} y2={pad + (1 - 80 / 100) * (h - pad * 2)} stroke="#f59e0b" strokeWidth="1" strokeDasharray="4" />
                {/* Line */}
                <path d={pathD} fill="none" stroke="#4f46e5" strokeWidth="2" />
                {/* Points */}
                {points.map((p, i) => (
                    <g key={i}>
                        <circle cx={p.x} cy={p.y} r="4" fill={p.score >= 90 ? '#16a34a' : p.score >= 70 ? '#f59e0b' : '#dc2626'} stroke="white" strokeWidth="1" />
                        <title>{p.date}: {p.score}% ({p.type})</title>
                    </g>
                ))}
                {/* X-axis labels (first and last) */}
                <text x={points[0].x} y={h - 5} textAnchor="middle" fontSize="10" fill="#9ca3af">{points[0].date}</text>
                <text x={points[points.length - 1].x} y={h - 5} textAnchor="middle" fontSize="10" fill="#9ca3af">{points[points.length - 1].date}</text>
            </svg>
        );
    };

    // Phase 1: Open the confirmation dialog
    const handleFixRequest = (settingId) => {
        if (isScanOnly(settingId)) {
            return;
        }
        // Tier gate: block free trial users at the UI level
        if (isTrial) {
            setUpgradeModal(true);
            return;
        }
        const setting = approvedSettings.find(s => s.id === settingId);
        setConfirmDialog({
            open: true,
            settingId,
            settingName: setting ? setting.name : settingId,
        });
    };

    // Phase 2: Execute remediation after user confirms
    const handleFixConfirm = async () => {
        const settingId = confirmDialog.settingId;
        setConfirmDialog({ open: false, settingId: null, settingName: '' });

        setIsFixing(true);
        setRemediationLog(null);

        const addLog = (msg, status = 'INFO') => {
            setRemediationLog(prev => {
                const newLog = prev ? [...prev] : [];
                newLog.push({ message: msg, status, timestamp: Date.now() / 1000 });
                return newLog;
            });
        };

        try {
            const response = await unwrapJob(
                await client.post('/remediate', { connectionId: id, settingId }),
                {
                    onUpdate: (job) => {
                        if (job.executionLog) setRemediationLog(job.executionLog);
                    },
                }
            );

            if (response.executionLog) {
                setRemediationLog(response.executionLog);
            }
        } catch (err) {
            console.error(err);
            if (err.body && err.body.executionLog) {
                setRemediationLog(err.body.executionLog);
            }
            addToast(err.message || 'Remediation failed', 'error', () => handleFixRequest(settingId));
            setIsFixing(false);
            return;
        }

        // --- Auto Rescan ---
        try {
            addLog("Remediation finished. Initiating post-fix scan...", "INFO");
            await client.post(`/scan/${id}`);
            await waitForScan(id);

            // Re-fetch scan data + snapshots so the page reflects the post-fix state
            const updatedScan = await client.get(`/scan/${id}`, { fresh: true });
            setScanData(updatedScan);
            client.get(`/snapshots/${id}`).then(s => setSnapshots(Array.isArray(s) ? s : [])).catch(() => { });

            addLog("Scan complete. Verification finished.", "SUCCESS");
        } catch (scanErr) {
            console.error('Post-remediation scan failed:', scanErr);
            addLog("Post-fix scan failed. Please click 'Scan' to refresh manually.", "WARNING");
        }
    };

    const closeLogModal = () => {
        setRemediationLog(null);
        setPreviewData(null);
        setIsFixing(false);
        setIsPreviewing(false);
        setIsReverting(false);
        // Refresh data on close
        window.location.reload();
    };

    const handlePreview = async (settingId) => {
        setIsFixing(true);
        setIsPreviewing(true);
        setPreviewData(null);
        try {
            const response = await unwrapJob(
                await client.post('/remediate', {
                    connectionId: id, settingId, dryRun: true
                }),
                {
                    onUpdate: (job) => {
                        if (job.executionLog) setRemediationLog(job.executionLog);
                    },
                }
            );
            setPreviewData(response.preview || []);
            setRemediationLog(response.executionLog || []);
        } catch (err) {
            addToast(err.message || 'Preview failed', 'error', () => handlePreview(settingId));
            setIsFixing(false);
            setIsPreviewing(false);
        }
    };

    const handleImpact = async (settingId) => {
        setIsFixing(true);
        setIsPreviewing(true);
        setPreviewData(null);
        try {
            const response = await unwrapJob(await client.get(`/impact/${id}/${settingId}`));
            setPreviewData(response.findings || []);
            setRemediationLog([{
                message: `Impact assessment: ${response.totalAccounts} accounts, ${response.assessedAccounts} with findings`,
                status: 'INFO',
                timestamp: Date.now() / 1000
            }]);
        } catch (err) {
            addToast(err.message || 'Impact assessment failed', 'error', () => handleImpact(settingId));
            setIsFixing(false);
            setIsPreviewing(false);
        }
    };

    // --- Revert ---
    const hasAppliedSnapshot = (settingId) => {
        return snapshots.some(s => s.settingId === settingId && s.status === 'applied');
    };

    const handleRevertRequest = (settingId) => {
        if (isTrial) {
            setUpgradeModal(true);
            return;
        }
        const setting = approvedSettings.find(s => s.id === settingId);
        setRevertDialog({
            open: true,
            settingId,
            settingName: setting ? setting.name : settingId,
        });
    };

    const handleRevertConfirm = async () => {
        const settingId = revertDialog.settingId;
        setRevertDialog({ open: false, settingId: null, settingName: '' });

        setIsReverting(true);
        setIsFixing(true);
        setRemediationLog(null);

        try {
            const response = await unwrapJob(
                await client.post('/revert', { connectionId: id, settingId }),
                {
                    onUpdate: (job) => {
                        if (job.executionLog) setRemediationLog(job.executionLog);
                    },
                }
            );

            if (response.executionLog) {
                setRemediationLog(response.executionLog);
            }

            // Auto Rescan after revert
            const addLog = (msg, status = 'INFO') => {
                setRemediationLog(prev => {
                    const newLog = prev ? [...prev] : [];
                    newLog.push({ message: msg, status, timestamp: Date.now() / 1000 });
                    return newLog;
                });
            };

            addLog('Revert finished. Initiating post-revert scan...', 'INFO');
            await client.post(`/scan/${id}`);
            await waitForScan(id);
            addLog('Scan complete. Verification finished.', 'SUCCESS');
        } catch (err) {
            console.error(err);
            if (err.body && err.body.executionLog) {
                setRemediationLog(err.body.executionLog);
            }
            addToast(err.message || 'Revert failed', 'error', () => handleRevertRequest(settingId));
            setIsFixing(false);
            setIsReverting(false);
        }
    };

    // --- Revert All handler (demo orgs only) ---
    const hasAppliedSnapshots = snapshots.some(s => s.status === 'applied');

    const handleRevertAll = async () => {
        setRevertAllDialog(false);
        setIsRevertingAll(true);
        setIsFixing(true);
        setRemediationLog(null);

        try {
            const response = await unwrapJob(
                await client.post('/revert-all', { connectionId: id }),
                {
                    onUpdate: (job) => {
                        if (job.executionLog) setRemediationLog(job.executionLog);
                    },
                }
            );

            if (response.executionLog) {
                setRemediationLog(response.executionLog);
            }

            const addLog = (msg, status = 'INFO') => {
                setRemediationLog(prev => {
                    const newLog = prev ? [...prev] : [];
                    newLog.push({ message: msg, status, timestamp: Date.now() / 1000 });
                    return newLog;
                });
            };

            addLog(`Reverted ${response.revertedCount}/${response.totalApplied} settings. Re-scanning...`, 'SUCCESS');
            await client.post(`/scan/${id}`);
            await waitForScan(id);
            addLog('Re-scan complete. All settings should now reflect pre-remediation state.', 'SUCCESS');

            // Refresh snapshots
            client.get(`/snapshots/${id}`).then(s => setSnapshots(Array.isArray(s) ? s : []));
        } catch (err) {
            console.error(err);
            addToast(err.message || 'Revert All failed', 'error');
        } finally {
            setIsRevertingAll(false);
            setIsFixing(false);
        }
    };

    return (
        <>
            {/* Confirmation AlertDialog */}
            <AlertDialog
                open={confirmDialog.open}
                onClose={() => setConfirmDialog({ open: false, settingId: null, settingName: '' })}
                onConfirm={handleFixConfirm}
                title="Confirm Auto Remediation"
                description={`This will automatically remediate "${confirmDialog.settingName}" across all member accounts. This action may modify AWS resources and cannot be easily undone.`}
                confirmLabel="Continue"
                cancelLabel="Cancel"
                variant="destructive"
            />

            {/* Revert Confirmation AlertDialog */}
            <AlertDialog
                open={revertDialog.open}
                onClose={() => setRevertDialog({ open: false, settingId: null, settingName: '' })}
                onConfirm={handleRevertConfirm}
                title="⚠️ Confirm Revert"
                description={`This will revert "${revertDialog.settingName}" to its pre-remediation state across all member accounts. This will intentionally reduce security posture. Are you sure?`}
                confirmLabel="Revert"
                cancelLabel="Cancel"
                variant="destructive"
            />

            {/* Revert All Confirmation AlertDialog */}
            <AlertDialog
                open={revertAllDialog}
                onClose={() => setRevertAllDialog(false)}
                onConfirm={handleRevertAll}
                title="⚠️ Revert ALL Remediations"
                description="This will revert ALL applied remediations for this organization back to their pre-remediation state. All security fixes will be undone. This is typically used to reset a demo environment."
                confirmLabel={isRevertingAll ? 'Reverting...' : 'Revert All'}
                cancelLabel="Cancel"
                variant="destructive"
            />

            {/* Upgrade Required Modal */}
            {upgradeModal && isBillingEnabled() && (
                <div className="fixed inset-0 bg-gray-600 bg-opacity-75 flex items-center justify-center z-50">
                    <div className="bg-white rounded-xl shadow-2xl p-8 max-w-md w-full text-center">
                        <div className="text-5xl mb-4">🔒</div>
                        <h2 className="text-xl font-bold text-gray-900 mb-2">Upgrade to Pro</h2>
                        <p className="text-gray-600 mb-6">
                            Auto-remediation and revert are available on the <span className="font-semibold text-indigo-600">Pro plan</span>.
                        </p>
                        <div className="flex gap-3 justify-center">
                            <button
                                onClick={() => setUpgradeModal(false)}
                                className="px-6 py-2 bg-gray-200 text-gray-700 rounded-md hover:bg-gray-300 font-medium text-sm"
                            >
                                Maybe Later
                            </button>
                            <button
                                onClick={async () => {
                                    try {
                                        const data = await client.post('/billing/subscribe', {});
                                        if (data.checkoutUrl) window.location.href = data.checkoutUrl;
                                    } catch (err) {
                                        showToast('Failed to start checkout. Please try from the Billing page.', 'error');
                                        setUpgradeModal(false);
                                    }
                                }}
                                className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 font-medium text-sm"
                            >
                                Upgrade Now
                            </button>
                        </div>
                    </div>
                </div>
            )}


            <div className="container mx-auto p-4 relative">
                {/* Remediation Log Modal */}
                {(isFixing || remediationLog) && (
                    <div className="fixed inset-0 bg-gray-600 bg-opacity-75 flex items-center justify-center z-50">
                        <div className="bg-white rounded-lg shadow-xl p-6 w-full max-w-2xl max-h-[80vh] flex flex-col">
                            <h3 className="text-lg font-bold mb-4">
                                {isPreviewing
                                    ? (previewData ? "Preview / Impact Assessment" : "Preparing Preview")
                                    : previewData
                                        ? "Preview / Impact Assessment"
                                        : remediationLog
                                            ? (isReverting ? "Revert Report" : "Remediation Report")
                                            : (isReverting ? "Reverting..." : "Remediating...")}
                            </h3>

                            {!remediationLog ? (
                                <div className="flex flex-col items-center justify-center p-8">
                                    <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-indigo-600 mb-4"></div>
                                    <p className="text-gray-600">Please wait, this may take a few seconds...</p>
                                </div>
                            ) : (
                                <div className="flex-1 overflow-y-auto border rounded bg-gray-50 p-4 font-mono text-sm mb-4">
                                    {remediationLog.map((entry, idx) => (
                                        <div key={idx} className={`mb-1 ${entry.status === 'ERROR' ? 'text-red-600 font-bold' :
                                            entry.status === 'SUCCESS' ? 'text-green-600' :
                                                entry.status === 'WARNING' ? 'text-orange-600' : 'text-gray-700'
                                            }`}>
                                            <span className="text-xs text-gray-400 mr-2">[{new Date(entry.timestamp * 1000).toLocaleTimeString()}]</span>
                                            [{entry.status}] {entry.message}
                                        </div>
                                    ))}
                                </div>
                            )}

                            {/* Preview / Impact Data */}
                            {previewData && previewData.length > 0 && (
                                <div className="border rounded bg-blue-50 p-4 mb-4 overflow-y-auto max-h-60">
                                    <h4 className="text-sm font-bold text-blue-800 mb-2">Findings</h4>
                                    {previewData.map((item, idx) => (
                                        <div key={idx} className="text-sm mb-3 border-b border-blue-100 pb-3">
                                            {item.accountId && <span className="font-mono text-xs">[{item.accountId}] {item.accountName} — </span>}
                                            {item.action && <span className="text-blue-700">{item.action}</span>}
                                            {item.impact && <span className="text-blue-700">{item.impact}</span>}
                                            {item.error && <span className="text-red-600">{item.error}</span>}
                                            {item.message && <span className="text-gray-700">{item.message}</span>}
                                            {item.affected && <div className="text-xs text-gray-600 mt-1">{item.affected.length} resource(s)</div>}
                                            {item.resources && <div className="text-xs text-gray-600 mt-1">{item.resources.length} resource(s)</div>}
                                            {item.affectedRegions && <div className="text-xs text-gray-600 mt-1">Regions: {item.affectedRegions.join(', ')}</div>}
                                            {item.count != null && <div className="text-xs text-gray-600 mt-1">{item.count} item(s) affected</div>}
                                            {item.findings && item.findings.length > 0 && (
                                                <ul className="mt-1 text-xs text-gray-600 list-disc pl-4 max-h-32 overflow-y-auto">
                                                    {item.findings.slice(0, 30).map((f, fi) => (
                                                        <li key={fi}>{f}</li>
                                                    ))}
                                                </ul>
                                            )}

                                            {/* EBS Volume Details */}
                                            {item.volumeDetails && item.volumeDetails.length > 0 && (
                                                <div className="mt-2 bg-white rounded border border-blue-200 p-2">
                                                    <div className="text-xs font-semibold text-gray-700 mb-1">
                                                        📊 Volume Inventory ({item.totalVolumes} total, {item.unencryptedVolumes} unencrypted)
                                                    </div>
                                                    <div className="grid grid-cols-3 gap-1 text-xs">
                                                        <div className="font-semibold text-gray-500">Region</div>
                                                        <div className="font-semibold text-gray-500">Volumes</div>
                                                        <div className="font-semibold text-gray-500">Unencrypted</div>
                                                        {item.volumeDetails.map((vd, vIdx) => (
                                                            <React.Fragment key={vIdx}>
                                                                <div className="font-mono text-gray-700">{vd.region}</div>
                                                                <div className="text-gray-700">{vd.totalVolumes}</div>
                                                                <div className={vd.unencryptedVolumes > 0 ? "text-orange-600 font-semibold" : "text-green-600"}>{vd.unencryptedVolumes}</div>
                                                            </React.Fragment>
                                                        ))}
                                                    </div>
                                                </div>
                                            )}

                                            {/* Guidance */}
                                            {item.guidance && (
                                                <div className="mt-2 text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded p-2">
                                                    ⚠️ {item.guidance}
                                                </div>
                                            )}

                                            {/* AWS Documentation Link */}
                                            {item.awsDocUrl && (
                                                <div className="mt-1">
                                                    <a href={item.awsDocUrl} target="_blank" rel="noopener noreferrer"
                                                        className="text-xs text-indigo-600 hover:text-indigo-800 underline">
                                                        📖 AWS Documentation{item.awsDocLabel ? `: ${item.awsDocLabel}` : ''}
                                                    </a>
                                                </div>
                                            )}
                                        </div>
                                    ))}
                                </div>
                            )}


                            <div className="mt-auto text-right">
                                {(remediationLog || previewData) && (
                                    <>
                                        <button
                                            onClick={() => {
                                                let text = '';
                                                if (remediationLog && remediationLog.length > 0) {
                                                    text += remediationLog.map(e => `[${new Date(e.timestamp * 1000).toLocaleTimeString()}] [${e.status}] ${e.message}`).join('\n');
                                                }
                                                if (previewData && previewData.length > 0) {
                                                    text += '\n\nFindings:\n';
                                                    text += previewData.map(item => {
                                                        let line = item.accountId ? `[${item.accountId}] ${item.accountName || ''} — ` : '';
                                                        if (item.action) line += item.action;
                                                        if (item.impact) line += item.impact;
                                                        if (item.error) line += `ERROR: ${item.error}`;
                                                        if (item.message) line += item.message;
                                                        if (item.findings && item.findings.length > 0) {
                                                            line += '\n  ' + item.findings.join('\n  ');
                                                        }
                                                        return line;
                                                    }).join('\n');
                                                }
                                                navigator.clipboard.writeText(text).then(() => {
                                                    const btn = document.getElementById('copy-logs-btn');
                                                    if (btn) { btn.textContent = 'Copied!'; setTimeout(() => btn.textContent = 'Copy Logs', 1500); }
                                                });
                                            }}
                                            id="copy-logs-btn"
                                            className="bg-gray-200 text-gray-800 px-4 py-2 rounded hover:bg-gray-300 mr-2"
                                        >
                                            Copy Logs
                                        </button>
                                        <button
                                            onClick={closeLogModal}
                                            className="bg-indigo-600 text-white px-4 py-2 rounded hover:bg-indigo-700"
                                        >
                                            Close & Refresh
                                        </button>
                                    </>
                                )}

                            </div>
                        </div>
                    </div>
                )}

                <Link to="/dashboard" className="text-indigo-600 hover:text-indigo-800 mb-4 inline-block">&larr; Back to Dashboard</Link>

                <div className="flex justify-between items-center mb-6">
                    <h1 className="text-2xl font-bold">
                        Compliance Details {scanData.organizationName && <span className="text-gray-600 font-normal">- {scanData.organizationName}</span>}
                    </h1>
                    <div className="flex items-center gap-4">
                        {connectionData?.isDemo && hasAppliedSnapshots && role === 'Admin' && (
                            <button
                                onClick={() => setRevertAllDialog(true)}
                                disabled={isRevertingAll}
                                className="px-4 py-2 bg-amber-500 hover:bg-amber-600 text-white text-sm font-medium rounded-md shadow-sm disabled:opacity-50 transition-colors"
                            >
                                {isRevertingAll ? '↩ Reverting All...' : '↩ Revert All'}
                            </button>
                        )}
                        <div className="text-right">
                            <span className="block text-sm text-gray-500">Latest Score</span>
                            <span className={`text-3xl font-bold ${scanData.score >= 90 ? 'text-green-600' :
                                scanData.score >= 70 ? 'text-orange-500' : 'text-red-500'
                                }`}>
                                {scanData.score}%
                            </span>
                            {scanData.timestamp && (
                                <span className="block text-xs text-gray-400 mt-1">
                                    Scanned {new Date(scanData.timestamp * 1000).toLocaleString()}
                                </span>
                            )}
                            {(inventoryMeta?.capturedAt || connectionData?.originalStateCapturedAt) && (
                                <span className="block text-xs text-emerald-600 mt-1">
                                    Original state{' '}
                                    {new Date(
                                        (inventoryMeta?.capturedAt || connectionData.originalStateCapturedAt) * 1000
                                    ).toLocaleString()}
                                </span>
                            )}
                        </div>
                    </div>
                </div>

                {/* Tabs */}
                <div className="border-b border-gray-200 mb-6">
                    <nav className="-mb-px flex space-x-8">
                        <button
                            onClick={() => setActiveTab('compliance')}
                            className={`${activeTab === 'compliance'
                                ? 'border-indigo-500 text-indigo-600'
                                : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                                } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm`}
                        >
                            Compliance Results
                        </button>
                        <button
                            onClick={() => { setActiveTab('audit'); fetchAuditLog(); }}
                            className={`${activeTab === 'audit'
                                ? 'border-indigo-500 text-indigo-600'
                                : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                                } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm`}
                        >
                            Audit Log
                        </button>
                        <button
                            onClick={() => { setActiveTab('trends'); fetchScanHistory(); }}
                            className={`${activeTab === 'trends'
                                ? 'border-indigo-500 text-indigo-600'
                                : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                                } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm`}
                        >
                            Trends
                        </button>
                        <button
                            onClick={() => setActiveTab('organization')}
                            className={`${activeTab === 'organization'
                                ? 'border-indigo-500 text-indigo-600'
                                : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                                } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm`}
                        >
                            Organization Structure
                        </button>
                        <button
                            onClick={() => { setActiveTab('assets'); fetchAssets(); }}
                            className={`${activeTab === 'assets'
                                ? 'border-indigo-500 text-indigo-600'
                                : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                                } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm`}
                        >
                            Asset Inventory
                        </button>
                        <button
                            onClick={() => setActiveTab('policy')}
                            className={`${activeTab === 'policy'
                                ? 'border-indigo-500 text-indigo-600'
                                : 'border-transparent text-gray-500 hover:text-gray-700 hover:border-gray-300'
                                } whitespace-nowrap py-4 px-1 border-b-2 font-medium text-sm flex items-center gap-1`}
                        >
                            🛡️ Policy Management
                        </button>
                    </nav>
                </div>

                {activeTab === 'compliance' && (
                    <div className="mb-6 bg-gradient-to-r from-indigo-50 to-purple-50 border border-indigo-200 rounded-lg p-4 flex items-center justify-between">
                        <div>
                            <h4 className="text-sm font-bold text-indigo-900 flex items-center gap-2">
                                <span>🛡️</span> Make Compliance Permanent
                            </h4>
                            <p className="text-xs text-indigo-700 mt-1">
                                Use the <button onClick={() => setActiveTab('policy')} className="font-semibold underline">Policy Management</button> tab to toggle settings and deploy via the GitOps pipeline, or deploy the CloudFormation Security Baseline below.
                            </p>
                        </div>
                        <div className="ml-4 flex-shrink-0 flex flex-col gap-2">
                            <button
                                onClick={() => setActiveTab('policy')}
                                className="inline-flex items-center justify-center gap-1.5 px-4 py-2 bg-indigo-600 text-white text-sm font-medium rounded-md hover:bg-indigo-700 transition-colors shadow-sm whitespace-nowrap"
                            >
                                🛒 Policy Management
                            </button>
                            <a
                                href={`https://console.aws.amazon.com/cloudformation/home?region=us-east-1#/stacks/quickcreate?templateURL=${encodeURIComponent(`${window.location.origin}/templates/security-baseline.yaml`)}&stackName=FleetMarshal-SecurityBaseline&param-ControlTowerManaged=false`}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="inline-flex items-center justify-center gap-1.5 px-4 py-2 bg-white text-indigo-700 text-sm font-medium rounded-md border border-indigo-300 hover:bg-indigo-50 transition-colors shadow-sm whitespace-nowrap"
                            >
                                <svg className="h-4 w-4" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={2}>
                                    <path strokeLinecap="round" strokeLinejoin="round" d="M10 6H6a2 2 0 00-2 2v10a2 2 0 002 2h10a2 2 0 002-2v-4M14 4h6m0 0v6m0-6L10 14" />
                                </svg>
                                CloudFormation Baseline
                            </a>
                        </div>
                    </div>
                )}
                {activeTab === 'policy' && (
                    <div className="space-y-6">
                        <div className="bg-gradient-to-r from-indigo-50 to-purple-50 border border-indigo-200 rounded-lg p-4">
                            <h3 className="text-lg font-bold text-indigo-900 mb-1">🛒 Policy Management</h3>
                            <p className="text-sm text-indigo-700">
                                Toggle GitOps-backed controls below. Changes are queued in your cart. When ready, review and apply — FleetMarshal
                                commits the configuration to Git and the pipeline deploys it via Terraform.
                            </p>
                            <p className="text-xs text-indigo-600 mt-2">
                                This cart is 10 of 37 compliance checks. Other automated fixes (GuardDuty, Config, org SCPs, AI opt-out, IMDSv2, …) use <span className="font-semibold">Fix Issue</span> on the Compliance tab. MFA, open security groups, default VPCs, and similar inventory checks are scan-only.
                            </p>
                        </div>

                        <PipelineStatus
                            orgId={connectionData?.orgId || connectionData?.awsOrgId || id}
                            refreshKey={pipelineRefresh}
                        />

                        <PolicyCart
                            connectionId={id}
                            orgId={connectionData?.orgId || connectionData?.awsOrgId || id}
                            orgName={scanData?.organizationName || ''}
                            settings={rows}
                            isControlTower={connectionData?.isControlTower || false}
                            onApply={() => {
                                addToast('Policy changes committed to pipeline!', 'success');
                                setPipelineRefresh((n) => n + 1);
                            }}
                        />
                    </div>
                )}
                {activeTab === 'trends' ? (
                    <div className="bg-white shadow overflow-hidden sm:rounded-lg p-6">
                        <h3 className="text-lg font-bold mb-4">Compliance Score History</h3>
                        <TrendChart data={scanHistory} />
                        {scanHistory.length > 0 && (
                            <div className="mt-4 overflow-x-auto">
                                <table className="min-w-full text-sm">
                                    <thead className="bg-gray-50">
                                        <tr>
                                            <th className="px-4 py-2 text-left">Date</th>
                                            <th className="px-4 py-2 text-left">Score</th>
                                            <th className="px-4 py-2 text-left">Type</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {scanHistory.map((s, i) => (
                                            <tr key={i} className="border-b">
                                                <td className="px-4 py-2">{new Date(s.timestamp * 1000).toLocaleString()}</td>
                                                <td className="px-4 py-2 font-bold">{s.score}%</td>
                                                <td className="px-4 py-2">
                                                    <span className={`text-xs px-2 py-0.5 rounded-full ${s.scanType === 'scheduled' ? 'bg-blue-100 text-blue-700' : 'bg-gray-100 text-gray-700'
                                                        }`}>{s.scanType || 'manual'}</span>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        )}
                    </div>
                ) : activeTab === 'audit' ? (
                    <div className="bg-white shadow overflow-hidden sm:rounded-lg p-6">
                        <h3 className="text-lg font-bold mb-4">Remediation Audit Log</h3>
                        {auditLog.length === 0 ? (
                            <p className="text-gray-500">No audit entries found for this connection.</p>
                        ) : (
                            <div className="space-y-3 max-h-96 overflow-y-auto">
                                {auditLog.map((entry, i) => (
                                    <div key={i} className="border rounded p-3 text-sm">
                                        <div className="flex justify-between">
                                            <span className="font-mono text-xs text-gray-500">
                                                {(() => {
                                                    const raw = entry.createdAt || entry.timestamp || '';
                                                    const clean = raw.includes('#') ? raw.split('#')[0] : raw;
                                                    const d = new Date(clean);
                                                    return isNaN(d.getTime()) ? raw : d.toLocaleString();
                                                })()}
                                            </span>
                                            <span className={`text-xs font-bold px-2 py-0.5 rounded-full ${entry.result === 'success' ? 'bg-green-100 text-green-800' :
                                                entry.result === 'dry-run' ? 'bg-blue-100 text-blue-800' :
                                                    'bg-red-100 text-red-800'
                                                }`}>
                                                {entry.result || entry.action}
                                            </span>
                                        </div>
                                        <div className="mt-1">
                                            <span className="font-medium">{entry.action}</span>
                                            {entry.settingId && <span className="text-gray-500 ml-2">({entry.settingId})</span>}
                                        </div>
                                        {entry.userId && <div className="text-xs text-gray-400 mt-1">By: {entry.userId}</div>}
                                    </div>
                                ))}
                            </div>
                        )}
                    </div>
                ) : activeTab === 'compliance' ? (
                    <div className="bg-white shadow overflow-x-auto sm:rounded-lg">
                        {/* Search / Filter / Export bar */}
                        <div className="p-4 border-b bg-gray-50 flex flex-wrap gap-3 items-center">
                            <input
                                type="text"
                                placeholder="Search settings..."
                                value={searchQuery}
                                onChange={e => setSearchQuery(e.target.value)}
                                className="px-3 py-1.5 border rounded-md text-sm w-64 focus:ring-indigo-500 focus:border-indigo-500"
                            />
                            <select
                                value={filterCategory}
                                onChange={e => setFilterCategory(e.target.value)}
                                className="px-3 py-1.5 border rounded-md text-sm bg-white"
                            >
                                {categories.map(c => <option key={c} value={c}>{c}</option>)}
                            </select>
                            <select
                                value={filterStatus}
                                onChange={e => setFilterStatus(e.target.value)}
                                className="px-3 py-1.5 border rounded-md text-sm bg-white"
                            >
                                <option value="All">All Statuses</option>
                                <option value="Compliant">Compliant</option>
                                <option value="Non-Compliant">Non-Compliant</option>
                            </select>
                            <div className="ml-auto flex items-center gap-2">
                                <span className="text-xs text-gray-500">{sortedRows.length} of {rows.length}</span>
                                <button
                                    onClick={exportDetailsCSV}
                                    className="text-sm px-3 py-1.5 border border-gray-300 rounded-md text-gray-600 hover:bg-gray-50"
                                >
                                    ↓ Export CSV
                                </button>
                            </div>
                        </div>
                        <table className="min-w-full divide-y divide-gray-200">
                            <thead className="bg-gray-50">
                                <tr>
                                    <th
                                        className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                                        onClick={() => requestSort('name')}
                                    >
                                        Setting Name {getSortIndicator('name')}
                                    </th>
                                    <th
                                        className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                                        onClick={() => requestSort('category')}
                                    >
                                        Category {getSortIndicator('category')}
                                    </th>
                                    <th
                                        className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                                        onClick={() => requestSort('severity')}
                                    >
                                        Severity {getSortIndicator('severity')}
                                    </th>
                                    <th
                                        className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider cursor-pointer hover:bg-gray-100"
                                        onClick={() => requestSort('status')}
                                    >
                                        Status {getSortIndicator('status')}
                                    </th>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Findings</th>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Action</th>
                                </tr>
                            </thead>
                            <tbody className="bg-white divide-y divide-gray-200">
                                {sortedRows.map((row) => (
                                    <React.Fragment key={row.id}>
                                        <tr className={expandedRows[row.id] ? 'bg-gray-50' : ''}>
                                            <td className="px-6 py-4 whitespace-nowrap font-medium text-gray-900">
                                                {row.name}
                                                {row.docUrl && (
                                                    <a
                                                        href={row.docUrl}
                                                        target="_blank"
                                                        rel="noopener noreferrer"
                                                        className="ml-2 text-xs text-indigo-500 hover:text-indigo-700 underline"
                                                    >
                                                        [Docs]
                                                    </a>
                                                )}
                                            </td>
                                            <td className="px-6 py-4 whitespace-nowrap text-gray-500">{row.category}</td>
                                            <td className="px-6 py-4 whitespace-nowrap">
                                                <span className={`px-2 inline-flex text-xs leading-5 font-semibold rounded-full ${row.severity === 'Critical' ? 'bg-red-100 text-red-800' :
                                                    row.severity === 'High' ? 'bg-orange-100 text-orange-800' : 'bg-green-100 text-green-800'
                                                    }`}>
                                                    {row.severity}
                                                </span>
                                            </td>
                                            <td className="px-6 py-4 whitespace-nowrap">
                                                {row.status === 'Compliant' ? (
                                                    <span className="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-green-100 text-green-800">
                                                        Compliant
                                                    </span>
                                                ) : (
                                                    <span className="px-2 inline-flex text-xs leading-5 font-semibold rounded-full bg-red-100 text-red-800">
                                                        Non-Compliant
                                                    </span>
                                                )}
                                            </td>
                                            <td className="px-6 py-4 whitespace-nowrap text-sm">
                                                {row.findings && row.findings.length > 0 ? (
                                                    <button
                                                        onClick={() => toggleRow(row.id)}
                                                        className="text-indigo-600 hover:text-indigo-800 text-xs font-medium"
                                                    >
                                                        {expandedRows[row.id] ? '▼' : '▶'} {row.findings.length} finding{row.findings.length !== 1 ? 's' : ''}
                                                    </button>
                                                ) : row.status === 'Compliant' ? (
                                                    <span className="text-green-600 text-xs">✓ No issues</span>
                                                ) : (
                                                    <span className="text-gray-400 text-xs">—</span>
                                                )}
                                            </td>
                                            <td className="px-6 py-4 whitespace-nowrap text-sm font-medium">
                                                {row.status !== 'Compliant' && role === 'Admin' && (
                                                    <div className="flex gap-2">
                                                        <button
                                                            onClick={() => handlePreview(row.id)}
                                                            className="text-blue-600 hover:text-blue-900 font-bold"
                                                        >
                                                            Preview
                                                        </button>
                                                        <button
                                                            onClick={() => handleImpact(row.id)}
                                                            className="text-amber-600 hover:text-amber-900 font-bold"
                                                        >
                                                            Impact
                                                        </button>
                                                        {!isScanOnly(row.id) && (
                                                            <button
                                                                onClick={() => handleFixRequest(row.id)}
                                                                className="text-indigo-600 hover:text-indigo-900 font-bold"
                                                            >
                                                                Fix Issue
                                                            </button>
                                                        )}
                                                    </div>
                                                )}
                                                {row.status === 'Compliant' && role === 'Admin' && hasAppliedSnapshot(row.id) && (
                                                    <button
                                                        onClick={() => handleRevertRequest(row.id)}
                                                        className="text-orange-600 hover:text-orange-900 font-bold text-sm"
                                                    >
                                                        ↩ Revert
                                                    </button>
                                                )}
                                            </td>
                                        </tr>
                                        {expandedRows[row.id] && row.findings && row.findings.length > 0 && (
                                            <tr>
                                                <td colSpan="6" className="px-6 py-3 bg-red-50 border-t border-red-100">
                                                    <div className="text-xs font-medium text-red-800 mb-1">Findings ({row.findings.length}):</div>
                                                    <ul className="list-disc pl-5 space-y-0.5 max-h-40 overflow-y-auto">
                                                        {row.findings.map((f, i) => (
                                                            <li key={i} className="text-xs text-red-700">{f}</li>
                                                        ))}
                                                    </ul>
                                                </td>
                                            </tr>
                                        )}
                                    </React.Fragment>
                                ))}
                            </tbody>
                        </table>
                    </div>
                ) : (
                    <div className="bg-white shadow overflow-hidden sm:rounded-lg p-6">
                        {orgData?.error ? (
                            <div className="text-center py-8 text-red-500">
                                <p className="font-medium">Failed to load organization structure</p>
                                <p className="text-sm text-gray-500 mt-1">{orgData.error}</p>
                                <button
                                    onClick={() => {
                                        setOrgData(null);
                                        client.get(`/organization/${id}?refresh=true`).then(d => setOrgData(d)).catch(e => {
                                            setOrgData({ error: e.message || 'Failed to load' });
                                        });
                                    }}
                                    className="mt-3 text-sm text-indigo-600 hover:text-indigo-800 font-medium"
                                >
                                    ↻ Retry
                                </button>
                            </div>
                        ) : orgData?.structure ? (
                            <div>
                                <div className="flex justify-between items-center mb-4 gap-4 flex-wrap">
                                    <div>
                                        <h3 className="text-lg font-medium text-gray-900">Organization Tree</h3>
                                        {inventoryMeta?.capturedAt ? (
                                            <p className="text-xs text-emerald-700 mt-1">
                                                Original state captured{' '}
                                                {new Date(inventoryMeta.capturedAt * 1000).toLocaleString()}
                                                {inventoryMeta.summary && (
                                                    <span className="text-gray-500">
                                                        {' '}· {inventoryMeta.summary.accountCount ?? '—'} accounts
                                                        · {inventoryMeta.summary.policyCount ?? '—'} policies
                                                        · {inventoryMeta.summary.attachmentCount ?? '—'} attachments
                                                    </span>
                                                )}
                                            </p>
                                        ) : (
                                            <p className="text-xs text-amber-700 mt-1">
                                                No original-state inventory yet. Capture after connect, or wait for the first successful scan.
                                            </p>
                                        )}
                                    </div>
                                    <div className="flex gap-3 text-sm items-center">
                                        <button
                                            onClick={() => client.get(`/organization/${id}?refresh=true`).then(d => setOrgData(d)).catch(e => setOrgData({ error: e.message }))}
                                            className="text-indigo-600 hover:text-indigo-800 font-medium"
                                        >
                                            Refresh live
                                        </button>
                                        {role === 'Admin' && (
                                            <button
                                                type="button"
                                                disabled={isCapturingInventory}
                                                onClick={async () => {
                                                    const rebaseline = Boolean(inventoryMeta?.capturedAt);
                                                    if (rebaseline && !window.confirm(
                                                        'Re-baseline original state? This replaces the active ORIGINAL inventory pointer for restore/diff. Prior captures are kept in history.'
                                                    )) return;
                                                    setIsCapturingInventory(true);
                                                    try {
                                                        const result = await unwrapJob(
                                                            await client.post(`/inventory/${id}/capture`, { rebaseline })
                                                        );
                                                        addToast(result?.message || 'Original state inventory captured.', 'success');
                                                        const inv = await client.get(`/inventory/${id}`);
                                                        setInventoryMeta(inv);
                                                        setConnectionData(prev => prev ? {
                                                            ...prev,
                                                            originalStateCapturedAt: inv.capturedAt,
                                                            originalStateSk: inv.sk,
                                                        } : prev);
                                                    } catch (err) {
                                                        addToast(err.message || 'Failed to capture original state', 'error');
                                                    } finally {
                                                        setIsCapturingInventory(false);
                                                    }
                                                }}
                                                className="text-slate-700 hover:text-slate-900 font-medium disabled:opacity-50"
                                            >
                                                {isCapturingInventory
                                                    ? 'Capturing…'
                                                    : inventoryMeta?.capturedAt
                                                        ? 'Re-baseline original'
                                                        : 'Capture original state'}
                                            </button>
                                        )}
                                        {role === 'Admin' && (
                                            <button
                                                type="button"
                                                disabled={isCapturingInventory}
                                                onClick={async () => {
                                                    if (!window.confirm(
                                                        'Restore FleetMarshal remediations for this organization?\n\n'
                                                        + 'This reverts settings FleetMarshal changed using pre-remediation snapshots. '
                                                        + 'Org SCPs/OUs from the ORIGINAL inventory are not rewritten.'
                                                    )) return;
                                                    setIsCapturingInventory(true);
                                                    try {
                                                        const result = await unwrapJob(
                                                            await client.post(`/inventory/${id}/restore`, {
                                                                scope: 'remediations',
                                                                reason: 'manual_restore',
                                                            })
                                                        );
                                                        addToast(
                                                            result?.message
                                                            || `Restored ${result?.revertedCount || 0} remediation(s).`,
                                                            result?.errors?.length ? 'error' : 'success',
                                                        );
                                                    } catch (err) {
                                                        addToast(err.message || 'Failed to restore remediations', 'error');
                                                    } finally {
                                                        setIsCapturingInventory(false);
                                                    }
                                                }}
                                                className="text-slate-700 hover:text-slate-900 font-medium disabled:opacity-50"
                                            >
                                                Restore remediations
                                            </button>
                                        )}
                                        <Link to={`/migrate?source=${id}`} className="text-indigo-600 hover:text-indigo-800 font-medium">Import into Master…</Link>
                                    </div>
                                </div>
                                <OrgTree nodes={orgData.structure} />
                            </div>
                        ) : (
                            <div className="text-center py-8 text-gray-500">
                                Loading organization structure...
                            </div>
                        )}
                    </div>
                )}
                {activeTab === 'assets' && (
                    <div className="bg-white shadow overflow-hidden sm:rounded-lg p-6">
                        {assetLoading ? (
                            <div className="text-center py-8 text-gray-500">Loading asset inventory...</div>
                        ) : !assetData?.summary ? (
                            <div className="text-center py-8">
                                <p className="text-gray-500">Asset inventory data is unavailable.</p>
                                <p className="text-sm text-gray-400 mt-1">CloudAuditor may not be deployed or configured for this organization.</p>
                            </div>
                        ) : (
                            <>
                                {/* Summary Cards */}
                                <div className="grid grid-cols-2 md:grid-cols-4 gap-4 mb-6">
                                    <div className="bg-blue-50 rounded-lg p-4 text-center">
                                        <span className="block text-xs text-gray-500 uppercase tracking-wider">Total Resources</span>
                                        <span className="text-3xl font-bold text-blue-600">{assetData.summary.totalResources.toLocaleString()}</span>
                                    </div>
                                    <div className="bg-blue-50 rounded-lg p-4 text-center">
                                        <span className="block text-xs text-gray-500 uppercase tracking-wider">Resource Types</span>
                                        <span className="text-3xl font-bold text-blue-600">{assetData.summary.uniqueTypes}</span>
                                    </div>
                                    <div className="bg-blue-50 rounded-lg p-4 text-center">
                                        <span className="block text-xs text-gray-500 uppercase tracking-wider">Accounts</span>
                                        <span className="text-3xl font-bold text-blue-600">{assetData.summary.accountsWithResources}</span>
                                    </div>
                                    <div className="bg-blue-50 rounded-lg p-4 text-center">
                                        <span className="block text-xs text-gray-500 uppercase tracking-wider">Last Discovery</span>
                                        <span className="text-sm font-medium text-gray-700">
                                            {assetData.summary.latestScan
                                                ? new Date(assetData.summary.latestScan).toLocaleDateString()
                                                : 'N/A'}
                                        </span>
                                    </div>
                                </div>

                                {/* Download Report Button */}
                                <div className="flex justify-between items-center mb-4">
                                    <h3 className="text-lg font-bold">Resource Type Breakdown</h3>
                                    <button
                                        onClick={handleDownloadReport}
                                        disabled={reportLoading}
                                        className={`px-4 py-2 rounded-md text-sm font-medium text-white shadow-sm transition-colors ${reportLoading ? 'bg-blue-400 cursor-not-allowed' : 'bg-blue-600 hover:bg-blue-700'
                                            }`}
                                    >
                                        {reportLoading ? (
                                            <span className="flex items-center gap-2">
                                                <svg className="animate-spin h-4 w-4" viewBox="0 0 24 24" fill="none">
                                                    <circle className="opacity-25" cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
                                                    <path className="opacity-75" fill="currentColor" d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4z" />
                                                </svg>
                                                Generating...
                                            </span>
                                        ) : '↓ Download Full Report (Excel)'}
                                    </button>
                                </div>

                                {/* Type Breakdown Table */}
                                {assetData.types.length > 0 ? (
                                    <table className="min-w-full divide-y divide-gray-200">
                                        <thead className="bg-gray-50">
                                            <tr>
                                                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Resource Type</th>
                                                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider w-24">Count</th>
                                                <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Distribution</th>
                                            </tr>
                                        </thead>
                                        <tbody className="bg-white divide-y divide-gray-200">
                                            {assetData.types.map((t, i) => {
                                                const maxCount = assetData.types[0]?.count || 1;
                                                const pct = Math.round((t.count / assetData.summary.totalResources) * 100);
                                                return (
                                                    <tr key={i}>
                                                        <td className="px-6 py-3 whitespace-nowrap text-sm font-medium text-gray-900">
                                                            {t.type.replace('AWS::', '')}
                                                        </td>
                                                        <td className="px-6 py-3 whitespace-nowrap text-sm text-gray-700 font-bold">
                                                            {t.count}
                                                        </td>
                                                        <td className="px-6 py-3 whitespace-nowrap">
                                                            <div className="flex items-center gap-2">
                                                                <div className="flex-1 bg-gray-100 rounded-full h-2">
                                                                    <div
                                                                        className="bg-blue-500 h-2 rounded-full transition-all duration-300"
                                                                        style={{ width: `${(t.count / maxCount) * 100}%` }}
                                                                    />
                                                                </div>
                                                                <span className="text-xs text-gray-400 w-10 text-right">{pct}%</span>
                                                            </div>
                                                        </td>
                                                    </tr>
                                                );
                                            })}
                                        </tbody>
                                    </table>
                                ) : (
                                    <p className="text-gray-500 text-sm">No resource type data available.</p>
                                )}
                            </>
                        )}
                    </div>
                )}
            </div>
            <ToastContainer />
        </>
    );
};

export default Details;
