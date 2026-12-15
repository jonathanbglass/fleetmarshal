import React, { useState, useEffect, useContext } from 'react';
import { ProfileContext } from '../App';
import { client } from '../api/client';

import { isBillingEnabled } from '../billingFlag';

const Billing = () => {
    const billingOn = isBillingEnabled();
    const profile = useContext(ProfileContext);
    const [billingStatus, setBillingStatus] = useState(null);
    const [loading, setLoading] = useState(true);
    const [actionLoading, setActionLoading] = useState(false);
    const [error, setError] = useState(null);

    useEffect(() => {
        if (billingOn) fetchBillingStatus();
    }, [billingOn]);

    const fetchBillingStatus = async () => {
        try {
            const data = await client.get('/billing/status');
            setBillingStatus(data);
        } catch (err) {
            setError('Failed to load billing information');
        } finally {
            setLoading(false);
        }
    };

    const handleUpgrade = async () => {
        setActionLoading(true);
        try {
            const data = await client.post('/billing/subscribe', {});
            if (data.checkoutUrl) {
                window.location.href = data.checkoutUrl;
            }
        } catch (err) {
            setError('Failed to create checkout session. Please try again.');
            setActionLoading(false);
        }
    };

    const handleManageSubscription = async () => {
        setActionLoading(true);
        try {
            const data = await client.post('/billing/portal', {});
            if (data.portalUrl) {
                window.location.href = data.portalUrl;
            }
        } catch (err) {
            setError('Failed to open billing portal. Please try again.');
            setActionLoading(false);
        }
    };

    if (loading) {
        return (
            <div className="container mx-auto p-8">
                <div className="animate-pulse">
                    <div className="h-8 bg-gray-200 rounded w-48 mb-6"></div>
                    <div className="h-64 bg-gray-200 rounded"></div>
                </div>
            </div>
        );
    }

    const isPro = billingStatus?.tier === 'pro';
    const isTrial = billingStatus?.tier === 'free_trial';
    const trialDays = billingStatus?.trialDaysRemaining || 0;
    const trialExpired = billingStatus?.trialExpired;

    if (!billingOn) {
        return (
            <div className="p-8 max-w-3xl mx-auto">
                <h1 className="text-2xl font-bold text-gray-900 mb-2">Billing is turned off</h1>
                <p className="text-gray-600">This installation does not call a payment provider.</p>
            </div>
        );
    }

    return (
        <div className="container mx-auto p-8 max-w-4xl">
            <h1 className="text-2xl font-bold text-gray-900 mb-2">Billing & Subscription</h1>
            <p className="text-gray-500 mb-8">Manage your FleetMarshal subscription and billing details.</p>

            {error && (
                <div className="bg-red-50 border border-red-200 text-red-700 px-4 py-3 rounded-lg mb-6">
                    {error}
                    <button onClick={() => setError(null)} className="float-right font-bold">×</button>
                </div>
            )}

            {/* Current Plan Card */}
            <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6 mb-6">
                <div className="flex items-center justify-between mb-4">
                    <div>
                        <h2 className="text-lg font-semibold text-gray-900">Current Plan</h2>
                        <div className="flex items-center gap-3 mt-1">
                            <span className={`inline-flex items-center px-3 py-1 rounded-full text-sm font-medium ${isPro
                                    ? 'bg-green-100 text-green-800'
                                    : 'bg-yellow-100 text-yellow-800'
                                }`}>
                                {isPro ? '✅ Pro' : '🔒 Free Trial'}
                            </span>
                            {isTrial && !trialExpired && (
                                <span className="text-sm text-gray-500">
                                    {trialDays} day{trialDays !== 1 ? 's' : ''} remaining
                                </span>
                            )}
                            {isTrial && trialExpired && (
                                <span className="text-sm text-red-600 font-medium">
                                    Trial expired
                                </span>
                            )}
                        </div>
                    </div>

                    {isPro && billingStatus?.subscriptionStatus && (
                        <span className={`text-sm px-3 py-1 rounded-full font-medium ${billingStatus.subscriptionStatus === 'active' ? 'bg-green-50 text-green-700' :
                                billingStatus.subscriptionStatus === 'trialing' ? 'bg-blue-50 text-blue-700' :
                                    'bg-yellow-50 text-yellow-700'
                            }`}>
                            {billingStatus.subscriptionStatus}
                        </span>
                    )}
                </div>

                {isTrial && (
                    <div className="bg-gradient-to-r from-indigo-50 to-purple-50 rounded-lg p-4 mt-4 border border-indigo-100">
                        <h3 className="font-semibold text-indigo-900 mb-1">Upgrade to Pro</h3>
                        <p className="text-sm text-indigo-700 mb-4">
                            Unlocks auto-remediation, revert, security baseline deployment, and the full audit trail.
                        </p>
                        <button
                            onClick={handleUpgrade}
                            disabled={actionLoading}
                            className="px-6 py-2.5 bg-indigo-600 text-white rounded-lg hover:bg-indigo-700 font-medium text-sm disabled:opacity-50 disabled:cursor-not-allowed transition-colors"
                        >
                            {actionLoading ? 'Redirecting to Checkout...' : 'Upgrade Now'}
                        </button>
                    </div>
                )}

                {isPro && (
                    <div className="mt-4">
                        <button
                            onClick={handleManageSubscription}
                            disabled={actionLoading}
                            className="px-6 py-2.5 bg-gray-100 text-gray-700 rounded-lg hover:bg-gray-200 font-medium text-sm disabled:opacity-50 transition-colors"
                        >
                            {actionLoading ? 'Opening Portal...' : 'Manage Subscription'}
                        </button>
                    </div>
                )}
            </div>

            {/* Usage Card */}
            <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6 mb-6">
                <h2 className="text-lg font-semibold text-gray-900 mb-4">Current Usage</h2>
                <div className="bg-gray-50 rounded-lg p-4 text-center max-w-xs">
                    <div className="text-3xl font-bold text-gray-900">{billingStatus?.accountCount || 0}</div>
                    <div className="text-sm text-gray-500 mt-1">AWS Accounts</div>
                </div>
            </div>

            {/* Plan Comparison */}
            <div className="bg-white rounded-xl shadow-sm border border-gray-200 p-6">
                <h2 className="text-lg font-semibold text-gray-900 mb-4">Plan Comparison</h2>
                <table className="w-full text-sm">
                    <thead>
                        <tr className="border-b border-gray-100">
                            <th className="text-left py-2 text-gray-500 font-medium">Feature</th>
                            <th className="text-center py-2 text-gray-500 font-medium">Free Trial</th>
                            <th className="text-center py-2 text-indigo-600 font-medium">Pro</th>
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-gray-50">
                        {[
                            ['Compliance Scanning', true, true],
                            ['Dashboard & Reports', true, true],
                            ['Asset Inventory', true, true],
                            ['Auto-Remediation', false, true],
                            ['Revert Changes', false, true],
                            ['Security Baseline', false, true],
                            ['Full Audit Trail', false, true],
                            ['Email Support', false, true],
                        ].map(([feature, free, pro]) => (
                            <tr key={feature}>
                                <td className="py-2 text-gray-700">{feature}</td>
                                <td className="py-2 text-center">{free ? '✅' : '—'}</td>
                                <td className="py-2 text-center">{pro ? '✅' : '—'}</td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    );
};

export default Billing;
