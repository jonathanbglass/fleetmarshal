import React, { useState, useEffect, useCallback, useRef } from 'react';
import { client } from '../api/client';

/**
 * PipelineStatus — Displays the current GitOps pipeline status for an organization.
 *
 * Usage: <PipelineStatus orgId={orgId} autoRefresh={true} />
 *
 * Shows:
 *   - Current pipeline state with progress indicator
 *   - Last deployment timestamp
 *   - Recent config change history
 *
 * Auto-polls every 5s when status is "submitted" or "in_progress",
 * every 30s otherwise.
 */

const STATUS_CONFIG = {
    unknown: { label: 'No Deployments Yet', color: 'bg-gray-100 text-gray-600', icon: '○', active: false },
    submitted: { label: 'Submitted', color: 'bg-yellow-100 text-yellow-700', icon: '📤', active: true },
    queued: { label: 'Queued', color: 'bg-yellow-100 text-yellow-700', icon: '⏳', active: true },
    in_progress: { label: 'Deploying…', color: 'bg-blue-100 text-blue-700', icon: '⟳', active: true },
    completed: { label: 'Deployed', color: 'bg-green-100 text-green-700', icon: '✅', active: false },
    success: { label: 'Deployed', color: 'bg-green-100 text-green-700', icon: '✅', active: false },
    applied: { label: 'Applied', color: 'bg-green-100 text-green-700', icon: '✅', active: false },
    failed: { label: 'Deploy Failed', color: 'bg-red-100 text-red-700', icon: '✕', active: false },
    failure: { label: 'Deploy Failed', color: 'bg-red-100 text-red-700', icon: '✕', active: false },
    drift_detected: { label: 'Drift Detected', color: 'bg-orange-100 text-orange-700', icon: '⚠️', active: false },
};

const ACTIVE_POLL_MS = 5000;    // Poll every 5s when pipeline is active
const IDLE_POLL_MS = 30000;     // Poll every 30s when idle (catch drift/external changes)

const PipelineStatus = ({ orgId, autoRefresh = true, refreshKey = 0 }) => {
    const [status, setStatus] = useState(null);
    const [history, setHistory] = useState([]);
    const [loading, setLoading] = useState(true);
    const [showHistory, setShowHistory] = useState(false);
    const intervalRef = useRef(null);

    const fetchStatus = useCallback(async () => {
        if (!orgId) return;
        try {
            const [statusData, historyData] = await Promise.all([
                client.get(`/policy/status/${orgId}`, { fresh: true }).catch(() => ({ status: 'unknown' })),
                client.get(`/policy/history/${orgId}`, { fresh: true }).catch(() => ({ commits: [] })),
            ]);
            setStatus(statusData);
            setHistory(historyData.commits || []);
        } catch (err) {
            console.warn('Pipeline status fetch failed:', err);
            setStatus({ status: 'unknown' });
        } finally {
            setLoading(false);
        }
    }, [orgId]);

    // Smart auto-polling: fast when active, slow when idle
    useEffect(() => {
        fetchStatus();
        return () => { if (intervalRef.current) clearInterval(intervalRef.current); };
    }, [fetchStatus, refreshKey]);

    useEffect(() => {
        if (!autoRefresh) return;
        if (intervalRef.current) clearInterval(intervalRef.current);

        const effectiveStatus = status?.conclusion || status?.status || 'unknown';
        const config = STATUS_CONFIG[effectiveStatus] || STATUS_CONFIG.unknown;
        const pollMs = config.active ? ACTIVE_POLL_MS : IDLE_POLL_MS;

        intervalRef.current = setInterval(fetchStatus, pollMs);
        return () => clearInterval(intervalRef.current);
    }, [status?.status, status?.conclusion, autoRefresh, fetchStatus]);

    if (loading) {
        return (
            <div className="border rounded-lg bg-white p-4">
                <div className="animate-pulse flex items-center gap-2 text-sm text-gray-400">
                    <span className="inline-block w-3 h-3 rounded-full bg-gray-200" />
                    Loading pipeline status…
                </div>
            </div>
        );
    }

    // Determine status — prefer conclusion over status for completed runs.
    // If /policy/status fails (or has never been written) but git history
    // exists, treat the latest commit as an applied deployment so the widget
    // does not show "No Deployments Yet" after a successful apply.
    const latestCommit = history[0];
    let effectiveStatus = status?.conclusion || status?.status || 'unknown';
    if (effectiveStatus === 'unknown' && latestCommit) {
        effectiveStatus = 'applied';
    }
    const config = STATUS_CONFIG[effectiveStatus] || STATUS_CONFIG.unknown;

    // Determine pipeline step progress
    const STEPS = ['Submitted', 'Planning', 'Applying', 'Applied'];
    const stepIndex =
        effectiveStatus === 'unknown' ? -1
            : ['submitted', 'queued'].includes(effectiveStatus) ? 0
                : ['in_progress'].includes(effectiveStatus) ? 2
                    : ['completed', 'success', 'applied'].includes(effectiveStatus) ? 3
                        : ['failed', 'failure'].includes(effectiveStatus) ? 2
                            : -1;

    const hasActivity = effectiveStatus !== 'unknown' || history.length > 0;
    if (!hasActivity) return null;

    // Format timestamp
    const formatTime = (ts) => {
        if (!ts) return '';
        const d = typeof ts === 'number' ? new Date(ts * 1000) : new Date(ts);
        return d.toLocaleString();
    };

    return (
        <div className="border rounded-lg bg-white p-4">
            <div className="flex items-center justify-between mb-3">
                <h4 className="text-sm font-semibold text-gray-700">Deployment Pipeline</h4>
                <div className="flex items-center gap-2">
                    {config.active && (
                        <span className="text-xs text-blue-500 animate-pulse">● Live</span>
                    )}
                    <button
                        onClick={() => { setLoading(true); fetchStatus(); }}
                        className="text-xs text-indigo-600 hover:text-indigo-800"
                    >
                        ↻ Refresh
                    </button>
                </div>
            </div>

            {/* Status Badge + Last Updated */}
            <div className="flex items-center gap-3 mb-3">
                <span className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-sm font-medium ${config.color}`}>
                    <span className={config.active ? 'animate-spin' : ''}>{config.icon}</span>
                    {config.label}
                </span>
                {status?.updated_at && (
                    <span className="text-xs text-gray-400">
                        {formatTime(status.updated_at)}
                    </span>
                )}
                {(status?.commit_sha || latestCommit?.sha) && (
                    <code className="text-xs text-gray-400 font-mono">
                        {String(status?.commit_sha || latestCommit.sha).slice(0, 7)}
                    </code>
                )}
            </div>
            {latestCommit?.message && (
                <p className="text-xs text-gray-600 mb-3 break-words" title={latestCommit.message}>
                    {latestCommit.message}
                </p>
            )}

            {/* Pipeline Progress Steps */}
            {stepIndex >= 0 && (
                <div className="flex items-center gap-1 mb-4 text-xs">
                    {STEPS.map((step, i) => {
                        const isActive = i === stepIndex;
                        const isPast = i < stepIndex;
                        const isFailed = ['failed', 'failure'].includes(effectiveStatus);
                        const isFailedStep = isFailed && i === stepIndex;

                        return (
                            <React.Fragment key={step}>
                                {i > 0 && (
                                    <div className={`flex-1 h-0.5 ${isPast || isActive ? (isFailedStep ? 'bg-red-300' : 'bg-indigo-400') : 'bg-gray-200'}`} />
                                )}
                                <div className={`flex flex-col items-center ${isFailedStep ? 'text-red-600 font-semibold'
                                        : isActive ? 'text-indigo-600 font-semibold'
                                            : isPast ? 'text-green-600'
                                                : 'text-gray-400'
                                    }`}>
                                    <div className={`w-5 h-5 rounded-full flex items-center justify-center text-xs border-2 ${isFailedStep ? 'border-red-500 bg-red-100'
                                            : isActive ? 'border-indigo-500 bg-indigo-100'
                                                : isPast ? 'border-green-500 bg-green-100'
                                                    : 'border-gray-300 bg-white'
                                        }`}>
                                        {isFailedStep ? '✕' : isPast ? '✓' : isActive && config.active ? '…' : i + 1}
                                    </div>
                                    <span className="mt-1 whitespace-nowrap">{step}</span>
                                </div>
                            </React.Fragment>
                        );
                    })}
                </div>
            )}

            {/* Commit History */}
            {history.length > 0 && (
                <div>
                    <button
                        onClick={() => setShowHistory(!showHistory)}
                        className="text-xs text-indigo-600 hover:text-indigo-800 font-medium"
                    >
                        {showHistory ? '▾ Hide' : '▸ Show'} Change History ({history.length})
                    </button>

                    {showHistory && (
                        <div className="mt-2 space-y-1.5">
                            {history.map((commit, i) => (
                                <div key={i} className="flex items-start gap-2 text-xs border-l-2 border-indigo-200 pl-3 py-1">
                                    <code className="text-indigo-600 font-mono shrink-0">{commit.sha}</code>
                                    <span className="text-gray-700 break-words flex-1">{commit.message}</span>
                                    <span className="text-gray-400 shrink-0">
                                        {commit.date ? new Date(commit.date).toLocaleDateString() : ''}
                                    </span>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </div>
    );
};

export default PipelineStatus;
