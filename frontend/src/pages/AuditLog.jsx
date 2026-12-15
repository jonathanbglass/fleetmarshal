import React, { useState, useEffect, useMemo } from 'react';
import { Link } from 'react-router-dom';
import { client } from '../api/client';

const CATEGORIES = ['all', 'invitation', 'tenant', 'member', 'connection', 'scan', 'remediation', 'adoption', 'saml', 'auth'];

/** Safely convert details (could be string, object, or null) to a display string. */
const detailsStr = (d) => {
    if (!d) return '';
    if (typeof d === 'string') return d;
    try { return JSON.stringify(d); } catch { return String(d); }
};

const AuditLog = () => {
    const [entries, setEntries] = useState([]);
    const [loading, setLoading] = useState(true);
    const [categoryFilter, setCategoryFilter] = useState('all');
    const [search, setSearch] = useState('');

    useEffect(() => {
        loadAudit();
    }, []);

    const loadAudit = async () => {
        try {
            const data = await client.get('/audit');
            setEntries(data || []);
        } catch (err) {
            console.error('Failed to load audit trail', err);
        } finally {
            setLoading(false);
        }
    };

    const filtered = useMemo(() => {
        let result = entries;
        if (categoryFilter !== 'all') {
            result = result.filter(e => e.category === categoryFilter);
        }
        if (search.trim()) {
            const q = search.toLowerCase();
            result = result.filter(e =>
                (e.action || '').toLowerCase().includes(q) ||
                (e.userEmail || '').toLowerCase().includes(q) ||
                detailsStr(e.details).toLowerCase().includes(q)
            );
        }
        return result;
    }, [entries, categoryFilter, search]);

    const formatTimestamp = (ts) => {
        if (!ts) return '—';
        // Timestamp format: "2026-02-12T22:00:00+00:00#uuid" or ISO string
        const isoStr = ts.includes('#') ? ts.split('#')[0] : ts;
        try {
            return new Date(isoStr).toLocaleString('en-US', {
                month: 'short', day: 'numeric', year: 'numeric',
                hour: '2-digit', minute: '2-digit', second: '2-digit',
            });
        } catch {
            return ts;
        }
    };

    const categoryBadge = (cat) => {
        const styles = {
            invitation: 'bg-indigo-100 text-indigo-800',
            tenant: 'bg-purple-100 text-purple-800',
            member: 'bg-blue-100 text-blue-700',
            connection: 'bg-green-100 text-green-800',
            scan: 'bg-amber-100 text-amber-800',
            remediation: 'bg-red-100 text-red-800',
            adoption: 'bg-teal-100 text-teal-800',
            saml: 'bg-cyan-100 text-cyan-800',
            auth: 'bg-slate-100 text-slate-800',
        };
        return (
            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${styles[cat] || 'bg-gray-100 text-gray-600'}`}>
                {cat || 'system'}
            </span>
        );
    };

    const resultBadge = (result) => {
        const styles = {
            success: 'text-green-700',
            failure: 'text-red-700',
            dry_run: 'text-yellow-700',
        };
        return <span className={`text-xs font-medium ${styles[result] || 'text-gray-500'}`}>{result}</span>;
    };

    const exportCSV = () => {
        const headers = ['Timestamp', 'User', 'Action', 'Category', 'Details', 'Result'];
        const rows = filtered.map(e => [
            formatTimestamp(e.timestamp),
            e.userEmail || '',
            e.action || '',
            e.category || '',
            detailsStr(e.details).replace(/"/g, '""'),
            e.result || '',
        ]);

        const csv = [
            headers.join(','),
            ...rows.map(r => r.map(v => `"${v}"`).join(','))
        ].join('\n');

        const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = `audit-log-${new Date().toISOString().split('T')[0]}.csv`;
        link.click();
        URL.revokeObjectURL(url);
    };

    if (loading) {
        return (
            <div className="container mx-auto p-4 max-w-6xl">
                <div className="text-center text-gray-400 py-12">Loading audit trail...</div>
            </div>
        );
    }

    return (
        <div className="container mx-auto p-4 max-w-6xl">
            <div className="mb-6">
                <Link to="/dashboard" className="text-indigo-600 hover:text-indigo-800 mb-4 inline-block">&larr; Back to Dashboard</Link>
                <div className="flex justify-between items-start">
                    <div>
                        <h1 className="text-3xl font-bold text-gray-900">Audit Log</h1>
                        <p className="text-gray-500 mt-1">All actions performed by your organization members</p>
                    </div>
                    <button
                        onClick={exportCSV}
                        disabled={filtered.length === 0}
                        className="px-4 py-2 bg-white border border-gray-300 rounded-md hover:bg-gray-50 text-sm font-medium text-gray-700 disabled:opacity-50 disabled:cursor-not-allowed transition-colors flex items-center gap-2"
                    >
                        <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 10v6m0 0l-3-3m3 3l3-3m2 8H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z" />
                        </svg>
                        Export CSV
                    </button>
                </div>
            </div>

            {/* Filters */}
            <div className="bg-white shadow sm:rounded-lg p-4 mb-4 flex flex-col sm:flex-row gap-3 items-center">
                <div className="flex-1">
                    <input
                        type="text"
                        value={search}
                        onChange={(e) => setSearch(e.target.value)}
                        placeholder="Search actions, users, details..."
                        className="w-full px-3 py-2 border border-gray-300 rounded-md text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
                    />
                </div>
                <select
                    value={categoryFilter}
                    onChange={(e) => setCategoryFilter(e.target.value)}
                    className="px-3 py-2 border border-gray-300 rounded-md text-sm bg-white focus:ring-2 focus:ring-indigo-500"
                >
                    {CATEGORIES.map(c => (
                        <option key={c} value={c}>{c === 'all' ? 'All Categories' : c.charAt(0).toUpperCase() + c.slice(1)}</option>
                    ))}
                </select>
                <span className="text-xs text-gray-400 whitespace-nowrap">
                    {filtered.length} of {entries.length} entries
                </span>
            </div>

            {/* Table */}
            <div className="bg-white shadow sm:rounded-lg overflow-hidden">
                {filtered.length === 0 ? (
                    <div className="p-12 text-center text-gray-400">
                        {entries.length === 0 ? 'No audit entries yet. Actions will appear here as your team uses FleetMarshal.' : 'No entries match your filters.'}
                    </div>
                ) : (
                    <div className="overflow-x-auto">
                        <table className="min-w-full divide-y divide-gray-200">
                            <thead className="bg-gray-50">
                                <tr>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Time</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">User</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Action</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Category</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Details</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Result</th>
                                </tr>
                            </thead>
                            <tbody className="bg-white divide-y divide-gray-200">
                                {filtered.map((entry, idx) => (
                                    <tr key={entry.timestamp || idx} className="hover:bg-gray-50">
                                        <td className="px-4 py-3 whitespace-nowrap text-xs text-gray-500">{formatTimestamp(entry.timestamp)}</td>
                                        <td className="px-4 py-3 whitespace-nowrap text-sm text-gray-900">{entry.userEmail || '—'}</td>
                                        <td className="px-4 py-3 whitespace-nowrap text-sm font-medium text-gray-800">
                                            <code className="text-xs bg-gray-100 px-1.5 py-0.5 rounded">{entry.action}</code>
                                        </td>
                                        <td className="px-4 py-3 whitespace-nowrap">{categoryBadge(entry.category)}</td>
                                        <td className="px-4 py-3 text-sm text-gray-600 max-w-xs truncate" title={detailsStr(entry.details)}>{detailsStr(entry.details) || '—'}</td>
                                        <td className="px-4 py-3 whitespace-nowrap">{resultBadge(entry.result)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                )}
            </div>
        </div>
    );
};

export default AuditLog;
