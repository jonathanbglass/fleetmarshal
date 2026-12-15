import React, { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { client } from '../api/client';
import OrgTree from '../components/OrgTree';

export default function OrgStructure() {
    const [searchParams] = useSearchParams();
    const [connections, setConnections] = useState([]);
    const [connectionId, setConnectionId] = useState(searchParams.get('connection') || '');
    const [tree, setTree] = useState(null);
    const [error, setError] = useState(null);
    const [busy, setBusy] = useState(false);
    const [parentId, setParentId] = useState('');
    const [newName, setNewName] = useState('');
    const [renameId, setRenameId] = useState('');
    const [renameName, setRenameName] = useState('');
    const [iac, setIac] = useState(null);

    const loadConnections = () => {
        client.get('/connections')
            .then(data => {
                const list = Array.isArray(data) ? data : [];
                setConnections(list);
                if (!connectionId) {
                    const master = list.find(c => c.orgRole === 'master') || list[0];
                    if (master) setConnectionId(master.id);
                }
            })
            .catch(err => setError(err.message));
    };

    const loadTree = (id, refresh = false) => {
        if (!id) return;
        setBusy(true);
        setError(null);
        const q = refresh ? '?refresh=true' : '';
        client.get(`/organization/${id}${q}`)
            .then(data => {
                setTree(data);
                const root = (data.structure || [])[0];
                if (root) setParentId(root.id);
            })
            .catch(err => setError(err.message))
            .finally(() => setBusy(false));
    };

    useEffect(() => { loadConnections(); }, []); // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => { if (connectionId) loadTree(connectionId); }, [connectionId]); // eslint-disable-line react-hooks/exhaustive-deps

    const mutate = async (body) => {
        setBusy(true);
        setError(null);
        try {
            await client.post(`/organization/${connectionId}/ou`, body);
            await loadTree(connectionId, true);
        } catch (e) {
            setError(e.message);
        } finally {
            setBusy(false);
        }
    };

    const importIac = async () => {
        setBusy(true);
        setError(null);
        try {
            const result = await client.post(`/organization/${connectionId}/iac/import`, {});
            setIac(result);
        } catch (e) {
            setError(e.message);
        } finally {
            setBusy(false);
        }
    };

    return (
        <div className="max-w-6xl mx-auto p-6">
            <div className="flex justify-between items-center mb-6">
                <div>
                    <h1 className="text-2xl font-bold">Organization structure</h1>
                    <p className="text-sm text-gray-500 mt-1">
                        View and edit Master OUs. Mutations go to AWS now; import Terraform into fleetmarshal-policies to keep GitOps in sync.
                    </p>
                </div>
                <Link to="/connections" className="text-sm text-indigo-600">Connections</Link>
            </div>

            {error && (
                <div className="mb-4 border-l-4 border-red-400 bg-red-50 p-3 text-red-800 text-sm whitespace-pre-wrap">
                    {error}
                </div>
            )}

            <label className="block text-sm font-medium mb-4">Connection
                <select className="mt-1 border rounded px-3 py-2 w-full max-w-md" value={connectionId} onChange={e => setConnectionId(e.target.value)}>
                    <option value="">Select…</option>
                    {connections.map(c => (
                        <option key={c.id} value={c.id}>{c.name} {c.orgRole === 'master' ? '(Master)' : ''}</option>
                    ))}
                </select>
            </label>

            <div className="flex gap-3 mb-4">
                <button disabled={!connectionId || busy} onClick={() => loadTree(connectionId, true)} className="px-3 py-2 bg-white border rounded text-sm disabled:opacity-50">
                    Refresh live tree
                </button>
                <button disabled={!connectionId || busy} onClick={importIac} className="px-3 py-2 bg-indigo-600 text-white rounded text-sm disabled:opacity-50">
                    Generate Terraform import
                </button>
            </div>

            <div className="grid md:grid-cols-2 gap-6">
                <div className="bg-white shadow rounded-lg p-4">
                    <h2 className="font-semibold mb-3">Tree {tree?.cachedAt ? <span className="text-xs font-normal text-gray-400">(cachedAt {tree.cachedAt})</span> : null}</h2>
                    {busy && !tree ? <p className="text-gray-500 text-sm">Loading…</p> : <OrgTree nodes={tree?.structure} />}
                </div>
                <div className="bg-white shadow rounded-lg p-4 space-y-4">
                    <h2 className="font-semibold">Edit OUs</h2>
                    <div>
                        <h3 className="text-sm font-medium mb-1">Create OU</h3>
                        <input className="border rounded px-2 py-1 w-full mb-2 text-sm" placeholder="Parent id (r-… or ou-…)" value={parentId} onChange={e => setParentId(e.target.value)} />
                        <input className="border rounded px-2 py-1 w-full mb-2 text-sm" placeholder="New OU name" value={newName} onChange={e => setNewName(e.target.value)} />
                        <button disabled={busy || !newName || !parentId} onClick={() => mutate({ action: 'create', parentId, name: newName })} className="px-3 py-1 bg-indigo-600 text-white text-sm rounded disabled:opacity-50">Create</button>
                    </div>
                    <div>
                        <h3 className="text-sm font-medium mb-1">Rename OU</h3>
                        <input className="border rounded px-2 py-1 w-full mb-2 text-sm" placeholder="OU id" value={renameId} onChange={e => setRenameId(e.target.value)} />
                        <input className="border rounded px-2 py-1 w-full mb-2 text-sm" placeholder="New name" value={renameName} onChange={e => setRenameName(e.target.value)} />
                        <button disabled={busy || !renameId || !renameName} onClick={() => mutate({ action: 'rename', ouId: renameId, name: renameName })} className="px-3 py-1 bg-indigo-600 text-white text-sm rounded disabled:opacity-50">Rename</button>
                    </div>
                    {iac && (
                        <div>
                            <h3 className="text-sm font-medium mb-1">Generated Terraform</h3>
                            {iac.commitError && <p className="text-xs text-amber-700 mb-1">Commit skipped: {iac.commitError}</p>}
                            <pre className="text-xs bg-gray-50 p-2 rounded overflow-x-auto max-h-64">{iac.terraform}</pre>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
