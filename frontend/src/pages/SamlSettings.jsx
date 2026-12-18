import React, { useState, useEffect } from 'react';
import { Link } from 'react-router-dom';
import { client } from '../api/client';

export default function SamlSettings() {
    const [idps, setIdps] = useState([]);
    const [acsUrl, setAcsUrl] = useState('');
    const [entityId, setEntityId] = useState('');
    const [loading, setLoading] = useState(true);
    const [creating, setCreating] = useState(false);
    const [verifying, setVerifying] = useState(null);
    const [error, setError] = useState(null);
    const [success, setSuccess] = useState(null);

    // Form state
    const [displayName, setDisplayName] = useState('');
    const [emailDomain, setEmailDomain] = useState('');
    const [metadataUrl, setMetadataUrl] = useState('');
    const [metadataXml, setMetadataXml] = useState('');
    const [useUrl, setUseUrl] = useState(true);

    // Copy helpers
    const [copiedAcs, setCopiedAcs] = useState(false);
    const [copiedEntity, setCopiedEntity] = useState(false);

    const fetchIdps = async () => {
        try {
            const data = await client.get('/admin/saml/idp', { fresh: true });
            setIdps(data.idps || []);
            setAcsUrl(data.acsUrl || '');
            setEntityId(data.entityId || '');
        } catch (err) {
            setError(err.message);
        } finally {
            setLoading(false);
        }
    };

    useEffect(() => { fetchIdps(); }, []);

    const handleCopy = (text, setFn) => {
        navigator.clipboard.writeText(text);
        setFn(true);
        setTimeout(() => setFn(false), 2000);
    };

    const handleCreate = async (e) => {
        e.preventDefault();
        setCreating(true);
        setError(null);
        setSuccess(null);

        try {
            const payload = { displayName, emailDomain };
            if (useUrl) {
                if (!metadataUrl.trim()) { setError('Metadata URL is required'); setCreating(false); return; }
                payload.metadataUrl = metadataUrl.trim();
            } else {
                if (!metadataXml.trim()) { setError('Metadata XML is required'); setCreating(false); return; }
                payload.metadataXml = metadataXml.trim();
            }

            const result = await client.post('/admin/saml/idp', payload);
            setSuccess(result.message || `Domain ${emailDomain} is pending DNS verification. SSO stays off until the TXT record checks out.`);
            setDisplayName('');
            setEmailDomain('');
            setMetadataUrl('');
            setMetadataXml('');
            fetchIdps();
        } catch (err) {
            setError(err.message || 'Failed to create SSO configuration');
        } finally {
            setCreating(false);
        }
    };

    const handleVerify = async (idpName) => {
        setVerifying(idpName);
        setError(null);
        setSuccess(null);
        try {
            const result = await client.post(`/admin/saml/idp/${encodeURIComponent(idpName)}/verify`, {});
            setSuccess(result.message || 'Domain verified.');
            fetchIdps();
        } catch (err) {
            setError(err.message || 'Domain verification failed');
            fetchIdps();
        } finally {
            setVerifying(null);
        }
    };

    const handleDelete = async (idpName) => {
        if (!window.confirm('Remove this SSO configuration? Users will no longer be able to sign in with this IdP.')) return;
        try {
            await client.delete(`/admin/saml/idp/${idpName}`);
            fetchIdps();
            setSuccess('SSO configuration removed');
        } catch (err) {
            setError(err.message);
        }
    };

    return (
        <div className="container mx-auto p-4 max-w-4xl">
            <div className="mb-6">
                <Link to="/admin" className="text-indigo-600 hover:text-indigo-800 mb-2 inline-block">← Back to Settings</Link>
                <h1 className="text-3xl font-bold text-gray-900">SSO Configuration</h1>
                <p className="text-gray-500 mt-1">Enable SAML-based single sign-on for your organization</p>
            </div>

            {error && (
                <div className="bg-red-50 border-l-4 border-red-400 p-4 mb-6 rounded-r-md">
                    <p className="text-sm text-red-700">{error}</p>
                    <button onClick={() => setError(null)} className="text-xs text-red-500 mt-1">Dismiss</button>
                </div>
            )}
            {success && (
                <div className="bg-green-50 border-l-4 border-green-400 p-4 mb-6 rounded-r-md">
                    <p className="text-sm text-green-700">{success}</p>
                    <button onClick={() => setSuccess(null)} className="text-xs text-green-500 mt-1">Dismiss</button>
                </div>
            )}

            {/* Service Provider Info — customer needs this to configure their IdP */}
            <div className="bg-indigo-50 border border-indigo-200 rounded-lg p-6 mb-6">
                <h2 className="text-sm font-bold text-indigo-800 uppercase tracking-wider mb-3">Service Provider Details</h2>
                <p className="text-sm text-indigo-700 mb-4">
                    Provide these values to your IT team when configuring the SAML integration in your identity provider (Okta, Azure AD, ADFS, etc.)
                </p>

                <div className="space-y-3">
                    <div className="flex items-center justify-between bg-white rounded-md border border-indigo-200 p-3">
                        <div>
                            <span className="text-xs font-medium text-gray-500">ACS URL (Assertion Consumer Service)</span>
                            <p className="font-mono text-sm text-gray-900 mt-0.5 break-all">{acsUrl || 'Loading...'}</p>
                        </div>
                        <button
                            onClick={() => handleCopy(acsUrl, setCopiedAcs)}
                            className="text-xs bg-indigo-50 border border-indigo-200 px-3 py-1.5 rounded hover:bg-indigo-100 font-medium ml-4 flex-shrink-0"
                        >
                            {copiedAcs ? '✓ Copied' : 'Copy'}
                        </button>
                    </div>
                    <div className="flex items-center justify-between bg-white rounded-md border border-indigo-200 p-3">
                        <div>
                            <span className="text-xs font-medium text-gray-500">Entity ID (Audience URI)</span>
                            <p className="font-mono text-sm text-gray-900 mt-0.5 break-all">{entityId || 'Loading...'}</p>
                        </div>
                        <button
                            onClick={() => handleCopy(entityId, setCopiedEntity)}
                            className="text-xs bg-indigo-50 border border-indigo-200 px-3 py-1.5 rounded hover:bg-indigo-100 font-medium ml-4 flex-shrink-0"
                        >
                            {copiedEntity ? '✓ Copied' : 'Copy'}
                        </button>
                    </div>
                </div>
            </div>

            {/* Existing IdPs */}
            <div className="bg-white shadow sm:rounded-lg p-6 mb-6">
                <h2 className="text-lg font-semibold text-gray-800 mb-4">Connected Identity Providers</h2>
                {loading ? (
                    <p className="text-gray-500">Loading...</p>
                ) : idps.length === 0 ? (
                    <p className="text-gray-500 italic">No SSO identity providers configured yet.</p>
                ) : (
                    <div className="space-y-3">
                        {idps.map(idp => (
                            <div key={idp.idpName} className="flex items-start justify-between gap-4 border border-gray-200 rounded-lg p-4">
                                <div className="min-w-0 flex-1">
                                    <p className="font-semibold text-gray-900">{idp.displayName}</p>
                                    <p className="text-sm text-gray-500">
                                        Domain: <span className="font-mono">{idp.emailDomain}</span> • Provider: <span className="font-mono text-xs">{idp.idpName}</span>
                                        {' • '}
                                        <span className={idp.verificationStatus === 'verified' ? 'text-green-700' : 'text-amber-700'}>
                                            {idp.verificationStatus === 'verified' ? 'Verified' : 'Pending DNS verification'}
                                        </span>
                                    </p>
                                    {idp.verificationStatus !== 'verified' && (
                                        <div className="mt-3 rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
                                            <p>
                                                Publish this TXT record at your DNS host. SSO and automatic sign-up stay off until it matches.
                                            </p>
                                            <p className="mt-2 font-mono text-xs break-all">Name: {idp.dnsName}</p>
                                            <p className="font-mono text-xs break-all">Value: {idp.dnsValue}</p>
                                            <button
                                                type="button"
                                                onClick={() => handleVerify(idp.idpName)}
                                                disabled={verifying === idp.idpName}
                                                className="mt-2 text-sm font-medium text-amber-900 underline disabled:opacity-50"
                                            >
                                                {verifying === idp.idpName ? 'Checking DNS...' : 'Verify domain'}
                                            </button>
                                        </div>
                                    )}
                                </div>
                                <button
                                    onClick={() => handleDelete(idp.idpName)}
                                    className="text-red-600 hover:text-red-800 text-sm font-medium"
                                >
                                    Remove
                                </button>
                            </div>
                        ))}
                    </div>
                )}
            </div>

            {/* Add New IdP */}
            <div className="bg-white shadow sm:rounded-lg p-6">
                <h2 className="text-lg font-semibold text-gray-800 mb-4">Add Identity Provider</h2>
                <form onSubmit={handleCreate} className="space-y-4">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Display Name</label>
                            <input
                                type="text"
                                value={displayName}
                                onChange={e => setDisplayName(e.target.value)}
                                required
                                placeholder="e.g. Acme Corp Okta"
                                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none"
                            />
                        </div>
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Email Domain</label>
                            <input
                                type="text"
                                value={emailDomain}
                                onChange={e => setEmailDomain(e.target.value)}
                                required
                                placeholder="e.g. acme.com"
                                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none"
                            />
                            <p className="text-xs text-gray-500 mt-1">
                                Users at this domain use this IdP only after the DNS TXT record is verified.
                            </p>
                        </div>
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-2">SAML Metadata</label>
                        <div className="flex gap-4 mb-2">
                            <label className="flex items-center gap-1.5 text-sm">
                                <input type="radio" checked={useUrl} onChange={() => setUseUrl(true)} className="text-indigo-600" />
                                Metadata URL
                            </label>
                            <label className="flex items-center gap-1.5 text-sm">
                                <input type="radio" checked={!useUrl} onChange={() => setUseUrl(false)} className="text-indigo-600" />
                                Paste XML
                            </label>
                        </div>

                        {useUrl ? (
                            <input
                                type="url"
                                value={metadataUrl}
                                onChange={e => setMetadataUrl(e.target.value)}
                                placeholder="https://your-idp.com/app/metadata"
                                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none"
                            />
                        ) : (
                            <textarea
                                value={metadataXml}
                                onChange={e => setMetadataXml(e.target.value)}
                                placeholder="Paste your IdP's SAML metadata XML here..."
                                rows={6}
                                className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm font-mono focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none"
                            />
                        )}
                    </div>

                    <button
                        type="submit"
                        disabled={creating || !displayName || !emailDomain}
                        className="px-6 py-2.5 bg-indigo-600 text-white font-medium rounded-lg hover:bg-indigo-700 disabled:opacity-50 transition-colors text-sm"
                    >
                        {creating ? 'Configuring...' : 'Add SSO Provider'}
                    </button>
                </form>
            </div>
        </div>
    );
}
