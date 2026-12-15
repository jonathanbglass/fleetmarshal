import React, { useState, useEffect, useMemo, useContext } from 'react';
import { Link } from 'react-router-dom';
import { client } from '../api/client';
import { ProfileContext } from '../App';
import { PIPELINE_SETTING_LABELS } from '../policyAutomation';
import { isBillingEnabled } from '../billingFlag';

/**
 * PolicyCart — Shopping cart component for GitOps remediation.
 *
 * Usage: <PolicyCart connectionId={id} orgId={orgId} orgName={orgName} settings={rows}
 *          isControlTower={isControlTower} onApply={onApply} />
 *
 * Props:
 *   - connectionId: connection UUID
 *   - orgId: AWS Organization ID (e.g., "o-abc123")
 *   - orgName: display name
 *   - settings: array of { id, name, status, category, severity } from scan results
 *   - isControlTower: boolean
 *   - onApply: callback after successful checkout
 */

const PolicyCart = ({ connectionId, orgId, orgName, settings = [], isControlTower = false, onApply }) => {
    const profile = useContext(ProfileContext);
    const [cart, setCart] = useState({});
    const [showReview, setShowReview] = useState(false);
    const [mode, setMode] = useState('auto');       // 'auto' or 'approval'
    const [applying, setApplying] = useState(false);
    const [result, setResult] = useState(null);
    const [tfState, setTfState] = useState({});      // Current Terraform state from repo

    // Fetch current TF settings from the policies repo on mount
    useEffect(() => {
        if (!orgId) return;
        client.get(`/policy/settings/${orgId}`)
            .then(data => {
                if (data?.settings) setTfState(data.settings);
            })
            .catch(() => {}); // Graceful fallback if org not yet scaffolded
    }, [orgId]);

    // Only show controls that exist in the GitOps cart (pipeline-compatible)
    const pipelineSettings = useMemo(() =>
        settings.filter(s => PIPELINE_SETTING_LABELS[s.id]),
        [settings]
    );

    const cartCount = Object.keys(cart).length;
    const hasChanges = cartCount > 0;

    // Determine if a setting is currently enabled in Terraform (source of truth)
    const isEnabledInTf = (settingId) => tfState[settingId] === true;

    const toggleSetting = (settingId, enabled) => {
        setCart(prev => {
            const next = { ...prev };
            // If toggling to current TF state, remove from cart
            if (enabled === isEnabledInTf(settingId)) {
                delete next[settingId];
            } else {
                next[settingId] = enabled;
            }
            return next;
        });
    };

    const clearCart = () => {
        setCart({});
        setResult(null);
    };

    const checkout = async () => {
        setApplying(true);
        setResult(null);
        try {
            // Build full settings dict: start with current TF state, apply cart overrides
            const fullSettings = {};
            pipelineSettings.forEach(s => {
                fullSettings[s.id] = isEnabledInTf(s.id);
            });
            Object.entries(cart).forEach(([id, enabled]) => {
                fullSettings[id] = enabled;
            });

            const response = await client.post('/policy/apply', {
                connectionId,
                orgId,
                settings: fullSettings,
                mode,
                orgName,
                isControlTower,
            });

            setResult(response);
            setCart({});
            // Update tfState to reflect the newly applied settings
            setTfState(prev => ({ ...prev, ...fullSettings }));
            if (onApply) onApply(response);
        } catch (err) {
            setResult({ error: err.message || 'Failed to apply policy changes' });
        } finally {
            setApplying(false);
        }
    };

    return (
        <div>
            {/* Floating Cart Badge */}
            {hasChanges && !showReview && (
                <button
                    onClick={() => setShowReview(true)}
                    id="policy-cart-badge"
                    className="fixed bottom-6 right-6 bg-indigo-600 text-white px-5 py-3 rounded-full shadow-lg
                               hover:bg-indigo-700 transition-all flex items-center gap-2 z-40 animate-bounce"
                    style={{ animationIterationCount: 3 }}
                >
                    <span className="text-lg">🛒</span>
                    <span className="font-semibold">{cartCount} change{cartCount > 1 ? 's' : ''}</span>
                    <span className="text-sm opacity-80">— Review</span>
                </button>
            )}

            {/* Settings Toggle Grid */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3 mb-4">
                {pipelineSettings.map(setting => {
                    const enabledInTf = isEnabledInTf(setting.id);
                    const compliant = setting.status === 'PASS';
                    const inCart = cart.hasOwnProperty(setting.id);
                    const desiredState = inCart ? cart[setting.id] : enabledInTf;

                    return (
                        <div
                            key={setting.id}
                            className={`border rounded-lg p-4 flex items-center justify-between transition-all ${inCart ? 'border-indigo-400 bg-indigo-50 shadow-sm' : 'border-gray-200 bg-white'
                                }`}
                        >
                            <div className="flex-1 min-w-0">
                                <div className="flex items-center gap-2 mb-1">
                                    <span className={`inline-block w-2 h-2 rounded-full ${compliant ? 'bg-green-500' : 'bg-red-500'
                                        }`} title={compliant ? 'Compliant' : 'Non-compliant'} />
                                    <span className="font-medium text-sm text-gray-900 truncate">
                                        {PIPELINE_SETTING_LABELS[setting.id] || setting.name}
                                    </span>
                                </div>
                                <span className="text-xs text-gray-500">{setting.id} · {setting.category}</span>
                                {inCart && (
                                    <div className="mt-1">
                                        <span className="text-xs font-semibold text-indigo-600">
                                            {desiredState ? '▲ Will enable' : '▼ Will disable'}
                                        </span>
                                    </div>
                                )}
                            </div>

                            {/* Toggle Switch */}
                            <button
                                onClick={() => toggleSetting(setting.id, !desiredState)}
                                id={`toggle-${setting.id}`}
                                className={`relative inline-flex h-6 w-11 items-center rounded-full transition-colors ${desiredState
                                    ? 'bg-indigo-600'
                                    : 'bg-gray-300'
                                    }`}
                            >
                                <span className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform shadow ${desiredState ? 'translate-x-6' : 'translate-x-1'
                                    }`} />
                            </button>
                        </div>
                    );
                })}
            </div>

            {/* Review Modal */}
            {showReview && (
                <div className="fixed inset-0 bg-gray-600 bg-opacity-75 flex items-center justify-center z-50">
                    <div className="bg-white rounded-xl shadow-2xl p-6 w-full max-w-lg max-h-[80vh] flex flex-col">
                        <div className="flex justify-between items-center mb-4">
                            <h3 className="text-lg font-bold text-gray-900">
                                🛒 Review Policy Changes
                            </h3>
                            <button
                                onClick={() => setShowReview(false)}
                                className="text-gray-400 hover:text-gray-600 text-xl leading-none"
                            >
                                ×
                            </button>
                        </div>

                        {/* Cart Items */}
                        {hasChanges ? (
                            <div className="flex-1 overflow-y-auto mb-4 space-y-2">
                                {Object.entries(cart).map(([settingId, enabled]) => (
                                    <div
                                        key={settingId}
                                        className="flex items-center justify-between border rounded-lg p-3 bg-gray-50"
                                    >
                                        <div>
                                            <span className="font-medium text-sm">
                                                {PIPELINE_SETTING_LABELS[settingId] || settingId}
                                            </span>
                                            <span className="text-xs text-gray-500 ml-2">({settingId})</span>
                                        </div>
                                        <div className="flex items-center gap-2">
                                            <span className={`text-xs font-semibold px-2 py-1 rounded ${enabled
                                                ? 'bg-green-100 text-green-700'
                                                : 'bg-red-100 text-red-700'
                                                }`}>
                                                {enabled ? 'Enable' : 'Disable'}
                                            </span>
                                            <button
                                                onClick={() => {
                                                    const next = { ...cart };
                                                    delete next[settingId];
                                                    setCart(next);
                                                    if (Object.keys(next).length === 0) setShowReview(false);
                                                }}
                                                className="text-gray-400 hover:text-red-500 text-sm"
                                            >
                                                ✕
                                            </button>
                                        </div>
                                    </div>
                                ))}
                            </div>
                        ) : (
                            <p className="text-gray-500 text-sm mb-4">No changes queued.</p>
                        )}

                        {/* Mode Selector */}
                        {hasChanges && (
                            <div className="mb-4 p-3 border rounded-lg bg-gray-50">
                                <label className="text-sm font-semibold text-gray-700 block mb-2">
                                    Deployment Mode
                                </label>
                                <div className="flex gap-3">
                                    <label className={`flex-1 flex items-center gap-2 p-2 border rounded cursor-pointer transition-colors ${mode === 'auto' ? 'border-indigo-500 bg-indigo-50' : 'border-gray-200'
                                        }`}>
                                        <input
                                            type="radio"
                                            name="deployMode"
                                            value="auto"
                                            checked={mode === 'auto'}
                                            onChange={() => setMode('auto')}
                                            className="text-indigo-600"
                                        />
                                        <div>
                                            <span className="text-sm font-medium">Auto-Apply</span>
                                            <p className="text-xs text-gray-500">Commit directly to main</p>
                                        </div>
                                    </label>
                                    <label className={`flex-1 flex items-center gap-2 p-2 border rounded cursor-pointer transition-colors ${mode === 'approval' ? 'border-indigo-500 bg-indigo-50' : 'border-gray-200'
                                        }`}>
                                        <input
                                            type="radio"
                                            name="deployMode"
                                            value="approval"
                                            checked={mode === 'approval'}
                                            onChange={() => setMode('approval')}
                                            className="text-indigo-600"
                                        />
                                        <div>
                                            <span className="text-sm font-medium">Requires Approval</span>
                                            <p className="text-xs text-gray-500">Opens a PR for review</p>
                                        </div>
                                    </label>
                                </div>
                            </div>
                        )}

                        {/* Result Message */}
                        {result && (
                            <div className={`mb-4 p-3 rounded-lg text-sm ${result.error
                                ? 'bg-red-50 text-red-700 border border-red-200'
                                : 'bg-green-50 text-green-700 border border-green-200'
                                }`}>
                                {result.error ? (
                                    <p>❌ {result.error}</p>
                                ) : (
                                    <div>
                                        <p className="font-semibold">✅ {result.message}</p>
                                        <p className="text-xs mt-1 text-green-600">
                                            {result.mode === 'approval'
                                                ? 'A change request has been created. Changes will apply after review and approval.'
                                                : 'Changes have been submitted to the deployment pipeline. Check the Pipeline Status panel for progress.'}
                                        </p>
                                    </div>
                                )}
                            </div>
                        )}

                        {/* Action Buttons */}
                        <div className="flex justify-between items-center">
                            <button
                                onClick={clearCart}
                                className="text-sm text-gray-500 hover:text-gray-700"
                            >
                                Clear All
                            </button>
                            <div className="flex gap-2">
                                <button
                                    onClick={() => setShowReview(false)}
                                    className="px-4 py-2 bg-gray-200 text-gray-700 rounded-md hover:bg-gray-300 text-sm font-medium"
                                >
                                    Keep Editing
                                </button>
                                {hasChanges && (
                                    profile?.tier === 'free_trial' && isBillingEnabled() ? (
                                        <Link
                                            to="/billing"
                                            className="px-4 py-2 bg-amber-500 text-white rounded-md hover:bg-amber-600 text-sm font-medium flex items-center gap-2"
                                        >
                                            🔒 Upgrade to Apply Changes
                                        </Link>
                                    ) : (
                                    <button
                                        onClick={checkout}
                                        disabled={applying}
                                        id="apply-changes-btn"
                                        className="px-4 py-2 bg-indigo-600 text-white rounded-md hover:bg-indigo-700
                                                   disabled:opacity-50 text-sm font-medium flex items-center gap-2"
                                    >
                                        {applying ? (
                                            <>
                                                <span className="animate-spin">⏳</span>
                                                Applying...
                                            </>
                                        ) : (
                                            <>
                                                Apply {cartCount} Change{cartCount > 1 ? 's' : ''}
                                            </>
                                        )}
                                    </button>
                                    )
                                )}
                            </div>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
};

export default PolicyCart;
