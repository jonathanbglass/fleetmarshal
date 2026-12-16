import React, { useEffect, useState, useContext } from 'react';
import { Link } from 'react-router-dom';
import { client } from '../api/client';
import { useToast } from '../components/Toast';
import AlertDialog from '../components/AlertDialog';
import RowActionsMenu from '../components/RowActionsMenu';
import { ProfileContext } from '../App';
import MgmtRoleDeploy from '../components/MgmtRoleDeploy';
import MemberStackSetGuide from '../components/MemberStackSetGuide';
import { accountIdFromRoleArn, isAwsAccountId } from '../onboarding/mba';
import { canSetDemoFlag } from '../demoAdmin';

function shortenArn(arn) {
    if (!arn) return '—';
    const rolePart = arn.match(/role\/[^/]+$/);
    if (rolePart) return rolePart[0];
    if (arn.length <= 40) return arn;
    return `${arn.slice(0, 18)}…${arn.slice(-14)}`;
}

function orgRoleBadgeClass(orgRole) {
    if (orgRole === 'master') return 'bg-indigo-100 text-indigo-800';
    if (orgRole === 'source') return 'bg-slate-100 text-slate-800';
    return 'bg-gray-100 text-gray-600';
}

/** Simple status glyph for connection rows (replaces word pills). */
function ConnectionStatusIcon({ status }) {
    const normalized = String(status || 'Connected').trim().toLowerCase();
    const label = status || 'Connected';

    if (normalized.includes('error') || normalized.includes('fail') || normalized === 'disconnected') {
        return (
            <span
                title={label}
                aria-label={label}
                className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-red-100 text-red-700"
            >
                <svg className="h-3.5 w-3.5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                    <path d="M6.28 5.22a.75.75 0 00-1.06 1.06L8.94 10l-3.72 3.72a.75.75 0 101.06 1.06L10 11.06l3.72 3.72a.75.75 0 101.06-1.06L11.06 10l3.72-3.72a.75.75 0 00-1.06-1.06L10 8.94 6.28 5.22z" />
                </svg>
            </span>
        );
    }

    if (normalized.includes('pending') || normalized.includes('progress') || normalized.includes('connecting')) {
        return (
            <span
                title={label}
                aria-label={label}
                className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-amber-100 text-amber-700"
            >
                <svg className="h-3.5 w-3.5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                    <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm.75-13a.75.75 0 00-1.5 0v5c0 .414.336.75.75.75h4a.75.75 0 000-1.5h-3.25V5z" clipRule="evenodd" />
                </svg>
            </span>
        );
    }

    return (
        <span
            title={label}
            aria-label={label}
            className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-green-100 text-green-700"
        >
            <svg className="h-3.5 w-3.5" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                <path fillRule="evenodd" d="M16.704 4.153a.75.75 0 01.143 1.052l-8 10.5a.75.75 0 01-1.127.075l-4.5-4.5a.75.75 0 011.06-1.06l3.894 3.893 7.48-9.817a.75.75 0 011.05-.143z" clipRule="evenodd" />
            </svg>
        </span>
    );
}

const Connections = () => {
    const profile = useContext(ProfileContext);
    const [connections, setConnections] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState(null);
    const { addToast, ToastContainer } = useToast();

    // Form State
    const [roleArn, setRoleArn] = useState('');
    const [name, setName] = useState('');
    const [externalId, setExternalId] = useState('');
    const [isSubmitting, setIsSubmitting] = useState(false);
    const [formError, setFormError] = useState(null);
    const [role, setRole] = useState(null);
    const [userEmail, setUserEmail] = useState(null);
    const [isAddOpen, setIsAddOpen] = useState(false);
    const [enableAdoption, setEnableAdoption] = useState(false);
    const [mbaAccountId, setMbaAccountId] = useState('');

    // Edit State
    const [editingId, setEditingId] = useState(null);
    const [editName, setEditName] = useState('');
    const [editRoleArn, setEditRoleArn] = useState('');
    const [editIsDemo, setEditIsDemo] = useState(false);
    const [isEditing, setIsEditing] = useState(false);

    // Disconnect scope dialog (Admin)
    const [disconnectTarget, setDisconnectTarget] = useState(null);
    const [restoreRemediations, setRestoreRemediations] = useState(false);
    const [deleteMemberRoles, setDeleteMemberRoles] = useState(false);
    const [deleteBaseline, setDeleteBaseline] = useState(false);
    const [deleteMgmtStack, setDeleteMgmtStack] = useState(false);
    const [isDisconnecting, setIsDisconnecting] = useState(false);
    const [updatingStackId, setUpdatingStackId] = useState(null);

    const fetchProfile = () => {
        if (profile?.role) {
            setRole(profile.role);
            if (profile.email) setUserEmail(profile.email);
            if (profile.mbaAccountId) setMbaAccountId(profile.mbaAccountId);
            return;
        }
        client.get('/profile')
            .then(data => {
                setRole(data.role);
                if (data.email) setUserEmail(data.email);
                if (data.mbaAccountId) setMbaAccountId(data.mbaAccountId);
            })
            .catch(err => console.error(err));
    };

    const fetchConnections = () => {
        client.get('/connections')
            .then(data => {
                setConnections(Array.isArray(data) ? data : []);
                setLoading(false);
            })
            .catch(error => {
                console.error('Error:', error);
                setError('Failed to load connections.');
                setLoading(false);
            });
    };

    const generateUUID = () => {
        if (window.crypto && window.crypto.randomUUID) {
            return window.crypto.randomUUID();
        }
        return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, function (c) {
            var r = Math.random() * 16 | 0, v = c == 'x' ? r : (r & 0x3 | 0x8);
            return v.toString(16);
        });
    };

    useEffect(() => {
        fetchProfile();
    }, [profile]);

    useEffect(() => {
        fetchConnections();
        setExternalId(generateUUID());
    }, []);

    const handleAddConnection = async (e) => {
        e.preventDefault();
        setIsSubmitting(true);
        setFormError(null);

        if (mbaAccountId && !isAwsAccountId(mbaAccountId)) {
            setFormError('Management account ID must be 12 digits');
            setIsSubmitting(false);
            return;
        }
        const arnAccount = accountIdFromRoleArn(roleArn);
        if (mbaAccountId && arnAccount && arnAccount !== mbaAccountId.trim()) {
            setFormError(`Role ARN account ${arnAccount} does not match management account ID ${mbaAccountId.trim()}.`);
            setIsSubmitting(false);
            return;
        }

        try {
            await client.post('/connections', {
                name,
                roleArn,
                externalId,
                accessMode: enableAdoption ? 'manage' : 'read-only',
            });
            if (isAwsAccountId(mbaAccountId)) {
                try {
                    await client.put('/tenant', { mbaAccountId: mbaAccountId.trim() });
                } catch {
                    /* MBA id is local validation; tenant persist is best-effort */
                }
            }
            fetchConnections();
            setName('');
            setRoleArn('');
            setExternalId(generateUUID());
        } catch (err) {
            setFormError(err.message);
        } finally {
            setIsSubmitting(false);
        }
    };

    
    const handleUpdateStack = async (conn) => {
        if (!window.confirm(
            `Update CloudFormation stack FleetMarshal-MgmtRole for "${conn.name}" to the latest FleetMarshal template?\n\n`
            + 'This keeps the same Role ARN and External ID (no reconnect). '
            + 'If the role was deployed before UpdateStack permissions existed, the first refresh may need a one-time console update.'
        )) return;

        setUpdatingStackId(conn.id);
        try {
            const result = await client.post(`/connections/${conn.id}/update-stack`, {});
            if (result?.updated === false) {
                addToast(result.message || 'Management stack is already up to date.', 'success');
            } else {
                addToast(result?.message || 'Management stack update started in AWS.', 'success');
            }
        } catch (err) {
            addToast(err.message || 'Failed to update management stack', 'error');
        } finally {
            setUpdatingStackId(null);
        }
    };

    const openDisconnect = (conn) => {
        setDisconnectTarget(conn);
        setRestoreRemediations(false);
        setDeleteMemberRoles(false);
        setDeleteBaseline(false);
        setDeleteMgmtStack(false);
    };

    const closeDisconnect = () => {
        if (isDisconnecting) return;
        setDisconnectTarget(null);
    };

    const handleDelete = async () => {
        if (!disconnectTarget) return;
        setIsDisconnecting(true);
        const id = disconnectTarget.id;
        const params = new URLSearchParams();
        if (restoreRemediations) params.set('restoreRemediations', 'true');
        if (deleteMemberRoles) params.set('deleteMemberRoles', 'true');
        if (deleteBaseline) params.set('deleteBaseline', 'true');
        if (deleteMgmtStack) params.set('deleteMgmtStack', 'true');
        const qs = params.toString();
        try {
            const result = await client.delete(`/connections/${id}${qs ? `?${qs}` : ''}`);
            setDisconnectTarget(null);
            fetchConnections();
            if (result?.cleanup?.warnings?.length) {
                addToast(result.cleanup.warnings.join(' '), 'error');
            } else if (restoreRemediations || deleteMemberRoles || deleteBaseline || deleteMgmtStack) {
                const bits = [];
                if (restoreRemediations) {
                    const n = result?.restore?.revertedCount;
                    bits.push(typeof n === 'number' ? `restored ${n} remediation(s)` : 'remediation restore');
                }
                if (deleteMemberRoles || deleteBaseline || deleteMgmtStack) bits.push('AWS cleanup started');
                addToast(`Connection disconnected (${bits.join('; ')}).`, 'success');
            } else {
                addToast('Connection disconnected.', 'success');
            }
        } catch (err) {
            addToast(err.message || 'Failed to disconnect connection', 'error');
        } finally {
            setIsDisconnecting(false);
        }
    };

    const startEdit = (conn) => {
        setEditingId(conn.id);
        setEditName(conn.name);
        setEditRoleArn(conn.roleArn);
        setEditIsDemo(conn.isDemo || false);
    };

    const cancelEdit = () => {
        setEditingId(null);
        setEditName('');
        setEditRoleArn('');
        setEditIsDemo(false);
    };

    const handleEdit = async (id) => {
        setIsEditing(true);
        try {
            const payload = { name: editName, roleArn: editRoleArn };
            if (canSetDemoFlag(userEmail)) {
                payload.isDemo = editIsDemo;
            }
            await client.put(`/connections/${id}`, payload);
            setEditingId(null);
            fetchConnections();
        } catch (err) {
            addToast(err.message || 'Failed to update connection', 'error', () => handleEdit(id));
        } finally {
            setIsEditing(false);
        }
    };

    return (
        <>
            <div className="container mx-auto p-4">
                <div className="flex justify-between items-center mb-6">
                    <h1 className="text-2xl font-bold">AWS Connections</h1>
                    {role === 'Admin' && connections.length >= 2 && (
                        <Link to="/migrate" className="px-4 py-2 bg-indigo-600 text-white text-sm rounded-md hover:bg-indigo-700">
                            Migrate / Import
                        </Link>
                    )}
                </div>

                <div className="bg-white shadow sm:rounded-lg p-6 mb-8">
                    <div className="flex justify-between items-center mb-4">
                        <h2 className="text-lg font-medium text-gray-900">Connected Organizations</h2>
                    </div>

                    {loading ? (
                        <div className="p-4 text-gray-500">Loading...</div>
                    ) : error ? (
                        <div className="p-4 text-red-500">{error}</div>
                    ) : connections.length === 0 ? (
                        <div className="p-4 text-gray-500 italic">No organizations connected. Add one below.</div>
                    ) : (
                        <ul className="divide-y divide-gray-100 -mx-2 sm:mx-0" aria-label="Connected organizations">
                            {connections.map((conn) => {
                                const isRowEditing = editingId === conn.id;
                                return (
                                    <li
                                        key={conn.id}
                                        className="rounded-md px-2 py-4 sm:px-3 hover:bg-neutral-50"
                                    >
                                        <div className="flex items-start gap-3">
                                            <div className="mt-0.5 flex shrink-0 items-center gap-1">
                                                <ConnectionStatusIcon status={conn.status} />
                                                {conn.isDemo && (
                                                    <span
                                                        title="Demo connection"
                                                        aria-label="Demo connection"
                                                        className="inline-flex h-5 w-5 items-center justify-center rounded-full bg-amber-100 text-amber-700"
                                                    >
                                                        <svg className="h-3 w-3" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                                                            <path fillRule="evenodd" d="M7 2a1 1 0 00-.894.553L2.382 10H6a1 1 0 01.894 1.447L5.618 15H10a1 1 0 00.894-.553l3.724-7.447A1 1 0 0013.724 5H10a1 1 0 01-.894-1.447L10.382 2H7z" clipRule="evenodd" />
                                                        </svg>
                                                    </span>
                                                )}
                                            </div>

                                            <div className="min-w-0 flex-1">
                                                {isRowEditing ? (
                                                    <div className="space-y-3">
                                                        <div>
                                                            <label className="mb-1 block text-xs font-medium text-gray-500" htmlFor={`edit-name-${conn.id}`}>
                                                                Name
                                                            </label>
                                                            <input
                                                                id={`edit-name-${conn.id}`}
                                                                type="text"
                                                                value={editName}
                                                                onChange={(e) => setEditName(e.target.value)}
                                                                className="w-full rounded border border-gray-300 px-2 py-1.5 text-sm"
                                                            />
                                                        </div>
                                                        <div>
                                                            <label className="mb-1 block text-xs font-medium text-gray-500" htmlFor={`edit-arn-${conn.id}`}>
                                                                Role ARN
                                                            </label>
                                                            <input
                                                                id={`edit-arn-${conn.id}`}
                                                                type="text"
                                                                value={editRoleArn}
                                                                onChange={(e) => setEditRoleArn(e.target.value)}
                                                                className="w-full rounded border border-gray-300 px-2 py-1.5 font-mono text-xs"
                                                            />
                                                        </div>
                                                        <div className="flex flex-wrap items-center gap-3">
                                                            {canSetDemoFlag(userEmail) && (
                                                                <label className="flex items-center gap-1 text-xs text-amber-700">
                                                                    <input
                                                                        type="checkbox"
                                                                        checked={editIsDemo}
                                                                        onChange={(e) => setEditIsDemo(e.target.checked)}
                                                                        className="rounded"
                                                                    />
                                                                    Demo
                                                                </label>
                                                            )}
                                                            <button
                                                                type="button"
                                                                onClick={() => handleEdit(conn.id)}
                                                                disabled={isEditing}
                                                                className="text-xs font-bold text-green-600 hover:text-green-900 disabled:opacity-50"
                                                            >
                                                                {isEditing ? 'Saving...' : 'Save'}
                                                            </button>
                                                            <button
                                                                type="button"
                                                                onClick={cancelEdit}
                                                                className="text-xs font-bold text-gray-600 hover:text-gray-900"
                                                            >
                                                                Cancel
                                                            </button>
                                                        </div>
                                                    </div>
                                                ) : (
                                                    <>
                                                        <div className="flex flex-wrap items-center gap-2">
                                                            <h3 className="truncate text-sm font-semibold text-gray-900">
                                                                {conn.name}
                                                            </h3>
                                                            <span className={`inline-flex rounded-full px-2 text-xs font-semibold leading-5 ${orgRoleBadgeClass(conn.orgRole)}`}>
                                                                {conn.orgRole || 'standalone'}
                                                            </span>
                                                            {conn.accessMode === 'read-only' && (
                                                                <span className="inline-flex rounded-full bg-slate-100 px-2 text-xs font-semibold leading-5 text-slate-700">
                                                                    Read-only
                                                                </span>
                                                            )}
                                                            {conn.isControlTower ? (
                                                                <span className="inline-flex rounded-full bg-purple-100 px-2 text-xs font-semibold leading-5 text-purple-800">
                                                                    Control Tower
                                                                </span>
                                                            ) : (
                                                                <span className="text-xs text-gray-500">Standard</span>
                                                            )}
                                                        </div>
                                                        <dl className="mt-1.5 flex flex-col gap-1 text-xs text-gray-500 sm:flex-row sm:flex-wrap sm:items-center sm:gap-x-4 sm:gap-y-1">
                                                            <div className="flex min-w-0 items-center gap-1.5">
                                                                <dt className="shrink-0 font-medium text-gray-400">Org</dt>
                                                                <dd className="font-mono text-gray-600">{conn.orgId || '—'}</dd>
                                                            </div>
                                                            <div className="flex min-w-0 items-center gap-1.5">
                                                                <dt className="shrink-0 font-medium text-gray-400">Role</dt>
                                                                <dd className="min-w-0">
                                                                    <button
                                                                        type="button"
                                                                        title={conn.roleArn || 'No role ARN'}
                                                                        aria-label={conn.roleArn ? `Copy role ARN ${conn.roleArn}` : 'No role ARN'}
                                                                        className="max-w-full truncate font-mono text-gray-600 hover:text-indigo-700 hover:underline"
                                                                        onClick={() => {
                                                                            if (!conn.roleArn) return;
                                                                            navigator.clipboard.writeText(conn.roleArn);
                                                                            addToast('Role ARN copied', 'success');
                                                                        }}
                                                                    >
                                                                        {shortenArn(conn.roleArn)}
                                                                    </button>
                                                                </dd>
                                                            </div>
                                                        </dl>
                                                    </>
                                                )}
                                            </div>

                                            {role === 'Admin' && !isRowEditing && (
                                                <div className="shrink-0">
                                                    <RowActionsMenu
                                                        label={`Actions for ${conn.name}`}
                                                        items={[
                                                            {
                                                                key: 'edit',
                                                                label: 'Edit',
                                                                tooltip: 'Rename this connection or change its assume-role ARN',
                                                                onClick: () => startEdit(conn),
                                                            },
                                                            {
                                                                key: 'update-stack',
                                                                label: updatingStackId === conn.id ? 'Updating…' : 'Update stack',
                                                                tooltip: 'Update FleetMarshal-MgmtRole to the latest template without reconnecting',
                                                                disabled: !!updatingStackId,
                                                                onClick: () => handleUpdateStack(conn),
                                                            },
                                                            ...(conn.orgRole !== 'master'
                                                                ? [{
                                                                    key: 'set-master',
                                                                    label: 'Set Master',
                                                                    tooltip: 'Use this organization as the Master for Migrate / Import',
                                                                    onClick: async () => {
                                                                        try {
                                                                            await client.put(`/connections/${conn.id}`, { orgRole: 'master' });
                                                                            fetchConnections();
                                                                        } catch (err) {
                                                                            addToast(err.message, 'error');
                                                                        }
                                                                    },
                                                                }]
                                                                : []),
                                                            {
                                                                key: 'import',
                                                                label: 'Import…',
                                                                tooltip: 'Open Migrate to import accounts from this organization',
                                                                to: `/migrate?source=${conn.id}`,
                                                            },
                                                            { key: 'sep', separator: true },
                                                            {
                                                                key: 'disconnect',
                                                                label: 'Disconnect',
                                                                tooltip: 'Remove this connection and optionally clean up AWS resources',
                                                                destructive: true,
                                                                onClick: () => openDisconnect(conn),
                                                            },
                                                        ]}
                                                    />
                                                </div>
                                            )}
                                        </div>
                                    </li>
                                );
                            })}
                        </ul>
                    )}

                    {role === 'Admin' && (
                        <div className="border-t pt-6">
                            <button
                                onClick={() => setIsAddOpen(!isAddOpen)}
                                className="flex items-center justify-between w-full text-left focus:outline-none"
                            >
                                <h2 className="text-lg font-medium text-gray-900">Add New Organization</h2>
                                <span className="text-indigo-600 font-medium">
                                    {isAddOpen ? 'Roll-up' : 'Expand'}
                                </span>
                            </button>

                            {isAddOpen && (
                                <div className="mt-6 animate-fade-in-down">
                                    {formError && (
                                        <div className="bg-red-50 border-l-4 border-red-400 p-4 mb-4">
                                            <p className="text-red-700">{formError}</p>
                                        </div>
                                    )}

                                    {/* Step 1: Deploy IAM Role (same copy as Onboarding) */}
                                    <div className="mb-6 bg-blue-50 p-4 rounded-md">
                                        <h3 className="text-sm font-bold text-blue-800 uppercase mb-2">Step 1: Deploy IAM Role in the management account</h3>
                                        <p className="text-sm text-blue-700 mb-3">
                                            Same path as <Link to="/onboarding" className="underline font-medium">first-time onboarding</Link>:
                                            create <strong className="font-mono">FleetMarshalRole</strong> via CloudFormation in the org MBA.
                                            Already connected? Use <strong>Update stack</strong> on the row to refresh the template.
                                        </p>
                                        <MgmtRoleDeploy
                                            externalId={externalId}
                                            enableAdoption={enableAdoption}
                                            onEnableAdoptionChange={setEnableAdoption}
                                        />
                                    </div>

                                    {/* Step 2: Copy Role ARN */}
                                    <div className="mb-6 bg-green-50 p-4 rounded-md">
                                        <h3 className="text-sm font-bold text-green-800 uppercase mb-2">Step 2: Copy the Role ARN</h3>
                                        <p className="text-sm text-green-700">
                                            After the CloudFormation stack completes, go to the <strong>Outputs</strong> tab and
                                            copy the <strong className="font-mono">RoleArn</strong> value. It will look like:{' '}
                                            <code className="bg-green-100 px-1 rounded text-xs">arn:aws:iam::123456789012:role/FleetMarshalRole</code>
                                        </p>
                                    </div>

                                    {/* Step 3: Enter Connection Details */}
                                    <form onSubmit={handleAddConnection} className="space-y-4">
                                        <div>
                                            <h3 className="text-sm font-bold text-gray-700 uppercase mb-2">Step 3: Enter Connection Details</h3>
                                            <label htmlFor="mbaAccountId" className="block text-sm font-medium text-gray-700">Management account ID</label>
                                            <input
                                                type="text"
                                                name="mbaAccountId"
                                                id="mbaAccountId"
                                                inputMode="numeric"
                                                className="mt-1 mb-4 block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 font-mono focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 sm:text-sm"
                                                placeholder="12-digit MBA ID"
                                                value={mbaAccountId}
                                                onChange={(e) => setMbaAccountId(e.target.value.replace(/\D/g, '').slice(0, 12))}
                                            />
                                            <label htmlFor="name" className="block text-sm font-medium text-gray-700">Organization Name</label>
                                            <input
                                                type="text"
                                                name="name"
                                                id="name"
                                                required
                                                className="mt-1 block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 sm:text-sm"
                                                placeholder="e.g. Production Org"
                                                value={name}
                                                onChange={(e) => setName(e.target.value)}
                                            />
                                        </div>
                                        <div>
                                            <label htmlFor="externalId" className="block text-sm font-medium text-gray-700">External ID (Auto-generated)</label>
                                            <input
                                                type="text"
                                                name="externalId"
                                                id="externalId"
                                                className="mt-1 block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 bg-gray-50 focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 sm:text-sm"
                                                value={externalId}
                                                readOnly
                                            />
                                            <p className="mt-1 text-xs text-gray-500">This ID is already embedded in the CloudFormation template above.</p>
                                        </div>
                                        <div>
                                            <label htmlFor="roleArn" className="block text-sm font-medium text-gray-700">IAM Role ARN</label>
                                            <input
                                                type="text"
                                                name="roleArn"
                                                id="roleArn"
                                                required
                                                className="mt-1 block w-full border border-gray-300 rounded-md shadow-sm py-2 px-3 focus:outline-none focus:ring-indigo-500 focus:border-indigo-500 sm:text-sm"
                                                placeholder="arn:aws:iam::123456789012:role/FleetMarshalRole"
                                                value={roleArn}
                                                onChange={(e) => setRoleArn(e.target.value)}
                                            />
                                        </div>
                                        <button
                                            type="submit"
                                            disabled={isSubmitting}
                                            className="inline-flex justify-center py-2 px-4 border border-transparent shadow-sm text-sm font-medium rounded-md text-white bg-indigo-600 hover:bg-indigo-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-indigo-500 disabled:opacity-50"
                                        >
                                            {isSubmitting ? 'Connecting...' : 'Connect & Validate'}
                                        </button>
                                    </form>

                                    <div className="mt-6 bg-amber-50 border border-amber-200 rounded-md p-4">
                                        <h3 className="text-sm font-bold text-amber-900 uppercase mb-2">Step 4: Member roles StackSet</h3>
                                        <p className="text-xs text-amber-800 mb-3">
                                            Required for member-account scans. Skipping this is the usual cause of “0 Accounts Found”.
                                        </p>
                                        <MemberStackSetGuide mbaAccountId={mbaAccountId} />
                                    </div>
                                </div>
                            )}
                        </div>
                    )}
                </div>
            </div>
            
            <AlertDialog
                open={!!disconnectTarget}
                onClose={closeDisconnect}
                onConfirm={handleDelete}
                title={disconnectTarget ? `Disconnect “${disconnectTarget.name}”?` : 'Disconnect connection?'}
                description="Removes this organization from FleetMarshal. Choose whether to also tear down AWS CloudFormation that FleetMarshal deployed."
                confirmLabel={isDisconnecting ? 'Disconnecting…' : 'Disconnect'}
                cancelLabel="Cancel"
                variant="destructive"
                confirmDisabled={isDisconnecting}
            >
                <div className="space-y-3 text-sm text-gray-700">
                    <p className="font-medium text-gray-900">Restore and AWS cleanup (optional)</p>
                    <label className="flex items-start gap-2 cursor-pointer">
                        <input
                            type="checkbox"
                            className="mt-1"
                            checked={restoreRemediations}
                            disabled={isDisconnecting}
                            onChange={(e) => setRestoreRemediations(e.target.checked)}
                        />
                        <span>
                            <span className="font-medium">Restore FleetMarshal remediations</span>
                            <span className="block text-xs text-gray-500">
                                Reverts settings FleetMarshal changed (uses pre-remediation snapshots). Runs before CloudFormation cleanup.
                                Does <strong>not</strong> rewrite org SCPs/OUs from the ORIGINAL inventory.
                            </span>
                        </span>
                    </label>
                    <label className="flex items-start gap-2 cursor-pointer">
                        <input
                            type="checkbox"
                            className="mt-1"
                            checked={deleteMemberRoles}
                            disabled={isDisconnecting}
                            onChange={(e) => setDeleteMemberRoles(e.target.checked)}
                        />
                        <span>
                            <span className="font-medium">Member roles StackSet</span>
                            <span className="block text-xs text-gray-500">
                                Deletes <code className="text-xs">FleetMarshal-Member-Roles</code> stack instances (scan/remediation roles in member accounts).
                            </span>
                        </span>
                    </label>
                    <label className="flex items-start gap-2 cursor-pointer">
                        <input
                            type="checkbox"
                            className="mt-1"
                            checked={deleteBaseline}
                            disabled={isDisconnecting}
                            onChange={(e) => setDeleteBaseline(e.target.checked)}
                        />
                        <span>
                            <span className="font-medium">Security baseline StackSet</span>
                            <span className="block text-xs text-gray-500">
                                Deletes <code className="text-xs">FleetMarshal-SecurityBaseline</code> across member accounts.
                            </span>
                        </span>
                    </label>
                    {deleteBaseline && (
                        <div className="rounded-md border border-red-300 bg-red-50 p-3 text-xs text-red-800" role="alert">
                            <p className="font-semibold">Destructive: removing the security baseline</p>
                            <p className="mt-1">
                                This permanently deletes the <code className="text-xs">FleetMarshal-SecurityBaseline</code> StackSet
                                and its stack instances. Baseline StackSet resources are removed from member accounts.
                                Prefer enabling <strong>Restore FleetMarshal remediations</strong> above if you also remediatingly
                                changed settings via the app. Accounts may still need equivalent controls after disconnect.
                            </p>
                        </div>
                    )}
                    <label className="flex items-start gap-2 cursor-pointer">
                        <input
                            type="checkbox"
                            className="mt-1"
                            checked={deleteMgmtStack}
                            disabled={isDisconnecting}
                            onChange={(e) => setDeleteMgmtStack(e.target.checked)}
                        />
                        <span>
                            <span className="font-medium">Management role stack</span>
                            <span className="block text-xs text-gray-500">
                                Deletes <code className="text-xs">FleetMarshal-MgmtRole</code> in the management account (do this last; required to run StackSet cleanup).
                            </span>
                        </span>
                    </label>
                    {(restoreRemediations || deleteMemberRoles || deleteBaseline || deleteMgmtStack) && (
                        <p className="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-md p-2">
                            Requires a working <code className="text-xs">FleetMarshalRole</code>
                            {restoreRemediations ? ' (and member remediation roles for restore)' : ''}
                            {deleteMemberRoles || deleteBaseline || deleteMgmtStack
                                ? ' with CloudFormation disconnect permissions for stack cleanup'
                                : ''}
                            . StackSet removals can take several minutes in AWS after this dialog closes.
                        </p>
                    )}
                </div>
            </AlertDialog>

            <ToastContainer />
        </>
    );
};

export default Connections;
