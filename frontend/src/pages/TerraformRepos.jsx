import React, { useContext, useEffect, useState } from 'react';
import { client } from '../api/client';
import { ProfileContext } from '../App';
import AlertDialog from '../components/AlertDialog';

const EMPTY_FORM = {
    repo: '',
    branch: 'main',
    mode: 'coexist',
    stateBucket: '',
    stateRegion: '',
    lockTable: '',
    installationId: '',
};

function engineLabel(engine) {
    const paths = (engine.paths || []).join(', ');
    const runs = engine.runsTerraform ? 'runs Terraform' : 'no Terraform command';
    return `${engine.kind} (${runs}) ${paths}`.trim();
}

export default function TerraformRepos() {
    const profile = useContext(ProfileContext);
    const isAdmin = profile?.role === 'Admin';
    const [repos, setRepos] = useState([]);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState(null);
    const [selectedId, setSelectedId] = useState(null);
    const [form, setForm] = useState(EMPTY_FORM);
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState(null);
    const [preview, setPreview] = useState(null);
    const [disconnectId, setDisconnectId] = useState(null);

    const load = async () => {
        setLoading(true);
        setError(null);
        try {
            const data = await client.get('/terraform-repos', { fresh: true });
            const rows = Array.isArray(data) ? data : [];
            setRepos(rows);
            setSelectedId((current) => (
                rows.some((row) => row.id === current) ? current : (rows[0]?.id || null)
            ));
        } catch (err) {
            setError(err.message || 'Could not load Terraform repositories.');
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => {
        load();
    }, []);

    const selected = repos.find((row) => row.id === selectedId) || null;
    const pipeline = selected?.pipeline || {};

    const onField = (key) => (event) => {
        setForm((current) => ({ ...current, [key]: event.target.value }));
    };

    const connect = async (event) => {
        event.preventDefault();
        setBusy(true);
        setNotice(null);
        setError(null);
        try {
            const created = await client.post('/terraform-repos', {
                repo: form.repo.trim(),
                branch: form.branch.trim() || 'main',
                mode: form.mode,
                stateBucket: form.stateBucket.trim(),
                stateRegion: form.stateRegion.trim(),
                lockTable: form.lockTable.trim(),
                installationId: form.installationId.trim(),
            });
            setForm(EMPTY_FORM);
            setNotice(`Connected ${created.repo}. Review the detection before you open a pull request.`);
            await load();
            setSelectedId(created.id);
        } catch (err) {
            setError(err.message || 'Could not connect that repository.');
        } finally {
            setBusy(false);
        }
    };

    const setMode = async (mode) => {
        if (!selected || mode === selected.mode) return;
        setBusy(true);
        setError(null);
        try {
            await client.put(`/terraform-repos/${selected.id}`, { mode });
            setNotice(`Mode is now ${mode}. Open a pull request to propose that pipeline.`);
            await load();
        } catch (err) {
            setError(err.message || 'Could not change the mode.');
        } finally {
            setBusy(false);
        }
    };

    const propose = async (dryRun) => {
        if (!selected) return;
        setBusy(true);
        setNotice(null);
        setError(null);
        setPreview(null);
        try {
            const result = await client.post(`/terraform-repos/${selected.id}/propose`, {
                dryRun,
                mode: selected.mode,
            });
            if (dryRun) {
                setPreview(result.proposal?.files || []);
                setNotice('Preview only. No pull request was opened.');
            } else {
                const url = result.proposal?.pullRequest?.prUrl;
                setNotice(url ? `Pull request opened: ${url}` : 'Pull request opened.');
                await load();
            }
        } catch (err) {
            setError(err.message || 'Could not propose the pipeline.');
        } finally {
            setBusy(false);
        }
    };

    const disconnect = async () => {
        if (!disconnectId) return;
        setBusy(true);
        setError(null);
        try {
            await client.delete(`/terraform-repos/${disconnectId}`);
            setDisconnectId(null);
            setNotice('Repository disconnected. The GitHub repository was not changed.');
            await load();
        } catch (err) {
            setError(err.message || 'Could not disconnect that repository.');
        } finally {
            setBusy(false);
        }
    };

    return (
        <div className="container mx-auto p-4">
            <h1 className="text-2xl font-bold mb-2">Terraform repositories</h1>
            <p className="text-sm text-gray-600 mb-6 max-w-3xl">
                Point FleetMarshal at a GitHub repository that already holds your Terraform or OpenTofu code.
                FleetMarshal detects the CI that runs it and proposes a pull request. It does not push to the
                default branch, and it does not delete or disable the CI that is already there.
            </p>

            {error && (
                <div role="alert" className="mb-4 rounded-md bg-red-50 p-3 text-sm text-red-700">
                    {error}
                </div>
            )}
            {notice && (
                <div role="status" className="mb-4 rounded-md bg-indigo-50 p-3 text-sm text-indigo-800">
                    {notice}
                </div>
            )}

            <div className="bg-white shadow sm:rounded-lg p-6 mb-8">
                <h2 className="text-lg font-medium text-gray-900 mb-4">Connected repositories</h2>
                {loading ? (
                    <p className="text-gray-500">Loading...</p>
                ) : repos.length === 0 ? (
                    <p className="text-gray-500 italic">No Terraform repositories connected.</p>
                ) : (
                    <ul className="divide-y divide-gray-100" aria-label="Connected Terraform repositories">
                        {repos.map((row) => (
                            <li key={row.id} className="py-3 flex items-start justify-between gap-4">
                                <button
                                    type="button"
                                    className={`text-left ${row.id === selectedId ? 'text-indigo-700 font-semibold' : 'text-gray-900'}`}
                                    onClick={() => { setSelectedId(row.id); setPreview(null); }}
                                >
                                    <span className="block">{row.repo}</span>
                                    <span className="block text-xs text-gray-500">
                                        {row.branch || 'main'} · {row.mode} · {row.status}
                                    </span>
                                </button>
                                {isAdmin && (
                                    <button
                                        type="button"
                                        className="text-sm text-red-700 hover:underline"
                                        onClick={() => setDisconnectId(row.id)}
                                    >
                                        Disconnect
                                    </button>
                                )}
                            </li>
                        ))}
                    </ul>
                )}
            </div>

            {selected && (
                <div className="bg-white shadow sm:rounded-lg p-6 mb-8" data-testid="terraform-repo-detail">
                    <h2 className="text-lg font-medium text-gray-900 mb-1">{selected.repo}</h2>
                    <p className="text-sm text-gray-500 mb-4">
                        Mode {pipeline.mode || selected.mode}. State bucket {selected.stateBucket || 'not set'}.
                    </p>
                    <h3 className="text-sm font-semibold text-gray-700">Detected CI</h3>
                    {(pipeline.engines || []).length === 0 ? (
                        <p className="text-sm text-gray-500 mb-3">Nothing detected yet.</p>
                    ) : (
                        <ul className="mb-3 list-disc pl-5 text-sm text-gray-800">
                            {pipeline.engines.map((engine) => (
                                <li key={`${engine.kind}-${(engine.paths || []).join(',')}`}>{engineLabel(engine)}</li>
                            ))}
                        </ul>
                    )}
                    <h3 className="text-sm font-semibold text-gray-700">Roots</h3>
                    {(pipeline.roots || []).length === 0 ? (
                        <p className="text-sm text-gray-500 mb-3">No roots discovered.</p>
                    ) : (
                        <ul className="mb-3 list-disc pl-5 text-sm text-gray-800">
                            {pipeline.roots.map((root) => (
                                <li key={root.path}>
                                    {root.path} · {root.tool} · backend {root.backend?.type || 'unknown'} · {root.statePlan || 'unplanned'}
                                </li>
                            ))}
                        </ul>
                    )}
                    {(pipeline.undetermined || []).length > 0 && (
                        <>
                            <h3 className="text-sm font-semibold text-gray-700">Could not determine</h3>
                            <ul className="mb-4 list-disc pl-5 text-sm text-gray-800">
                                {pipeline.undetermined.map((note) => (
                                    <li key={note}>{note}</li>
                                ))}
                            </ul>
                        </>
                    )}
                    {selected.lastProposal?.prUrl && (
                        <p className="text-sm mb-4">
                            Last proposal:{' '}
                            <a className="text-indigo-700 underline" href={selected.lastProposal.prUrl}>
                                {selected.lastProposal.prUrl}
                            </a>
                        </p>
                    )}
                    {isAdmin && (
                        <label className="mb-4 block text-sm">
                            <span className="font-medium text-gray-700">Mode for the next proposal</span>
                            <select
                                className="mt-1 block rounded-md border border-gray-300 px-3 py-2"
                                value={selected.mode}
                                disabled={busy}
                                onChange={(event) => setMode(event.target.value)}
                            >
                                <option value="coexist">Coexist</option>
                                <option value="adopt">Adopt</option>
                            </select>
                        </label>
                    )}
                    {isAdmin && (
                        <div className="flex flex-wrap gap-2">
                            <button
                                type="button"
                                disabled={busy}
                                className="rounded-md border border-gray-300 px-3 py-2 text-sm"
                                onClick={() => propose(true)}
                            >
                                Preview files
                            </button>
                            <button
                                type="button"
                                disabled={busy}
                                className="rounded-md bg-indigo-600 px-3 py-2 text-sm text-white hover:bg-indigo-700 disabled:opacity-50"
                                onClick={() => propose(false)}
                            >
                                Open pull request
                            </button>
                        </div>
                    )}
                    {preview && (
                        <ul className="mt-4 list-disc pl-5 text-sm" aria-label="Proposed files">
                            {preview.map((path) => (
                                <li key={path}><code>{path}</code></li>
                            ))}
                        </ul>
                    )}
                </div>
            )}

            {isAdmin && (
                <form onSubmit={connect} className="bg-white shadow sm:rounded-lg p-6" aria-label="Connect a Terraform repository">
                    <h2 className="text-lg font-medium text-gray-900 mb-4">Connect a repository</h2>
                    <div className="grid gap-4 sm:grid-cols-2">
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">Repository</span>
                            <input
                                required
                                value={form.repo}
                                onChange={onField('repo')}
                                placeholder="owner/name"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2"
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">Branch</span>
                            <input
                                value={form.branch}
                                onChange={onField('branch')}
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2"
                            />
                        </label>
                        <fieldset className="text-sm">
                            <legend className="font-medium text-gray-700">Mode</legend>
                            <label className="mt-2 flex gap-2">
                                <input
                                    type="radio"
                                    name="mode"
                                    value="coexist"
                                    checked={form.mode === 'coexist'}
                                    onChange={onField('mode')}
                                />
                                Coexist. Keep the current CI. FleetMarshal records the pipeline and can drift-check S3 state.
                            </label>
                            <label className="mt-2 flex gap-2">
                                <input
                                    type="radio"
                                    name="mode"
                                    value="adopt"
                                    checked={form.mode === 'adopt'}
                                    onChange={onField('mode')}
                                />
                                Adopt. Add plan, approval, and apply beside the current CI. You turn the old CI off later.
                            </label>
                        </fieldset>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">GitHub App installation id</span>
                            <input
                                value={form.installationId}
                                onChange={onField('installationId')}
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2"
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">State bucket</span>
                            <input
                                value={form.stateBucket}
                                onChange={onField('stateBucket')}
                                placeholder="your-tf-state"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2"
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">State region</span>
                            <input
                                value={form.stateRegion}
                                onChange={onField('stateRegion')}
                                placeholder="us-east-1"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2"
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">Lock table</span>
                            <input
                                value={form.lockTable}
                                onChange={onField('lockTable')}
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2"
                            />
                        </label>
                    </div>
                    <button
                        type="submit"
                        disabled={busy}
                        className="mt-4 rounded-md bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-700 disabled:opacity-50"
                    >
                        Connect
                    </button>
                </form>
            )}

            <AlertDialog
                open={Boolean(disconnectId)}
                onClose={() => setDisconnectId(null)}
                onConfirm={disconnect}
                title="Disconnect this repository?"
                description="FleetMarshal forgets the connection. The GitHub repository, its workflows, and its state are left as they are."
                confirmLabel="Disconnect"
                variant="destructive"
            />
        </div>
    );
}
