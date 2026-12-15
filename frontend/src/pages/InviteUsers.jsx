import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { client } from '../api/client';

const InviteUsers = () => {
    const [invitations, setInvitations] = useState([]);
    const [loading, setLoading] = useState(true);
    const [email, setEmail] = useState('');
    const [role, setRole] = useState('Viewer');
    const [sending, setSending] = useState(false);
    const [message, setMessage] = useState(null);

    useEffect(() => {
        loadInvitations();
    }, []);

    const loadInvitations = async () => {
        try {
            const data = await client.get('/invitations');
            setInvitations(data);
        } catch (err) {
            console.error('Failed to load invitations', err);
        } finally {
            setLoading(false);
        }
    };

    const handleInvite = async (e) => {
        e.preventDefault();
        if (!email.trim()) return;
        setSending(true);
        setMessage(null);

        try {
            const result = await client.post('/invitations', {
                email: email.trim().toLowerCase(),
                role,
            });
            setMessage({
                type: 'success',
                text: result.emailSent
                    ? `Invitation sent to ${result.email}`
                    : `Invitation created for ${result.email} (email delivery pending — SES sandbox mode)`,
                link: result.inviteLink,
            });
            setEmail('');
            loadInvitations();
        } catch (err) {
            setMessage({ type: 'error', text: err.message });
        } finally {
            setSending(false);
        }
    };

    const handleDelete = async (token) => {
        if (!window.confirm('Revoke this invitation?')) return;
        try {
            await client.delete(`/invitations/${token}`);
            loadInvitations();
        } catch (err) {
            console.error('Failed to delete invitation', err);
        }
    };

    const handleDeleteUser = async (email) => {
        if (!window.confirm(`Remove ${email} from your organization and delete their account? This cannot be undone.`)) return;
        try {
            await client.delete(`/tenant/members/${encodeURIComponent(email)}`);
            setMessage({ type: 'success', text: `Removed ${email} from organization` });
            loadInvitations();
        } catch (err) {
            setMessage({ type: 'error', text: err.message || 'Failed to delete user' });
        }
    };

    const formatDate = (ts) => {
        if (!ts) return '—';
        return new Date(ts * 1000).toLocaleDateString('en-US', {
            month: 'short', day: 'numeric', year: 'numeric',
            hour: 'numeric', minute: '2-digit',
        });
    };

    const statusBadge = (status) => {
        const styles = {
            pending: 'bg-yellow-100 text-yellow-800',
            accepted: 'bg-green-100 text-green-800',
            expired: 'bg-gray-100 text-gray-600',
        };
        return (
            <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${styles[status] || styles.pending}`}>
                {status}
            </span>
        );
    };

    const roleBadge = (r) => {
        const styles = {
            Admin: 'bg-purple-100 text-purple-800',
            Viewer: 'bg-blue-100 text-blue-800',
        };
        return (
            <span className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium ${styles[r] || 'bg-gray-100 text-gray-800'}`}>
                {r}
            </span>
        );
    };

    return (
        <div className="container mx-auto p-4 max-w-4xl">
            <div className="mb-6">
                <Link to="/dashboard" className="text-indigo-600 hover:text-indigo-800 mb-4 inline-block">&larr; Back to Dashboard</Link>
                <h1 className="text-3xl font-bold text-gray-900">Invite Users</h1>
                <p className="text-gray-500 mt-1">Invite team members to your organization</p>
            </div>

            {/* Invite Form */}
            <div className="bg-white shadow sm:rounded-lg p-6 mb-6">
                <h2 className="text-lg font-semibold text-gray-800 mb-4">Send Invitation</h2>
                <form onSubmit={handleInvite} className="flex flex-col sm:flex-row gap-3">
                    <input
                        type="email"
                        value={email}
                        onChange={(e) => setEmail(e.target.value)}
                        placeholder="colleague@company.com"
                        required
                        className="flex-1 px-4 py-2 border border-gray-300 rounded-md focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 text-sm"
                    />
                    <select
                        value={role}
                        onChange={(e) => setRole(e.target.value)}
                        className="px-4 py-2 border border-gray-300 rounded-md text-sm bg-white focus:ring-2 focus:ring-indigo-500"
                    >
                        <option value="Viewer">Viewer</option>
                        <option value="Admin">Admin</option>
                    </select>
                    <button
                        type="submit"
                        disabled={sending}
                        className="px-6 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700 disabled:opacity-50 disabled:cursor-not-allowed text-sm font-medium transition-colors"
                    >
                        {sending ? 'Sending...' : 'Send Invite'}
                    </button>
                </form>

                {message && (
                    <div className={`mt-4 p-3 rounded-md text-sm ${message.type === 'success' ? 'bg-green-50 text-green-800 border border-green-200' : 'bg-red-50 text-red-800 border border-red-200'}`}>
                        <p>{message.text}</p>
                        {message.link && (
                            <p className="mt-2 text-xs text-gray-500">
                                Invite link: <code className="bg-gray-100 px-1 py-0.5 rounded text-xs break-all">{message.link}</code>
                            </p>
                        )}
                    </div>
                )}
            </div>

            {/* Invitations List */}
            <div className="bg-white shadow sm:rounded-lg">
                <div className="px-6 py-4 border-b border-gray-200">
                    <h2 className="text-lg font-semibold text-gray-800">Invitation History</h2>
                </div>

                {loading ? (
                    <div className="p-8 text-center text-gray-400">Loading...</div>
                ) : invitations.length === 0 ? (
                    <div className="p-8 text-center text-gray-400">
                        <p className="text-lg mb-1">No invitations yet</p>
                        <p className="text-sm">Send your first invitation above</p>
                    </div>
                ) : (
                    <div className="overflow-x-auto">
                        <table className="min-w-full divide-y divide-gray-200">
                            <thead className="bg-gray-50">
                                <tr>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Email</th>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Role</th>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Status</th>
                                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Sent</th>
                                    <th className="px-6 py-3 text-right text-xs font-medium text-gray-500 uppercase tracking-wider">Actions</th>
                                </tr>
                            </thead>
                            <tbody className="bg-white divide-y divide-gray-200">
                                {invitations.map((inv) => (
                                    <tr key={inv.token} className="hover:bg-gray-50">
                                        <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-900">{inv.email}</td>
                                        <td className="px-6 py-4 whitespace-nowrap text-sm">{roleBadge(inv.role)}</td>
                                        <td className="px-6 py-4 whitespace-nowrap text-sm">{statusBadge(inv.status)}</td>
                                        <td className="px-6 py-4 whitespace-nowrap text-sm text-gray-500">{formatDate(inv.createdAt)}</td>
                                        <td className="px-6 py-4 whitespace-nowrap text-right text-sm">
                                            {inv.status === 'pending' && (
                                                <button
                                                    onClick={() => handleDelete(inv.token)}
                                                    className="text-red-600 hover:text-red-800 font-medium"
                                                >
                                                    Revoke
                                                </button>
                                            )}
                                            {inv.status === 'accepted' && (
                                                <button
                                                    onClick={() => handleDeleteUser(inv.email)}
                                                    className="text-red-600 hover:text-red-800 font-medium"
                                                >
                                                    Delete User
                                                </button>
                                            )}
                                        </td>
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

export default InviteUsers;
