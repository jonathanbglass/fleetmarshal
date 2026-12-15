import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { client } from '../api/client';

const ROLES = ['Admin', 'Viewer', 'ReadOnly'];

const AdminSettings = () => {
    const [profile, setProfile] = useState(null);
    const [members, setMembers] = useState([]);
    const [businessName, setBusinessName] = useState('');
    const [saving, setSaving] = useState(false);
    const [message, setMessage] = useState(null);
    const [loading, setLoading] = useState(true);
    const [notificationsEnabled, setNotificationsEnabled] = useState(false);
    const [notifSaving, setNotifSaving] = useState(false);

    useEffect(() => {
        loadData();
    }, []);

    const loadData = async () => {
        try {
            const [profileData, membersData] = await Promise.all([
                client.get('/profile'),
                client.get('/tenant/members'),
            ]);
            setProfile(profileData);
            setBusinessName(profileData.businessName || '');
            setNotificationsEnabled(!!profileData.notificationsEnabled);
            setMembers(membersData);
        } catch (err) {
            console.error('Failed to load admin data', err);
        } finally {
            setLoading(false);
        }
    };

    const handleSave = async (e) => {
        e.preventDefault();
        if (!businessName.trim()) return;
        setSaving(true);
        setMessage(null);

        try {
            await client.put('/tenant', { businessName: businessName.trim() });
            setMessage({ type: 'success', text: 'Organization name updated!' });
            setProfile({ ...profile, businessName: businessName.trim() });
        } catch (err) {
            setMessage({ type: 'error', text: err.message });
        } finally {
            setSaving(false);
        }
    };

    const handleNotificationsToggle = async () => {
        const newValue = !notificationsEnabled;
        setNotifSaving(true);
        try {
            await client.put('/tenant', { notificationsEnabled: newValue });
            setNotificationsEnabled(newValue);
        } catch (err) {
            alert('Failed to update notification preference: ' + err.message);
        } finally {
            setNotifSaving(false);
        }
    };

    const handleRoleChange = async (email, newRole) => {
        try {
            await client.put(`/tenant/members/${encodeURIComponent(email)}`, { role: newRole });
            setMembers(members.map(m => m.email === email ? { ...m, role: newRole } : m));
        } catch (err) {
            alert(err.message);
        }
    };

    const handleRemove = async (email) => {
        if (!window.confirm(`Remove ${email} from the organization? They will lose access immediately.`)) return;
        try {
            await client.delete(`/tenant/members/${encodeURIComponent(email)}`);
            setMembers(members.filter(m => m.email !== email));
        } catch (err) {
            alert(err.message);
        }
    };

    const formatDate = (ts) => {
        if (!ts) return '—';
        return new Date(ts * 1000).toLocaleDateString('en-US', {
            month: 'short', day: 'numeric', year: 'numeric',
        });
    };

    const roleStyles = {
        Admin: 'bg-purple-100 text-purple-800',
        Viewer: 'bg-blue-100 text-blue-800',
        ReadOnly: 'bg-gray-100 text-gray-600',
    };

    if (loading) {
        return (
            <div className="container mx-auto p-4 max-w-4xl">
                <div className="text-center text-gray-400 py-12">Loading...</div>
            </div>
        );
    }

    return (
        <div className="container mx-auto p-4 max-w-4xl">
            <div className="mb-6">
                <Link to="/dashboard" className="text-indigo-600 hover:text-indigo-800 mb-4 inline-block">&larr; Back to Dashboard</Link>
                <h1 className="text-3xl font-bold text-gray-900">Organization Settings</h1>
                <p className="text-gray-500 mt-1">Manage your organization details and team</p>
            </div>

            {/* Organization Name */}
            <div className="bg-white shadow sm:rounded-lg p-6 mb-6">
                <div className="flex items-center justify-between mb-4">
                    <h2 className="text-lg font-semibold text-gray-800">SSO Configuration</h2>
                    <Link to="/admin/saml" className="text-sm font-medium text-indigo-600 hover:text-indigo-800">
                        Configure SSO →
                    </Link>
                </div>
                <p className="text-sm text-gray-500">Enable SAML-based single sign-on so your team can log in with their company identity provider (Okta, Azure AD, etc.).</p>
            </div>

            {/* Organization Name */}
            <div className="bg-white shadow sm:rounded-lg p-6 mb-6">
                <h2 className="text-lg font-semibold text-gray-800 mb-4">Organization Name</h2>
                <form onSubmit={handleSave} className="flex flex-col sm:flex-row gap-3">
                    <input
                        type="text"
                        value={businessName}
                        onChange={(e) => setBusinessName(e.target.value)}
                        placeholder="Your Organization Name"
                        maxLength={100}
                        required
                        className="flex-1 px-4 py-2 border border-gray-300 rounded-md focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 text-sm"
                    />
                    <button
                        type="submit"
                        disabled={saving || businessName.trim() === profile?.businessName}
                        className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed text-sm font-medium transition-colors"
                    >
                        {saving ? 'Saving...' : 'Save'}
                    </button>
                </form>

                {message && (
                    <div className={`mt-4 p-3 rounded-md text-sm ${message.type === 'success' ? 'bg-green-50 text-green-800 border border-green-200' : 'bg-red-50 text-red-800 border border-red-200'}`}>
                        {message.text}
                    </div>
                )}
            </div>

            {/* Notifications */}
            <div className="bg-white shadow sm:rounded-lg p-6 mb-6">
                <h2 className="text-lg font-semibold text-gray-800 mb-1">Notifications</h2>
                <p className="text-sm text-gray-500 mb-4">Receive email alerts when a compliance scan detects your score has dropped below the threshold.</p>
                <div className="flex items-center justify-between">
                    <div className="flex items-center gap-3">
                        <span className="text-sm text-gray-700 font-medium">Compliance Alert Emails</span>
                        {notifSaving && <span className="text-xs text-gray-400">Saving…</span>}
                    </div>
                    <button
                        id="notifications-toggle"
                        type="button"
                        role="switch"
                        aria-checked={notificationsEnabled}
                        onClick={handleNotificationsToggle}
                        disabled={notifSaving}
                        className={`relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-2 disabled:opacity-50 ${notificationsEnabled ? 'bg-indigo-600' : 'bg-gray-200'}`}
                    >
                        <span
                            className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${notificationsEnabled ? 'translate-x-5' : 'translate-x-0'}`}
                        />
                    </button>
                </div>
            </div>

            {/* Team Members */}
            <div className="bg-white shadow sm:rounded-lg">
                <div className="px-6 py-4 border-b border-gray-200 flex justify-between items-center">
                    <div>
                        <h2 className="text-lg font-semibold text-gray-800">Team Members</h2>
                        <p className="text-xs text-gray-400 mt-0.5">{members.length} member{members.length !== 1 ? 's' : ''}</p>
                    </div>
                    <Link
                        to="/invite-users"
                        className="px-4 py-1.5 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 text-sm font-medium transition-colors"
                    >
                        + Invite
                    </Link>
                </div>

                {members.length === 0 ? (
                    <div className="p-8 text-center text-gray-400">No members found</div>
                ) : (
                    <div className="overflow-x-auto">
                        <table className="min-w-full divide-y divide-gray-200">
                            <thead className="bg-gray-50">
                                <tr>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Email</th>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Role</th>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Joined</th>
                                    <th className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">Actions</th>
                                </tr>
                            </thead>
                            <tbody className="bg-white divide-y divide-gray-200">
                                {members.map((m) => {
                                    const isSelf = m.email === profile?.email;
                                    return (
                                        <tr key={m.email} className="hover:bg-gray-50">
                                            <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-900">
                                                {m.email}
                                                {isSelf && (
                                                    <span className="ml-2 text-xs text-gray-400">(you)</span>
                                                )}
                                            </td>
                                            <td className="px-6 py-4 whitespace-nowrap text-sm">
                                                {isSelf ? (
                                                    <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${roleStyles[m.role] || roleStyles.ReadOnly}`}>
                                                        {m.role}
                                                    </span>
                                                ) : (
                                                    <select
                                                        value={m.role}
                                                        onChange={(e) => handleRoleChange(m.email, e.target.value)}
                                                        className="text-xs border border-gray-300 rounded-md px-2 py-1 bg-white focus:ring-2 focus:ring-indigo-500 cursor-pointer"
                                                    >
                                                        {ROLES.map(r => (
                                                            <option key={r} value={r}>{r}</option>
                                                        ))}
                                                    </select>
                                                )}
                                            </td>
                                            <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{formatDate(m.createdAt)}</td>
                                            <td className="px-6 py-4 whitespace-nowrap text-right text-sm">
                                                {!isSelf && (
                                                    <button
                                                        onClick={() => handleRemove(m.email)}
                                                        className="text-red-600 hover:text-red-800 font-medium text-xs"
                                                    >
                                                        Remove
                                                    </button>
                                                )}
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                )}

                {/* Role Descriptions */}
                <div className="px-6 py-4 bg-gray-50 border-t border-gray-200">
                    <p className="text-xs font-medium text-gray-500 mb-2">Role Permissions</p>
                    <div className="grid grid-cols-1 sm:grid-cols-3 gap-2 text-xs text-gray-500">
                        <div>
                            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${roleStyles.Admin}`}>Admin</span>
                            <span className="ml-1">Full access. Manage users, connections, scans.</span>
                        </div>
                        <div>
                            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${roleStyles.Viewer}`}>Viewer</span>
                            <span className="ml-1">View dashboard &amp; details. No changes.</span>
                        </div>
                        <div>
                            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium ${roleStyles.ReadOnly}`}>ReadOnly</span>
                            <span className="ml-1">Dashboard view only.</span>
                        </div>
                    </div>
                </div>
            </div>

            {/* Tenant Info */}
            <div className="mt-6 bg-gray-50 rounded-lg p-4 text-xs text-gray-400">
                <p>Tenant ID: <code className="bg-gray-100 px-1 py-0.5 rounded">{profile?.tenantId}</code></p>
            </div>

            {/* Platform admin panels. The API returns 403 unless PLATFORM_ADMIN_EMAILS includes the caller. */}
            <PlatformCustomers />
            <PlatformEconomics />
        </div>
    );
};

/* ── Platform Customers Card ── */
const PlatformCustomers = () => {
    const [data, setData] = React.useState(null);
    const [loading, setLoading] = React.useState(true);
    const [expanded, setExpanded] = React.useState(true);
    const [search, setSearch] = React.useState('');

    React.useEffect(() => {
        client.get('/platform/customers')
            .then(d => { setData(d); setLoading(false); })
            .catch(() => { setData(null); setLoading(false); });
    }, []);

    // Only render for platform admins (non-admins get 403 → data stays null)
    if (!loading && !data) return null;
    if (loading) return (
        <div className="mt-6 bg-white shadow sm:rounded-lg p-6 animate-pulse">
            <div className="h-6 bg-gray-200 rounded w-56 mb-4"></div>
            <div className="h-40 bg-gray-200 rounded"></div>
        </div>
    );

    const tierBadge = (tier) => {
        const styles = {
            pro:        'bg-green-100 text-green-800',
            free_trial: 'bg-amber-100 text-amber-700',
            disabled:   'bg-red-100 text-red-700',
        };
        const labels = { pro: 'Pro', free_trial: 'Trial', disabled: 'Disabled' };
        return (
            <span className={`inline-flex items-center px-2 py-0.5 rounded-full text-xs font-semibold ${styles[tier] || 'bg-gray-100 text-gray-500'}`}>
                {labels[tier] || tier}
            </span>
        );
    };

    const formatDate = (ts) => {
        if (!ts) return '—';
        return new Date(ts * 1000).toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
    };

    const { customers = [], total, pro, trial, disabled } = data;
    const filtered = customers.filter(c => {
        const q = search.toLowerCase();
        if (!q) return true;
        return (
            (c.businessName || '').toLowerCase().includes(q) ||
            (c.adminEmails || []).some(e => e.toLowerCase().includes(q)) ||
            (c.tenantId || '').toLowerCase().includes(q)
        );
    });

    return (
        <div className="mt-6 bg-white shadow sm:rounded-lg overflow-hidden">
            {/* Header */}
            <button
                onClick={() => setExpanded(!expanded)}
                className="w-full px-6 py-4 flex items-center justify-between hover:bg-gray-50 transition-colors"
            >
                <div className="flex items-center gap-3">
                    <span className="text-lg">🏢</span>
                    <h2 className="text-lg font-semibold text-gray-800">Customer Organizations</h2>
                    <span className="text-xs bg-red-100 text-red-700 px-2 py-0.5 rounded-full font-medium">Platform Admin</span>
                </div>
                <div className="flex items-center gap-3">
                    <span className="text-xs text-gray-400">{total} total · {pro} pro · {trial} trial{disabled ? ` · ${disabled} disabled` : ''}</span>
                    <span className="text-gray-400 text-sm">{expanded ? '▲' : '▼'}</span>
                </div>
            </button>

            {expanded && (
                <div className="border-t border-gray-100">
                    {/* Search */}
                    <div className="px-6 py-3 border-b border-gray-100">
                        <input
                            type="text"
                            placeholder="Search by org name, admin email, or tenant ID…"
                            value={search}
                            onChange={e => setSearch(e.target.value)}
                            className="w-full max-w-sm px-3 py-1.5 text-sm border border-gray-300 rounded-md focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500"
                        />
                    </div>

                    {/* Table */}
                    <div className="overflow-x-auto">
                        <table className="min-w-full divide-y divide-gray-200 text-sm">
                            <thead className="bg-gray-50">
                                <tr>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Organization</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Tier</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Admin(s)</th>
                                    <th className="px-4 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">Members</th>
                                    <th className="px-4 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">Connections</th>
                                    <th className="px-4 py-3 text-center text-xs font-medium text-gray-500 uppercase tracking-wider">Accounts</th>
                                    <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Signed Up</th>
                                </tr>
                            </thead>
                            <tbody className="bg-white divide-y divide-gray-100">
                                {filtered.length === 0 ? (
                                    <tr>
                                        <td colSpan={7} className="px-4 py-8 text-center text-gray-400">No organizations found</td>
                                    </tr>
                                ) : filtered.map(c => (
                                    <tr key={c.tenantId} className="hover:bg-gray-50 transition-colors">
                                        <td className="px-4 py-3">
                                            <div className="font-medium text-gray-900">{c.businessName}</div>
                                            <div className="text-xs text-gray-400 font-mono mt-0.5">{c.tenantId}</div>
                                        </td>
                                        <td className="px-4 py-3">{tierBadge(c.tier)}</td>
                                        <td className="px-4 py-3">
                                            <div className="space-y-0.5">
                                                {(c.adminEmails || []).map(e => (
                                                    <div key={e} className="text-xs text-gray-600">{e}</div>
                                                ))}
                                                {(c.adminEmails || []).length === 0 && <span className="text-xs text-gray-400">—</span>}
                                            </div>
                                        </td>
                                        <td className="px-4 py-3 text-center text-gray-700">{c.memberCount}</td>
                                        <td className="px-4 py-3 text-center text-gray-700">{c.connectionCount}</td>
                                        <td className="px-4 py-3 text-center font-medium text-gray-900">{c.totalAccounts}</td>
                                        <td className="px-4 py-3 text-gray-500">{formatDate(c.createdAt)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </div>
            )}
        </div>
    );
};

/* ── Platform Economics Card ── */
const PlatformEconomics = () => {
    const [data, setData] = React.useState(null);
    const [loading, setLoading] = React.useState(true);
    const [expanded, setExpanded] = React.useState(false);

    React.useEffect(() => {
        client.get('/admin/costs')
            .then(d => { setData(d); setLoading(false); })
            .catch(() => { setData(null); setLoading(false); });
    }, []);

    if (loading) return (
        <div className="mt-6 bg-white shadow sm:rounded-lg p-6 animate-pulse">
            <div className="h-6 bg-gray-200 rounded w-48 mb-4"></div>
            <div className="h-32 bg-gray-200 rounded"></div>
        </div>
    );

    if (!data || !data.costs) return null;

    const { costs, tenants = {}, usage = {}, unitEconomics = {} } = data;

    // Mini cost trend chart
    const dailyCosts = costs.dailyCosts || [];
    const maxCost = Math.max(...dailyCosts.map(d => d.total), 0.01);
    const chartW = 400, chartH = 60, pad = 4;

    return (
        <div className="mt-6 bg-white shadow sm:rounded-lg overflow-hidden">
            <button
                onClick={() => setExpanded(!expanded)}
                className="w-full px-6 py-4 flex items-center justify-between hover:bg-gray-50 transition-colors"
            >
                <div className="flex items-center gap-3">
                    <span className="text-lg">📊</span>
                    <h2 className="text-lg font-semibold text-gray-800">Platform Economics</h2>
                    <span className="text-xs bg-purple-100 text-purple-700 px-2 py-0.5 rounded-full font-medium">Internal</span>
                </div>
                <span className="text-gray-400 text-sm">{expanded ? '▲' : '▼'}</span>
            </button>

            {expanded && (
                <div className="px-6 pb-6 border-t border-gray-100 pt-4">
                    {/* KPI Cards */}
                    <div className="grid grid-cols-2 md:grid-cols-3 gap-3 mb-6">
                        <div className="bg-gray-50 rounded-lg p-3 text-center">
                            <div className="text-2xl font-bold text-gray-900">${(costs.monthlyTotal || 0).toFixed(2)}</div>
                            <div className="text-xs text-gray-500 mt-1">30-Day AWS Cost</div>
                        </div>
                        <div className="bg-gray-50 rounded-lg p-3 text-center">
                            <div className="text-2xl font-bold text-gray-900">{usage.totalAccounts || 0}</div>
                            <div className="text-xs text-gray-500 mt-1">Total Accounts</div>
                        </div>
                        <div className="bg-gray-50 rounded-lg p-3 text-center">
                            <div className="text-2xl font-bold text-gray-900">${unitEconomics.costPerAccount || 0}</div>
                            <div className="text-xs text-gray-500 mt-1">AWS cost / account</div>
                        </div>
                    </div>

                    {/* Cost Trend Mini Chart */}
                    {dailyCosts.length > 1 && (
                        <div className="mb-6">
                            <h3 className="text-sm font-medium text-gray-700 mb-2">Daily Cost Trend (30 days)</h3>
                            <svg viewBox={`0 0 ${chartW} ${chartH}`} className="w-full max-w-lg" style={{ height: '60px' }}>
                                {/* Bars */}
                                {dailyCosts.map((d, i) => {
                                    const barW = Math.max((chartW - pad * 2) / dailyCosts.length - 1, 2);
                                    const barH = Math.max((d.total / maxCost) * (chartH - pad * 2), 1);
                                    return (
                                        <g key={i}>
                                            <rect
                                                x={pad + i * ((chartW - pad * 2) / dailyCosts.length)}
                                                y={chartH - pad - barH}
                                                width={barW}
                                                height={barH}
                                                fill="#6366f1"
                                                opacity={0.7}
                                                rx={1}
                                            />
                                            <title>{d.date}: ${d.total.toFixed(2)}</title>
                                        </g>
                                    );
                                })}
                            </svg>
                        </div>
                    )}

                    {/* Two-column detail */}
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                        {/* Service Breakdown */}
                        <div>
                            <h3 className="text-sm font-medium text-gray-700 mb-2">Cost by Service</h3>
                            <div className="space-y-1.5">
                                {Object.entries(costs.byService || {}).slice(0, 8).map(([svc, cost]) => (
                                    <div key={svc} className="flex items-center gap-2 text-xs">
                                        <div className="flex-1 truncate text-gray-600">{svc}</div>
                                        <div className="w-24 bg-gray-100 rounded-full h-2">
                                            <div
                                                className="bg-indigo-500 h-2 rounded-full"
                                                style={{ width: `${Math.min((cost / costs.monthlyTotal) * 100, 100)}%` }}
                                            />
                                        </div>
                                        <div className="w-16 text-right font-mono text-gray-700">${cost.toFixed(2)}</div>
                                    </div>
                                ))}
                            </div>
                        </div>

                        {/* Tenant & Usage Metrics */}
                        <div>
                            <h3 className="text-sm font-medium text-gray-700 mb-2">Tenant Breakdown</h3>
                            <table className="w-full text-xs">
                                <tbody>
                                    <tr className="border-b border-gray-50">
                                        <td className="py-1.5 text-gray-500">Total Tenants</td>
                                        <td className="py-1.5 text-right font-medium">{tenants.total || 0}</td>
                                    </tr>
                                    <tr className="border-b border-gray-50">
                                        <td className="py-1.5 text-gray-500">Pro</td>
                                        <td className="py-1.5 text-right font-medium text-green-600">{tenants.pro || 0}</td>
                                    </tr>
                                    <tr className="border-b border-gray-50">
                                        <td className="py-1.5 text-gray-500">Trial</td>
                                        <td className="py-1.5 text-right font-medium text-yellow-600">{tenants.trial || 0}</td>
                                    </tr>
                                    <tr className="border-b border-gray-50">
                                        <td className="py-1.5 text-gray-500">Connections</td>
                                        <td className="py-1.5 text-right font-medium">{usage.totalConnections || 0}</td>
                                    </tr>
                                    <tr>
                                        <td className="py-1.5 text-gray-500">Avg Scan Duration</td>
                                        <td className="py-1.5 text-right font-medium">{usage.avgScanDurationSeconds || 0}s</td>
                                    </tr>
                                </tbody>
                            </table>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};

export default AdminSettings;
