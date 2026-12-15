import React, { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { HANDOFF_VARIABLES, quickCreateUrl } from '../selfhost/quickCreate';

const TEMPLATE_PATH = '/cf/fleetmarshal-account-bootstrap.json';

export default function SelfHost() {
    const [region, setRegion] = useState('us-east-1');
    const [templateUrl, setTemplateUrl] = useState(import.meta.env.VITE_BOOTSTRAP_TEMPLATE_URL || '');
    const [githubOrg, setGithubOrg] = useState('');
    const [githubRepo, setGithubRepo] = useState('');
    const [stateBucket, setStateBucket] = useState('');
    const [principalArn, setPrincipalArn] = useState('');
    const [externalId, setExternalId] = useState('');

    const launch = useMemo(() => quickCreateUrl({
        region,
        templateUrl,
        githubOrg,
        githubRepo,
        stateBucket,
        installerPrincipalArn: principalArn,
        externalId,
    }), [region, templateUrl, githubOrg, githubRepo, stateBucket, principalArn, externalId]);

    return (
        <div className="min-h-screen bg-gray-50 text-gray-900">
            <div className="mx-auto max-w-3xl px-4 py-10">
                <Link to="/" className="text-sm font-medium text-indigo-600">FleetMarshal</Link>
                <h1 className="mt-4 text-3xl font-bold">Install in your account</h1>
                <p className="mt-3 text-gray-600">
                    Connect an organization read-only first. When you want a copy that runs in an
                    account you own, bootstrap that account, hand the repository to yourself, and
                    disconnect the temporary installer role. Billing stays off on that copy.
                </p>

                <section className="mt-8 rounded-lg border border-gray-200 bg-white p-5">
                    <h2 className="text-lg font-semibold">1. Read-only connection</h2>
                    <p className="mt-2 text-sm text-gray-600">
                        Launch <code>FleetMarshal-MgmtRole</code> with Enable adoption unchecked.
                        New connections are stored as <code>read-only</code>. Remediate, revert,
                        policy apply, and organization writes are refused until you set the
                        connection to <code>manage</code>.
                    </p>
                    <Link to="/iam-setup" className="mt-3 inline-block text-sm font-medium text-indigo-600">
                        IAM setup
                    </Link>
                </section>

                <section className="mt-6 rounded-lg border border-gray-200 bg-white p-5">
                    <h2 className="text-lg font-semibold">2. Bootstrap</h2>
                    <p className="mt-2 text-sm text-gray-600">
                        The template creates the GitHub OIDC deploy role, a KMS-encrypted state
                        bucket with versioning, access logs, and lock-file lifecycle, and a
                        temporary installer role. Download it or point CloudFormation at an https copy.
                    </p>
                    <a
                        className="mt-3 inline-block text-sm font-medium text-indigo-600"
                        href={TEMPLATE_PATH}
                        download
                    >
                        Download fleetmarshal-account-bootstrap.json
                    </a>
                    <div className="mt-4 grid gap-3">
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">Template URL</span>
                            <input
                                aria-label="Template URL"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                                value={templateUrl}
                                onChange={(event) => setTemplateUrl(event.target.value)}
                                placeholder="https://..."
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">Region</span>
                            <input
                                aria-label="Region"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                                value={region}
                                onChange={(event) => setRegion(event.target.value)}
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">GitHub owner</span>
                            <input
                                aria-label="GitHub owner"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                                value={githubOrg}
                                onChange={(event) => setGithubOrg(event.target.value)}
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">GitHub repository</span>
                            <input
                                aria-label="GitHub repository"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                                value={githubRepo}
                                onChange={(event) => setGithubRepo(event.target.value)}
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">State bucket</span>
                            <input
                                aria-label="State bucket"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                                value={stateBucket}
                                onChange={(event) => setStateBucket(event.target.value)}
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">Installer principal ARN</span>
                            <input
                                aria-label="Installer principal ARN"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                                value={principalArn}
                                onChange={(event) => setPrincipalArn(event.target.value)}
                            />
                        </label>
                        <label className="block text-sm">
                            <span className="font-medium text-gray-700">External ID</span>
                            <input
                                aria-label="External ID"
                                className="mt-1 w-full rounded-md border border-gray-300 px-3 py-2 text-sm"
                                value={externalId}
                                onChange={(event) => setExternalId(event.target.value)}
                            />
                        </label>
                    </div>
                    {launch.error ? (
                        <p className="mt-3 text-sm text-amber-700" role="status">{launch.error}</p>
                    ) : (
                        <a
                            className="mt-4 inline-flex rounded-md bg-orange-500 px-4 py-2 text-sm font-medium text-white"
                            href={launch.url}
                            target="_blank"
                            rel="noopener noreferrer"
                        >
                            Launch bootstrap stack
                        </a>
                    )}
                    <p className="mt-2 text-xs text-gray-500">
                        The external id is included in the launch URL. Stack name: FleetMarshal-AccountBootstrap.
                    </p>
                </section>

                <section className="mt-6 rounded-lg border border-gray-200 bg-white p-5">
                    <h2 className="text-lg font-semibold">3. Repository handoff</h2>
                    <p className="mt-2 text-sm text-gray-600">
                        <code>python3 -m installer handoff</code> creates the repository and sets
                        these Actions variables. Billing is off. The token stays in
                        <code> FLEETMARSHAL_GITHUB_TOKEN</code>.
                    </p>
                    <table className="mt-3 w-full text-left text-sm">
                        <tbody>
                            {HANDOFF_VARIABLES.map(([name, value]) => (
                                <tr key={name} className="border-t border-gray-100">
                                    <th className="py-1 pr-3 font-mono text-xs font-medium">{name}</th>
                                    <td className="py-1 text-gray-600">{value}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </section>

                <section className="mt-6 rounded-lg border border-gray-200 bg-white p-5">
                    <h2 className="text-lg font-semibold">4. Disconnect</h2>
                    <p className="mt-2 text-sm text-gray-600">
                        <code>python3 -m installer disconnect</code> deletes the installer role
                        using credentials that are not that role, and writes a signed report.
                        The state bucket, KMS key, deploy role, and repository stay. The hosted
                        path also removes the GitHub App installation. See <code>installer/README.md</code>.
                    </p>
                </section>
            </div>
        </div>
    );
}
